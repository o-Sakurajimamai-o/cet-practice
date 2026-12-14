"""雅思 / 托福专属分区常量与雅思填空容错自动判分引擎（纯标准库）。"""
from __future__ import annotations

import itertools
import re

IELTS_SECTION_CN: dict[str, str] = {
    "listening": "听力 Listening",
    "reading1": "阅读 Passage 1",
    "reading2": "阅读 Passage 2",
    "reading3": "阅读 Passage 3",
    "writing": "写作 Writing",
}

TOEFL_SECTION_CN: dict[str, str] = {
    "reading1": "阅读 Reading",
    "listening": "听力 Listening",
    "writing": "写作 Writing",
}

TFNG_KEYS = {"TRUE", "FALSE", "NOT GIVEN"}
YNNG_KEYS = {"YES", "NO", "NOT GIVEN"}

# Common British <-> American spelling equivalents (normalized to canonical American form).
_UK_TO_US: dict[str, str] = {
    "aeroplane": "airplane",
    "aeroplanes": "airplanes",
    "aluminium": "aluminum",
    "analyse": "analyze",
    "analysed": "analyzed",
    "analyses": "analyzes",
    "analysing": "analyzing",
    "apologise": "apologize",
    "apologised": "apologized",
    "apologising": "apologizing",
    "behaviour": "behavior",
    "behaviours": "behaviors",
    "cancelled": "canceled",
    "cancelling": "canceling",
    "catalogue": "catalog",
    "catalogues": "catalogs",
    "categorise": "categorize",
    "centre": "center",
    "centres": "centers",
    "cheque": "check",
    "cheques": "checks",
    "colour": "color",
    "coloured": "colored",
    "colourful": "colorful",
    "colours": "colors",
    "criticise": "criticize",
    "criticised": "criticized",
    "defence": "defense",
    "dialogue": "dialog",
    "dialogues": "dialogs",
    "emphasise": "emphasize",
    "emphasised": "emphasized",
    "enrol": "enroll",
    "enrolment": "enrollment",
    "favour": "favor",
    "favourable": "favorable",
    "favourite": "favorite",
    "favourites": "favorites",
    "fibre": "fiber",
    "flavour": "flavor",
    "flavours": "flavors",
    "fulfil": "fulfill",
    "fulfilment": "fulfillment",
    "grey": "gray",
    "harbour": "harbor",
    "honour": "honor",
    "humour": "humor",
    "jewellery": "jewelry",
    "kilometre": "kilometer",
    "kilometres": "kilometers",
    "labour": "labor",
    "licence": "license",
    "litre": "liter",
    "litres": "liters",
    "maximise": "maximize",
    "memorise": "memorize",
    "metre": "meter",
    "metres": "meters",
    "minimise": "minimize",
    "modelling": "modeling",
    "mould": "mold",
    "neighbour": "neighbor",
    "neighbourhood": "neighborhood",
    "neighbours": "neighbors",
    "offence": "offense",
    "organise": "organize",
    "organised": "organized",
    "organising": "organizing",
    "paralyse": "paralyze",
    "plough": "plow",
    "practise": "practice",
    "practised": "practiced",
    "practising": "practicing",
    "prioritise": "prioritize",
    "programme": "program",
    "programmes": "programs",
    "realise": "realize",
    "realised": "realized",
    "realising": "realizing",
    "recognise": "recognize",
    "recognised": "recognized",
    "recognising": "recognizing",
    "rumour": "rumor",
    "sceptical": "skeptical",
    "skilful": "skillful",
    "specialise": "specialize",
    "specialised": "specialized",
    "summarise": "summarize",
    "summarised": "summarized",
    "theatre": "theater",
    "theatres": "theaters",
    "travelled": "traveled",
    "traveller": "traveler",
    "travellers": "travelers",
    "travelling": "traveling",
    "tyre": "tire",
    "tyres": "tires",
    "utilise": "utilize",
}

_NUMBER_WORDS: dict[str, str] = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
    "hundred": "100",
}

_OPTIONAL_PAREN_RE = re.compile(r"\(([^()]{1,40})\)")
_CLEAN_PUNCT_RE = re.compile(r"[^\w\s'\-%£$€¥.]")
_WS_RE = re.compile(r"\s+")


def _canonical_word(word: str) -> str:
    w = word.lower().strip(".,;:!?\"'")
    if not w:
        return ""
    if w in _NUMBER_WORDS:
        return _NUMBER_WORDS[w]
    if w in _UK_TO_US:
        return _UK_TO_US[w]
    if len(w) > 5 and w.endswith("isation"):
        return w[:-7] + "ization"
    if len(w) > 5 and w.endswith("isations"):
        return w[:-8] + "izations"
    if len(w) > 4 and w.endswith("ise"):
        return w[:-3] + "ize"
    if len(w) > 5 and w.endswith("ised"):
        return w[:-4] + "ized"
    if len(w) > 6 and w.endswith("ising"):
        return w[:-5] + "izing"
    return w


def normalize_fill_text(raw: str) -> str:
    """Normalize an IELTS short-answer / gap-fill string for tolerant comparison."""
    s = (raw or "").replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
    s = s.replace("-", " ")
    s = _CLEAN_PUNCT_RE.sub(" ", s)
    tokens = [_canonical_word(tok) for tok in _WS_RE.split(s.strip()) if tok]
    return " ".join(tok for tok in tokens if tok)


def _expand_optional_parens(expr: str) -> list[str]:
    """Expand `(opt)` groups into all combinations (up to 4 optional groups)."""
    matches = list(_OPTIONAL_PAREN_RE.finditer(expr))
    if not matches or len(matches) > 4:
        return [expr]
    variants: list[str] = []
    for mask in itertools.product((False, True), repeat=len(matches)):
        out = []
        last = 0
        for m, include in zip(matches, mask):
            out.append(expr[last:m.start()])
            if include:
                out.append(m.group(1))
            last = m.end()
        out.append(expr[last:])
        variants.append("".join(out))
    return variants


def expand_expected_answers(expected: str) -> set[str]:
    """Return all normalized acceptable answers from a key like `(the) colour / color; 15`."""
    accepted: set[str] = set()
    for alt in re.split(r"\s*[/|;]\s*", expected or ""):
        alt = alt.strip()
        if not alt:
            continue
        for variant in _expand_optional_parens(alt):
            norm = normalize_fill_text(variant)
            if norm:
                accepted.add(norm)
    return accepted


def grade_fill_answer(user_answer: str | None, expected_answer: str | None) -> bool:
    """Grade an IELTS fill-in-the-blank answer with tolerant normalization."""
    if not user_answer or not expected_answer:
        return False
    norm_user = normalize_fill_text(user_answer)
    if not norm_user:
        return False
    return norm_user in expand_expected_answers(expected_answer)
