"""Build compact offline English-Chinese corpus dictionary from seed/cet6.db + MIT ECDICT.

Strictly scoped to deduplicated words appearing in CET-4, CET-6, and Kaoyan papers
inside seed/cet6.db. Outputs gzipped JSON to backend/app/data/corpus_dict.json.gz.

Data attribution:
    Definitions and phonetics are derived from ECDICT (https://github.com/skywind3000/ECDICT),
    licensed under the MIT License (Copyright (c) Linwei).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import html
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "seed" / "cet6.db"
DEFAULT_OUT = PROJECT_ROOT / "backend" / "app" / "data" / "corpus_dict.json.gz"

# Whitelist of actual exam content keys inside section_materials.content_json and options_json.
# Excludes HTML markup (source_html), URLs/image downloads (source_images, url, file, sha256),
# internal identifiers (source_id, source_section, key, label, speaker), and Chinese commentary.
KEEP_JSON_KEYS = frozenset({
    "en",
    "groups",
    "lines",
    "model_essay",
    "ordering_paragraphs",
    "paragraphs",
    "passage",
    "passage2",
    "prompt",
    "reference_translation",
    "shared_options",
    "source_paragraphs",
    "text",
    "title",
    "word_bank",
})

HTML_TAG_RE = re.compile(r"<[^>]+>")
URL_OR_FILE_RE = re.compile(
    r"https?://\S+|www\.\S+|\S+@\S+\.\S+|"
    r"\S+\.(?:jpg|jpeg|png|gif|webp|svg|bmp|ico|pdf|mp3|m4a|wav|ogg|html?|css|js|ts|json|xml|zip|rar)\b",
    re.IGNORECASE,
)
SPACED_HEADING_RE = re.compile(r"(?:\b[A-Z]\s+){4,}[A-Z]\b")
WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*(?:-[A-Za-z]+)*")
NEWLINE_SPLIT_RE = re.compile(r"(?:\\r\\n|\\n|\r\n|\n)")
CJK_RE = re.compile(r"[一-鿿]")
EXAMPLE_SENTENCE_RE = re.compile(r"(?:例句?|e\.g\.|for example)\s*[:：].*$", re.IGNORECASE)
DOMAIN_TAG_RE = re.compile(r"^\[([^\]]+)\]\s*")
POS_PREFIX_RE = re.compile(
    r"^(n|v|vt|vi|a|adj|ad|adv|prep|conj|pron|art|aux|num|int|interj|pl|abbr|det|modal|pref|suff)\.\s*",
    re.IGNORECASE,
)
PURE_INFLECTION_RE = re.compile(
    r"^(?:[A-Za-z\-']+的(?:过去式|过去分词|现在分词|第三人称单数|复数|比较级|最高级|ing形式|变形)"
    r"(?:[和及与、/和\s]*(?:过去式|过去分词|现在分词|第三人称单数|复数|比较级|最高级|ing形式|形式))*)$"
)
TRAILING_INFLECTION_NOTE_RE = re.compile(
    r"[（(]\s*[A-Za-z\-']+\s*的(?:过去式|过去分词|现在分词|第三人称单数|复数|比较级|最高级|ing形式)[^)）]*[)）]\s*$"
)

CONTRACTIONS = frozenset({
    "don't", "doesn't", "didn't", "can't", "won't", "isn't", "aren't",
    "wasn't", "weren't", "haven't", "hasn't", "hadn't", "wouldn't",
    "couldn't", "shouldn't", "mustn't", "mightn't", "needn't", "shan't",
    "let's", "i'm", "you're", "we're", "they're", "he's", "she's", "it's",
    "that's", "there's", "what's", "who's", "here's", "where's",
    "i've", "you've", "we've", "they've", "who've",
    "i'll", "you'll", "he'll", "she'll", "we'll", "they'll", "it'll",
    "i'd", "you'd", "he'd", "she'd", "we'd", "they'd", "o'clock", "ma'am",
})

POS_NORMALIZE = {
    "a": "adj",
    "ad": "adv",
    "int": "interj",
}

NOISE_DOMAINS = frozenset({
    "网络", "人名", "地名", "电影", "计", "医", "化", "经", "法", "电", "机",
    "体", "建", "农", "军", "天", "生", "物", "数", "音", "语", "哲", "宗",
    "史", "植", "动", "矿", "地", "海", "航", "铁", "纺", "印", "商", "财",
})

EXAM_CODE = {"cet4": "4", "cet6": "6", "kaoyan": "k"}

# High-frequency function words whose ECDICT entries contain noisy technical glosses.
CURATED_OVERRIDES: dict[str, tuple[str, list[str]]] = {
    "a": ("ə; eɪ", ["art. 一（个、件……）；任何一（个）；每一"]),
    "an": ("ən; æn", ["art. 一（个、件……，用于元音音素前）"]),
    "the": ("ðə; ði:", ["art. 这；那；这些；那些（定冠词）"]),
    "i": ("aɪ", ["pron. 我"]),
    "ai": ("ˌeɪ'aɪ", ["abbr. 人工智能（Artificial Intelligence）"]),
    "dna": ("ˌdi:en'eɪ", ["abbr. 脱氧核糖核酸（Deoxyribonucleic Acid）"]),
    "can't": ("kɑ:nt", ["aux. 不能；不可能（= cannot）"]),
    "don't": ("dəʊnt", ["aux. 不；不要（= do not）"]),
    "won't": ("wəʊnt", ["aux. 将不；不会（= will not）"]),
}


def extract_json_strings(obj, out: list[str]) -> None:
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, list):
        for item in obj:
            extract_json_strings(item, out)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in KEEP_JSON_KEYS:
                extract_json_strings(v, out)


def tokenize_text(text: str) -> list[str]:
    if not text:
        return []
    cleaned = html.unescape(HTML_TAG_RE.sub(" ", text))
    cleaned = URL_OR_FILE_RE.sub(" ", cleaned)
    cleaned = SPACED_HEADING_RE.sub(" ", cleaned)
    raw_tokens: list[str] = []
    for raw in WORD_RE.findall(cleaned):
        w = raw.replace("’", "'").lower()
        if "'" in w:
            if w in CONTRACTIONS:
                raw_tokens.append(w)
            elif w.endswith("'s"):
                base = w[:-2]
                if base:
                    raw_tokens.append(base)
                    if "-" in base:
                        for part in base.split("-"):
                            if len(part) >= 2:
                                raw_tokens.append(part)
            else:
                raw_tokens.append(w)
                for part in w.split("'"):
                    if len(part) >= 2:
                        raw_tokens.append(part)
        else:
            raw_tokens.append(w)
            if "-" in w:
                for part in w.split("-"):
                    if len(part) >= 2:
                        raw_tokens.append(part)

    result: list[str] = []
    for tok in raw_tokens:
        if len(tok) == 1 and tok not in ("a", "i"):
            continue
        if len(tok) > 35:
            continue
        result.append(tok)
    return result


def extract_corpus(db_path: Path) -> tuple[dict[str, set[str]], Counter[str]]:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    word_exams: dict[str, set[str]] = defaultdict(set)
    word_freq: Counter[str] = Counter()

    try:
        for row in conn.execute(
            "SELECT p.exam_type, q.stem, q.options_json "
            "FROM questions q JOIN papers p ON p.id = q.paper_id"
        ):
            exam = row["exam_type"]
            if exam not in EXAM_CODE:
                continue
            texts: list[str] = []
            if row["stem"]:
                texts.append(row["stem"])
            if row["options_json"]:
                try:
                    extract_json_strings(json.loads(row["options_json"]), texts)
                except ValueError:
                    pass
            for text in texts:
                for tok in tokenize_text(text):
                    word_exams[tok].add(exam)
                    word_freq[tok] += 1

        for row in conn.execute(
            "SELECT p.exam_type, m.directions, m.content_json "
            "FROM section_materials m JOIN papers p ON p.id = m.paper_id"
        ):
            exam = row["exam_type"]
            if exam not in EXAM_CODE:
                continue
            texts = []
            if row["directions"]:
                texts.append(row["directions"])
            if row["content_json"]:
                try:
                    extract_json_strings(json.loads(row["content_json"]), texts)
                except ValueError:
                    pass
            for text in texts:
                for tok in tokenize_text(text):
                    word_exams[tok].add(exam)
                    word_freq[tok] += 1
    finally:
        conn.close()

    return word_exams, word_freq


def normalize_phonetic(raw: str) -> str:
    if not raw:
        return ""
    # Replace Cyrillic schwa (U+04D9) used in ECDICT with standard IPA schwa (U+0259).
    p = raw.strip().replace("ә", "ə").replace("ə", "ə")
    return p[:48]


def _trim_senses(body: str, max_senses: int = 6, max_chars: int = 72) -> str:
    # Split on Chinese/ASCII commas & semicolons while keeping parentheticals intact.
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in body:
        if ch in "(（[":
            depth += 1
            buf.append(ch)
        elif ch in ")）]":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif depth == 0 and ch in ",;，；":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)

    if not parts:
        return body.strip()[:max_chars]

    # Deduplicate senses preserving order.
    deduped: list[str] = []
    seen: set[str] = set()
    for p in parts:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(p)

    chosen: list[str] = []
    total_len = 0
    for seg in deduped[:max_senses]:
        add_len = len(seg) + (1 if chosen else 0)
        if chosen and total_len + add_len > max_chars:
            break
        chosen.append(seg)
        total_len += add_len
    return "；".join(chosen)


def clean_translation(raw: str) -> tuple[list[str], bool]:
    """Return (cleaned_lines, is_pure_inflection_ref)."""
    if not raw:
        return [], False
    raw_lines = [ln.strip() for ln in NEWLINE_SPLIT_RE.split(raw) if ln.strip()]
    if not raw_lines:
        return [], False

    # Detect pure inflection cross-reference like "go的过去式".
    if len(raw_lines) == 1 and PURE_INFLECTION_RE.match(raw_lines[0]):
        return [], True

    standard_lines: list[str] = []
    domain_lines: list[str] = []
    net_lines: list[str] = []

    for line in raw_lines:
        if PURE_INFLECTION_RE.match(line):
            continue
        # Remove any example sentence tail.
        line = EXAMPLE_SENTENCE_RE.sub("", line).strip()
        if not line:
            continue
        # Must contain Chinese characters (drops raw English Wiktionary dumps).
        if not CJK_RE.search(line):
            continue

        m_dom = DOMAIN_TAG_RE.match(line)
        if m_dom:
            tag = m_dom.group(1).strip()
            rest = line[m_dom.end():].strip()
            if not rest or not CJK_RE.search(rest):
                continue
            formatted = f"[{tag}] {_trim_senses(rest, max_senses=4, max_chars=56)}"
            if tag == "网络":
                net_lines.append(formatted)
            elif tag in NOISE_DOMAINS:
                domain_lines.append(formatted)
            else:
                standard_lines.append(formatted)
            continue

        m_pos = POS_PREFIX_RE.match(line)
        if m_pos:
            pos_raw = m_pos.group(1).lower()
            pos = POS_NORMALIZE.get(pos_raw, pos_raw)
            body = line[m_pos.end():].strip()
            # Drop embedded technical bracket sub-blocks like "art. [计] 累加器..."
            if body.startswith("[") and CJK_RE.search(body):
                m_inner = DOMAIN_TAG_RE.match(body)
                if m_inner and m_inner.group(1) in NOISE_DOMAINS:
                    domain_lines.append(f"{pos}. {_trim_senses(body[m_inner.end():].strip(), max_senses=4, max_chars=56)}")
                    continue
            body_no_note = TRAILING_INFLECTION_NOTE_RE.sub("", body).strip()
            if body_no_note != body and not body_no_note:
                continue
            cleaned_body = _trim_senses(body_no_note or body)
            if cleaned_body:
                standard_lines.append(f"{pos}. {cleaned_body}")
        else:
            body_no_note = TRAILING_INFLECTION_NOTE_RE.sub("", line).strip()
            cleaned_body = _trim_senses(body_no_note or line)
            if cleaned_body:
                standard_lines.append(cleaned_body)

    if standard_lines:
        chosen = standard_lines
    elif domain_lines:
        chosen = domain_lines[:2]
    else:
        chosen = net_lines[:1]

    # Deduplicate lines and cap to 5 concise lines.
    out: list[str] = []
    seen_lines: set[str] = set()
    for ln in chosen:
        if ln not in seen_lines:
            seen_lines.add(ln)
            out.append(ln)
        if len(out) >= 5:
            break
    return out, False


def parse_exchange(exchange: str) -> tuple[str | None, str, dict[str, str]]:
    """Parse ECDICT exchange string into (lemma, form_tags, inflections_map)."""
    lemma: str | None = None
    form_tags = ""
    inflections: dict[str, str] = {}
    if not exchange:
        return lemma, form_tags, inflections
    for part in exchange.split("/"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip()
        v = v.strip().lower()
        if not v:
            continue
        if k == "0":
            lemma = v
        elif k == "1":
            form_tags = v
        elif k in ("p", "d", "i", "3", "s", "r", "t"):
            inflections[k] = v
    return lemma, form_tags, inflections


def load_ecdict(csv_path: Path):
    exact: dict[str, tuple[str, str, str]] = {}
    ci: dict[str, tuple[str, str, str]] = {}
    reverse_inflect: dict[str, tuple[str, str]] = {}

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            raw_w = (row.get("word") or "").strip()
            if not raw_w or " " in raw_w:
                continue
            tr = (row.get("translation") or "").strip()
            ex = (row.get("exchange") or "").strip()
            if not tr and not ex:
                continue
            ph = (row.get("phonetic") or "").strip()
            lw = raw_w.lower()
            rec = (ph, tr, ex)
            if raw_w == lw:
                exact[lw] = rec
            elif lw not in ci:
                ci[lw] = rec

            if ex:
                _, _, infl = parse_exchange(ex)
                for tag, form in infl.items():
                    if form != lw and form not in reverse_inflect:
                        reverse_inflect[form] = (lw, tag)

    return exact, ci, reverse_inflect


def suffix_candidates(word: str) -> list[tuple[str, str]]:
    """Generate (candidate_lemma, form_tag) pairs via standard English morphology."""
    cands: list[tuple[str, str]] = []
    if len(word) < 4:
        return cands

    # British -> American spelling normalization
    if word.endswith("isation") and len(word) > 7:
        cands.append((word[:-7] + "ization", ""))
    elif word.endswith("ising") and len(word) > 5:
        cands.append((word[:-5] + "izing", "i"))
        cands.append((word[:-5] + "ize", "i"))
    elif word.endswith("ised") and len(word) > 4:
        cands.append((word[:-4] + "ized", "dp"))
        cands.append((word[:-4] + "ize", "dp"))
    elif word.endswith("ises") and len(word) > 4:
        cands.append((word[:-4] + "izes", "3"))
        cands.append((word[:-4] + "ize", "3"))
    elif word.endswith("ise") and len(word) > 4:
        cands.append((word[:-3] + "ize", ""))
    elif word.endswith("our") and len(word) > 4:
        cands.append((word[:-3] + "or", ""))
    elif word.endswith("ours") and len(word) > 5:
        cands.append((word[:-4] + "ors", "s"))
        cands.append((word[:-4] + "or", "s"))
    elif word.endswith("oured") and len(word) > 6:
        cands.append((word[:-5] + "or", "dp"))

    # Plural / 3rd person singular
    if word.endswith("ies") and len(word) > 4:
        cands.append((word[:-3] + "y", "s3"))
    if word.endswith("ves") and len(word) > 4:
        cands.append((word[:-3] + "f", "s"))
        cands.append((word[:-3] + "fe", "s"))
    if word.endswith(("shes", "ches", "xes", "zes", "ses", "oes")) and len(word) > 4:
        cands.append((word[:-2], "s3"))
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) >= 4:
        cands.append((word[:-1], "s3"))

    # Past tense / past participle
    if word.endswith("ied") and len(word) > 4:
        cands.append((word[:-3] + "y", "dp"))
    if word.endswith("ed") and len(word) > 4:
        stem = word[:-2]
        cands.append((stem, "dp"))
        cands.append((stem + "e", "dp"))
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            cands.append((stem[:-1], "dp"))

    # Present participle / gerund
    if word.endswith("ying") and len(word) > 5:
        cands.append((word[:-4] + "ie", "i"))
    if word.endswith("ing") and len(word) > 5:
        stem = word[:-3]
        cands.append((stem, "i"))
        cands.append((stem + "e", "i"))
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            cands.append((stem[:-1], "i"))

    # Comparative / superlative
    if word.endswith("ier") and len(word) > 4:
        cands.append((word[:-3] + "y", "r"))
    if word.endswith("er") and len(word) > 4:
        stem = word[:-2]
        cands.append((stem, "r"))
        cands.append((stem + "e", "r"))
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            cands.append((stem[:-1], "r"))
    if word.endswith("iest") and len(word) > 5:
        cands.append((word[:-4] + "y", "t"))
    if word.endswith("est") and len(word) > 5:
        stem = word[:-3]
        cands.append((stem, "t"))
        cands.append((stem + "e", "t"))
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            cands.append((stem[:-1], "t"))

    # Adverb -ly
    if word.endswith("ily") and len(word) > 4:
        cands.append((word[:-3] + "y", "ly"))
    if word.endswith("ally") and len(word) > 5:
        cands.append((word[:-4] + "al", "ly"))
        cands.append((word[:-4] + "ic", "ly"))
    if word.endswith("ly") and len(word) > 4:
        cands.append((word[:-2], "ly"))
        cands.append((word[:-1] + "e", "ly"))

    # Hyphenated <-> unhyphenated
    if "-" in word:
        cands.append((word.replace("-", ""), ""))

    return [(c, f) for c, f in cands if len(c) >= 3 and c != word]


def encode_exams(exams: set[str]) -> str:
    return "".join(EXAM_CODE[e] for e in ("cet4", "cet6", "kaoyan") if e in exams)


def is_redundant_inflection_translation(raw_tr: str, own_lines: list[str], lemma: str) -> bool:
    """True when ECDICT's own translation for an inflected form just repeats the lemma with '(lemma的...)'."""
    if not own_lines:
        return True
    raw_lines = [ln.strip() for ln in NEWLINE_SPLIT_RE.split(raw_tr) if ln.strip()]
    if len(raw_lines) == 1 and TRAILING_INFLECTION_NOTE_RE.search(raw_lines[0]):
        return True
    if len(own_lines) == 1 and lemma in raw_tr.lower() and "的" in raw_tr:
        return True
    return False


def build_dictionary(db_path: Path, ecdict_path: Path, out_path: Path) -> dict:
    word_exams, word_freq = extract_corpus(db_path)
    exact, ci, reverse_inflect = load_ecdict(ecdict_path)

    def get_ec(w: str):
        return exact.get(w) or ci.get(w)

    def has_valid_tr(w: str) -> bool:
        if w in CURATED_OVERRIDES:
            return True
        rec = get_ec(w)
        if not rec:
            return False
        lines, _ = clean_translation(rec[1])
        return bool(lines)

    # First pass: resolve every corpus word to either a direct ECDICT entry and/or a base lemma.
    entries: dict[str, dict] = {}
    needed_lemmas: dict[str, set[str]] = defaultdict(set)

    matched_all = 0
    matched_alpha = 0
    total_alpha = sum(1 for w in word_exams if w.isalpha())

    for w in sorted(word_exams):
        exams = word_exams[w]
        freq = word_freq[w]
        is_alpha = w.isalpha()

        if w in CURATED_OVERRIDES:
            ph, lines = CURATED_OVERRIDES[w]
            entry: dict = {"t": lines, "e": encode_exams(exams)}
            if ph:
                entry["p"] = ph
            if freq > 1:
                entry["n"] = freq
            entries[w] = entry
            matched_all += 1
            if is_alpha:
                matched_alpha += 1
            continue

        rec = get_ec(w)
        own_ph = ""
        own_lines: list[str] = []
        raw_tr = ""
        lemma: str | None = None
        form_tag = ""

        if rec:
            own_ph = normalize_phonetic(rec[0])
            raw_tr = rec[1]
            own_lines, is_pure_ref = clean_translation(raw_tr)
            ex_lemma, ex_form, _ = parse_exchange(rec[2])
            if ex_lemma and ex_lemma != w and has_valid_tr(ex_lemma):
                lemma = ex_lemma
                form_tag = ex_form
            elif is_pure_ref and w in reverse_inflect:
                rev_lemma, rev_tag = reverse_inflect[w]
                if has_valid_tr(rev_lemma):
                    lemma = rev_lemma
                    form_tag = rev_tag

        if not own_lines and not lemma and w in reverse_inflect:
            rev_lemma, rev_tag = reverse_inflect[w]
            if rev_lemma != w and has_valid_tr(rev_lemma):
                lemma = rev_lemma
                form_tag = rev_tag

        if not own_lines and not lemma:
            for cand, cand_tag in suffix_candidates(w):
                if has_valid_tr(cand):
                    lemma = cand
                    form_tag = cand_tag
                    break

        if not own_lines and not lemma:
            continue

        matched_all += 1
        if is_alpha:
            matched_alpha += 1

        entry = {"e": encode_exams(exams)}
        if own_ph:
            entry["p"] = own_ph
        if freq > 1:
            entry["n"] = freq

        if lemma:
            needed_lemmas[lemma].update(exams)
            entry["l"] = lemma
            if form_tag:
                entry["f"] = form_tag
            # Keep own_lines only if they add distinct meaning beyond a pure inflection note.
            if own_lines and not is_redundant_inflection_translation(raw_tr, own_lines, lemma):
                entry["t"] = own_lines
        else:
            entry["t"] = own_lines

        entries[w] = entry

    # Second pass: ensure every referenced lemma exists in `entries` with its own clean translation.
    added_lemmas = 0
    for lemma, inherited_exams in sorted(needed_lemmas.items()):
        if lemma in entries:
            # Ensure base lemma has `t` (never leave a lemma chain without meanings).
            if "t" not in entries[lemma]:
                if lemma in CURATED_OVERRIDES:
                    ph, lines = CURATED_OVERRIDES[lemma]
                    entries[lemma]["t"] = lines
                    if ph and "p" not in entries[lemma]:
                        entries[lemma]["p"] = ph
                else:
                    rec = get_ec(lemma)
                    if rec:
                        lines, _ = clean_translation(rec[1])
                        if lines:
                            entries[lemma]["t"] = lines
            continue

        if lemma in CURATED_OVERRIDES:
            ph, lines = CURATED_OVERRIDES[lemma]
            entry = {"t": lines, "e": encode_exams(inherited_exams)}
            if ph:
                entry["p"] = ph
            entries[lemma] = entry
            added_lemmas += 1
            continue

        rec = get_ec(lemma)
        if not rec:
            continue
        lines, _ = clean_translation(rec[1])
        if not lines:
            continue
        ph = normalize_phonetic(rec[0])
        entry = {"t": lines, "e": encode_exams(inherited_exams)}
        if ph:
            entry["p"] = ph
        entries[lemma] = entry
        added_lemmas += 1

    # Third pass: verify no dangling `l` references and every entry resolves to non-empty meanings.
    for w, entry in list(entries.items()):
        l_ref = entry.get("l")
        if l_ref and (l_ref not in entries or "t" not in entries[l_ref]):
            entry.pop("l", None)
            entry.pop("f", None)
            if "t" not in entry:
                del entries[w]

    payload = {
        "meta": {
            "version": 1,
            "source": "ECDICT (skywind3000/ECDICT, MIT License)",
            "exams": ["cet4", "cet6", "kaoyan"],
            "word_count": len(entries),
            "corpus_unique_tokens": len(word_exams),
            "corpus_alpha_total": total_alpha,
            "corpus_alpha_matched": matched_alpha,
            "coverage_pct": round(matched_alpha / total_alpha * 100, 2) if total_alpha else 0.0,
            "added_base_lemmas": added_lemmas,
        },
        "words": entries,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(out_path, "wb", compresslevel=9) as gz:
        gz.write(raw_bytes)

    gz_size = out_path.stat().st_size
    print(f"Corpus unique tokens:  {len(word_exams)} (alphabetic: {total_alpha})")
    print(f"Matched tokens:        {matched_all} (alphabetic: {matched_alpha}, coverage: {matched_alpha / total_alpha * 100:.2f}%)")
    print(f"Added base lemmas:     {added_lemmas}")
    print(f"Final dictionary size: {len(entries)} entries")
    print(f"Raw JSON bytes:        {len(raw_bytes):,} ({len(raw_bytes) / 1024:.1f} KB)")
    print(f"Gzipped output:        {gz_size:,} bytes ({gz_size / 1024:.1f} KB) -> {out_path}")

    samples = ["abandoned", "abandon", "companies", "company", "running", "run", "substantial", "unprecedented", "went", "millennials", "a", "ai"]
    print("\nSample entries:")
    for s in samples:
        print(f"  {s}: {json.dumps(entries.get(s), ensure_ascii=False)}")

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build offline CET-4/6 & Kaoyan corpus dictionary.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to seed/cet6.db (opened read-only)")
    parser.add_argument("--ecdict", type=Path, required=True, help="Path to MIT-licensed ecdict.csv")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output .json.gz path")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        print(f"Error: database not found: {args.db}", file=sys.stderr)
        return 1
    if not args.ecdict.is_file():
        print(f"Error: ecdict.csv not found: {args.ecdict}", file=sys.stderr)
        return 1
    build_dictionary(args.db, args.ecdict, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
