"""离线真题词典查询路由（严格限定四六级、考研真题语料词汇）。"""
from __future__ import annotations

import bisect
import gzip
import json
import re
import sys
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

router = APIRouter()

DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "corpus_dict.json.gz"


def _resolve_data_path() -> Path:
    if DATA_PATH.is_file():
        return DATA_PATH
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "app" / "data" / "corpus_dict.json.gz"
        if bundled.is_file():
            return bundled
    return DATA_PATH

_LOCK = threading.Lock()
_CACHE: dict[str, Any] | None = None

_STRIP_CHARS = " \t\r\n.,;:!?\"'()[]{}<>—–-/\\…·“”‘’，。；：！？（）【】《》、"
_VALID_CLEAN_RE = re.compile(r"^[a-z]+(?:['-][a-z]+)*$")

_EXAM_EXPAND = {"4": "cet4", "6": "cet6", "k": "kaoyan"}
_FORM_LABELS = {
    "p": "过去式",
    "d": "过去分词",
    "dp": "过去式/过去分词",
    "pd": "过去式/过去分词",
    "i": "现在分词",
    "s": "复数",
    "3": "第三人称单数",
    "s3": "复数/第三人称单数",
    "3s": "复数/第三人称单数",
    "r": "比较级",
    "t": "最高级",
    "ly": "副词形式",
}

NOT_IN_CORPUS_REASON = "该词未出现在四六级/考研真题词库中"


class BatchLookupRequest(BaseModel):
    words: list[str] = Field(default_factory=list, max_length=100)


def _load_dict() -> dict[str, Any]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    with _LOCK:
        if _CACHE is not None:
            return _CACHE
        data_path = _resolve_data_path()
        if not data_path.is_file():
            _CACHE = {"meta": {}, "words": {}, "sorted_words": []}
            return _CACHE
        with gzip.open(data_path, "rb") as gz:
            raw = json.loads(gz.read().decode("utf-8"))
        words: dict[str, dict[str, Any]] = raw.get("words") or {}
        sorted_words = sorted(words.keys())
        _CACHE = {
            "meta": raw.get("meta") or {},
            "words": words,
            "sorted_words": sorted_words,
        }
        return _CACHE


def _clean_query(raw: str) -> str:
    s = (raw or "").replace("’", "'").replace("‘", "'").strip(_STRIP_CHARS).lower()
    # Strip trailing possessive apostrophe left after stripping punctuation (e.g. "workers'").
    while s.endswith("'") and len(s) > 1:
        s = s[:-1]
    return s


def _expand_exams(code: str) -> list[str]:
    return [_EXAM_EXPAND[ch] for ch in ("4", "6", "k") if ch in code]


def _pick_primary_sense(lemma_meanings: list[str], form_tag: str) -> tuple[str, str]:
    """Select the most relevant (pos, concise_senses) from lemma_meanings for an inflection."""
    if not lemma_meanings:
        return "", ""
    preferred_prefixes: tuple[str, ...] = ()
    if any(ch in form_tag for ch in ("p", "d", "i", "3")):
        preferred_prefixes = ("vt.", "vi.", "v.")
    elif "s" in form_tag:
        preferred_prefixes = ("n.",)
    elif form_tag in ("r", "t", "ly"):
        preferred_prefixes = ("adj.", "adv.")

    chosen = lemma_meanings[0]
    if preferred_prefixes:
        for line in lemma_meanings:
            if line.startswith(preferred_prefixes):
                chosen = line
                break

    pos = ""
    body = chosen
    m = re.match(r"^([a-z]+\.)\s*(.*)$", chosen)
    if m:
        pos = m.group(1)
        body = m.group(2)
        if pos in ("vt.", "vi.") and any(ch in form_tag for ch in ("p", "d", "i", "3")):
            pos = "v."
    senses = [seg.strip() for seg in body.split("；") if seg.strip()]
    concise = "；".join(senses[:3]) if senses else body
    return pos, concise


def _format_entry(word: str, entry: dict[str, Any], words: dict[str, dict[str, Any]]) -> dict[str, Any]:
    lemma = entry.get("l")
    form_tag = entry.get("f", "")
    own_meanings: list[str] = list(entry.get("t") or [])
    lemma_meanings: list[str] = []
    phonetic = entry.get("p", "")

    if lemma and lemma in words:
        lemma_entry = words[lemma]
        lemma_meanings = list(lemma_entry.get("t") or [])
        label = _FORM_LABELS.get(form_tag, "变形")
        pos, concise = _pick_primary_sense(lemma_meanings, form_tag)
        if concise:
            inflect_line = f"{pos} {concise}（{lemma} 的{label}）".strip()
        else:
            inflect_line = f"{lemma} 的{label}"
        meanings = own_meanings + [inflect_line]
    else:
        meanings = own_meanings

    return {
        "word": word,
        "lemma": lemma,
        "phonetic": phonetic,
        "meanings": meanings,
        "lemma_meanings": lemma_meanings,
        "exams": _expand_exams(entry.get("e", "")),
    }


def _brief_meaning(word: str, entry: dict[str, Any], words: dict[str, dict[str, Any]]) -> str:
    formatted = _format_entry(word, entry, words)
    if not formatted["meanings"]:
        return ""
    first = formatted["meanings"][0]
    return first if len(first) <= 44 else first[:43] + "…"


def _morphological_candidates(word: str) -> list[tuple[str, str]]:
    """Runtime fallback candidates checked strictly against words present in corpus_dict."""
    cands: list[tuple[str, str]] = []
    if word.endswith("'s") and len(word) > 2:
        cands.append((word[:-2], ""))

    if len(word) >= 4:
        # British -> American spelling
        if word.endswith("isation") and len(word) > 7:
            cands.append((word[:-7] + "ization", ""))
        elif word.endswith("ising") and len(word) > 5:
            cands.append((word[:-5] + "izing", "i"))
            cands.append((word[:-5] + "ize", "i"))
        elif word.endswith("ised") and len(word) > 4:
            cands.append((word[:-4] + "ized", "dp"))
            cands.append((word[:-4] + "ize", "dp"))
        elif word.endswith("ise") and len(word) > 4:
            cands.append((word[:-3] + "ize", ""))
        elif word.endswith("our") and len(word) > 4:
            cands.append((word[:-3] + "or", ""))

        # Plurals / 3rd person singular
        if word.endswith("ies") and len(word) > 4:
            cands.append((word[:-3] + "y", "s3"))
        if word.endswith("ves") and len(word) > 4:
            cands.append((word[:-3] + "f", "s"))
            cands.append((word[:-3] + "fe", "s"))
        if word.endswith(("shes", "ches", "xes", "zes", "ses", "oes")) and len(word) > 4:
            cands.append((word[:-2], "s3"))
        if word.endswith("s") and not word.endswith(("ss", "us", "is")):
            cands.append((word[:-1], "s3"))

        # -ed
        if word.endswith("ied") and len(word) > 4:
            cands.append((word[:-3] + "y", "dp"))
        if word.endswith("ed") and len(word) > 4:
            stem = word[:-2]
            cands.append((stem, "dp"))
            cands.append((stem + "e", "dp"))
            if len(stem) >= 3 and stem[-1] == stem[-2]:
                cands.append((stem[:-1], "dp"))

        # -ing
        if word.endswith("ying") and len(word) > 5:
            cands.append((word[:-4] + "ie", "i"))
        if word.endswith("ing") and len(word) > 5:
            stem = word[:-3]
            cands.append((stem, "i"))
            cands.append((stem + "e", "i"))
            if len(stem) >= 3 and stem[-1] == stem[-2]:
                cands.append((stem[:-1], "i"))

        # -er / -est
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

        # -ly
        if word.endswith("ily") and len(word) > 4:
            cands.append((word[:-3] + "y", "ly"))
        if word.endswith("ally") and len(word) > 5:
            cands.append((word[:-4] + "al", "ly"))
            cands.append((word[:-4] + "ic", "ly"))
        if word.endswith("ly") and len(word) > 4:
            cands.append((word[:-2], "ly"))
            cands.append((word[:-1] + "e", "ly"))

    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for cand, tag in cands:
        if cand != word and len(cand) >= 2 and cand not in seen:
            seen.add(cand)
            out.append((cand, tag))
    return out


def _suggest_prefix(prefix: str, limit: int = 8) -> list[dict[str, Any]]:
    if not prefix:
        return []
    store = _load_dict()
    words: dict[str, dict[str, Any]] = store["words"]
    sorted_words: list[str] = store["sorted_words"]

    idx = bisect.bisect_left(sorted_words, prefix)
    matches: list[str] = []
    for i in range(idx, len(sorted_words)):
        w = sorted_words[i]
        if not w.startswith(prefix):
            break
        matches.append(w)

    matches.sort(
        key=lambda w: (
            0 if w == prefix else 1,
            -len(words[w].get("e", "")),
            len(w),
            -words[w].get("n", 1),
            w,
        )
    )
    out: list[dict[str, Any]] = []
    for w in matches[:limit]:
        entry = words[w]
        out.append({
            "word": w,
            "phonetic": entry.get("p", ""),
            "brief": _brief_meaning(w, entry, words),
            "exams": _expand_exams(entry.get("e", "")),
        })
    return out


def _lookup_cleaned(cleaned: str, raw_query: str, include_suggestions: bool = True) -> dict[str, Any]:
    if not cleaned or not _VALID_CLEAN_RE.match(cleaned):
        return {
            "query": raw_query,
            "found": False,
            "word": None,
            "lemma": None,
            "phonetic": "",
            "meanings": [],
            "lemma_meanings": [],
            "exams": [],
            "reason": "请输入有效的英文单词" if not cleaned else NOT_IN_CORPUS_REASON,
            "suggestions": _suggest_prefix(re.sub(r"[^a-z'-]", "", cleaned), limit=8) if include_suggestions and cleaned else [],
        }

    store = _load_dict()
    words: dict[str, dict[str, Any]] = store["words"]

    # 1. Exact match in corpus dictionary.
    if cleaned in words:
        formatted = _format_entry(cleaned, words[cleaned], words)
        return {
            "query": raw_query,
            "found": True,
            **formatted,
            "suggestions": [],
        }

    # 2. Morphological fallback strictly against entries existing in the corpus dictionary.
    for cand, form_tag in _morphological_candidates(cleaned):
        if cand not in words:
            continue
        cand_entry = words[cand]
        # Possessive "'s" resolves straight to the base corpus entry.
        if not form_tag:
            formatted = _format_entry(cand, cand_entry, words)
            return {
                "query": raw_query,
                "found": True,
                **formatted,
                "suggestions": [],
            }
        # Inflected fallback: resolve to the base lemma inside the corpus dict.
        base_word = cand_entry.get("l") or cand
        base_entry = words.get(base_word, cand_entry)
        synth_entry = {
            "p": "",
            "l": base_word,
            "f": form_tag,
            "e": base_entry.get("e", cand_entry.get("e", "")),
        }
        formatted = _format_entry(cleaned, synth_entry, words)
        return {
            "query": raw_query,
            "found": True,
            **formatted,
            "suggestions": [],
        }

    return {
        "query": raw_query,
        "found": False,
        "word": None,
        "lemma": None,
        "phonetic": "",
        "meanings": [],
        "lemma_meanings": [],
        "exams": [],
        "reason": NOT_IN_CORPUS_REASON,
        "suggestions": _suggest_prefix(cleaned, limit=8) if include_suggestions else [],
    }


@router.get("/api/dict")
def lookup_word(q: str = Query(default="", max_length=120)):
    """离线查询四六级/考研真题词库中的单个单词。"""
    cleaned = _clean_query(q)
    return _lookup_cleaned(cleaned, q, include_suggestions=True)


@router.get("/api/dict/suggest")
def suggest_words(
    q: str = Query(default="", max_length=80),
    limit: int = Query(default=10, ge=1, le=30),
):
    """基于真题词库的快速前缀联想。"""
    cleaned = _clean_query(q)
    return {
        "query": q,
        "suggestions": _suggest_prefix(cleaned, limit=limit) if cleaned else [],
    }


@router.post("/api/dict/batch")
def batch_lookup(body: BatchLookupRequest):
    """批量查询一批划词/生词的释义（最多 100 词，自动去重清洗）。"""
    items: dict[str, dict[str, Any]] = {}
    for raw in body.words:
        cleaned = _clean_query(raw)
        if not cleaned or cleaned in items:
            continue
        res = _lookup_cleaned(cleaned, raw, include_suggestions=False)
        items[cleaned] = {
            "word": res["word"],
            "lemma": res["lemma"],
            "phonetic": res["phonetic"],
            "meanings": res["meanings"],
            "exams": res["exams"],
            "found": res["found"],
        }
    return {"items": items}
