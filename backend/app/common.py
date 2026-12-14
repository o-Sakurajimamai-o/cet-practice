"""共享常量、路径访问器与领域辅助函数（供各路由模块复用）。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import ielts_grading, kaoyan

SECTION_CN = {
    "listening": "听力", "cloze": "选词填空", "matching": "长篇阅读",
    "reading1": "仔细阅读一", "reading2": "仔细阅读二", "reading3": "阅读三",
    "writing": "写作", "translation": "翻译",
}
SECTION_ORDER = ["listening", "cloze", "matching", "reading1", "reading2", "reading3", "writing", "translation"]
SECTION_ORDER_SQL = (
    "CASE section WHEN 'listening' THEN 1 WHEN 'cloze' THEN 2 "
    "WHEN 'matching' THEN 3 WHEN 'reading1' THEN 4 WHEN 'reading2' THEN 5 "
    "WHEN 'reading3' THEN 6 WHEN 'writing' THEN 7 WHEN 'translation' THEN 8 ELSE 9 END"
)
OBJECTIVE_SECTIONS = {"listening", "cloze", "matching", "reading1", "reading2", "reading3"}
OBJECTIVE_QTYPES = ("mcq", "blank", "match", "tfng", "ynng", "fill", "map_match")
ExamType = Literal["cet4", "cet6", "kaoyan", "ielts", "toefl"]
# Papers whose row is gone (orphan marks) fall back to the key pattern; kaoyan.exam_of_key mirrors it.
EXAM_FALLBACK_SQL = (
    "CASE WHEN {key} LIKE 'cet4-%' THEN 'cet4' "
    "WHEN {key} LIKE 'ielts-%' THEN 'ielts' "
    "WHEN {key} LIKE 'toefl-%' THEN 'toefl' "
    "WHEN {key} LIKE '%-kaoyan-%' THEN 'kaoyan' "
    "ELSE 'cet6' END"
)


def _main_module():
    pkg = __package__
    return sys.modules.get(f"{pkg}.main") if pkg else None


def _default_project() -> Path:
    return Path(os.environ.get("CET6_PROJECT_DIR", Path(__file__).resolve().parents[2]))


def get_project() -> Path:
    mod = _main_module()
    if mod is not None and hasattr(mod, "PROJECT"):
        return mod.PROJECT
    return _default_project()


def get_root() -> Path:
    mod = _main_module()
    if mod is not None and hasattr(mod, "ROOT"):
        return mod.ROOT
    project = get_project()
    return Path(os.environ.get("CET_RESOURCE_ROOT", os.environ.get("CET6_RESOURCE_ROOT", project / "resources")))


def get_pdf_root() -> Path | None:
    mod = _main_module()
    if mod is not None and hasattr(mod, "PDF_ROOT"):
        return mod.PDF_ROOT
    return Path(os.environ["CET_PDF_RESOURCE_ROOT"]) if os.environ.get("CET_PDF_RESOURCE_ROOT") else None


def get_audio_edition() -> str:
    mod = _main_module()
    if mod is not None and hasattr(mod, "AUDIO_EDITION"):
        return mod.AUDIO_EDITION
    return os.environ.get("CET_AUDIO_EDITION", "WithAudio")


def get_settings_path() -> Path:
    if os.environ.get("CET_SETTINGS_PATH"):
        return Path(os.environ["CET_SETTINGS_PATH"]).expanduser().resolve()
    return (get_project() / "settings.json").resolve()


def set_runtime_paths(
    *,
    root: Path | None = None,
    pdf_root: Path | None = ...,
    audio_edition: str | None = None,
) -> None:
    """Update live runtime resource roots on the active main module and env vars."""
    mod = _main_module()
    if root is not None:
        if mod is not None:
            mod.ROOT = root
        os.environ["CET_RESOURCE_ROOT"] = str(root)
        os.environ["CET6_RESOURCE_ROOT"] = str(root)
    if pdf_root is not ...:
        if mod is not None:
            mod.PDF_ROOT = pdf_root
        if pdf_root is None:
            os.environ.pop("CET_PDF_RESOURCE_ROOT", None)
        else:
            os.environ["CET_PDF_RESOURCE_ROOT"] = str(pdf_root)
    if audio_edition is not None:
        if mod is not None:
            mod.AUDIO_EDITION = audio_edition
        os.environ["CET_AUDIO_EDITION"] = audio_edition


def _section_cn_map(exam: str | None) -> dict[str, str]:
    if exam == "kaoyan":
        return kaoyan.SECTION_CN
    if exam == "ielts":
        return ielts_grading.IELTS_SECTION_CN
    if exam == "toefl":
        return ielts_grading.TOEFL_SECTION_CN
    return SECTION_CN


def _section_cn(section: str, exam: str | None) -> str:
    if exam == "kaoyan":
        return kaoyan.section_label(section)
    return _section_cn_map(exam).get(section, SECTION_CN.get(section, section))


def _has_table(conn, name: str) -> bool:
    # Tables added after a database was created exist only once init_db has run on it.
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _ids(values) -> tuple[list, str]:
    values = list(dict.fromkeys(values))
    return values, ",".join("?" for _ in values)


def _kaoyan_layouts(conn, paper_ids) -> dict[int, dict]:
    """Paper-wide kaoyan facts (Part B variant, translation sentences, cloze text): two queries for any number of papers."""
    ids, ph = _ids(paper_ids)
    if not ids:
        return {}
    mats = conn.execute(
        f"SELECT paper_id, section, group_key, directions, content_json FROM section_materials "
        f"WHERE paper_id IN ({ph}) AND section IN ('cloze','matching','translation') ORDER BY paper_id, section, group_key",
        ids,
    ).fetchall()
    qs = conn.execute(
        f"SELECT paper_id, section, q_no, stem, options_json, answer FROM questions "
        f"WHERE paper_id IN ({ph}) AND section IN ('matching','translation') ORDER BY paper_id, q_no",
        ids,
    ).fetchall()
    return {
        pid: kaoyan.paper_layout([m for m in mats if m["paper_id"] == pid], [q for q in qs if q["paper_id"] == pid])
        for pid in ids
    }


class _KaoyanContext:
    """Facts shared by the kaoyan questions of one response, read once: layouts, answer checks, source URLs."""

    def __init__(self, layouts=None, checks=None, urls=None):
        self.layouts, self.checks, self.urls = layouts or {}, checks or {}, urls or {}


def _kaoyan_context(conn, rows, with_answer: bool) -> _KaoyanContext:
    """rows: the kaoyan question rows of one response (with uid, paper_id, section)."""
    paper_ids, paper_ph = _ids(r["paper_id"] for r in rows)
    uids, ph = _ids(r["uid"] for r in rows if with_answer and r["section"] in OBJECTIVE_SECTIONS)
    checks = urls = None
    if uids and _has_table(conn, "answer_checks"):
        checks = {r["uid"]: r for r in conn.execute(f"SELECT * FROM answer_checks WHERE uid IN ({ph})", uids)}
    if uids and _has_table(conn, "kaoyan_canonical"):
        urls = {
            r["paper_id"]: r["source_url"]
            for r in conn.execute(
                f"SELECT paper_id, source_url FROM kaoyan_canonical WHERE paper_id IN ({paper_ph})",
                paper_ids,
            )
        }
    return _KaoyanContext(_kaoyan_layouts(conn, paper_ids), checks, urls)


def _question_or_404(conn, uid: str):
    row = conn.execute("SELECT * FROM questions WHERE uid=?", (uid,)).fetchone()
    if row is None:
        raise HTTPException(404, "题目不存在")
    return row


def _paper_or_404(conn, paper_key: str):
    row = conn.execute("SELECT * FROM papers WHERE paper_key=?", (paper_key,)).fetchone()
    if row is None:
        raise HTTPException(404, "试卷不存在")
    return row


def _session_or_404(conn, sid: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    if row is None:
        raise HTTPException(404, "会话不存在")
    return row


def _scope_uids(conn, sess: sqlite3.Row) -> list[str]:
    try:
        scope = json.loads(sess["scope_json"] or "[]")
        if not isinstance(scope, list) or any(not isinstance(uid, str) for uid in scope):
            raise ValueError("scope")
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "练习范围数据损坏，无法恢复该会话") from exc
    if scope:
        return list(dict.fromkeys(scope))
    paper = conn.execute("SELECT exam_type FROM papers WHERE id=?", (sess["paper_id"],)).fetchone()
    # Kaoyan q_no already runs in exam order (完形 → 阅读 A → 新题型 → 翻译 → 写作).
    order = "q_no" if paper and paper["exam_type"] == "kaoyan" else f"{SECTION_ORDER_SQL}, q_index"
    return [
        r["uid"]
        for r in conn.execute(
            f"SELECT uid FROM questions WHERE paper_id=? ORDER BY {order}",
            (sess["paper_id"],),
        ).fetchall()
    ]


def _choice_keys(conn, question) -> set[str]:
    qtype = question["qtype"]
    if qtype == "tfng":
        return set(ielts_grading.TFNG_KEYS)
    if qtype == "ynng":
        return set(ielts_grading.YNNG_KEYS)
    options = json.loads(question["options_json"] or "[]")
    keys = {item["key"] for item in options if isinstance(item, dict) and isinstance(item.get("key"), str)}
    if qtype in ("match", "map_match"):
        material = conn.execute(
            "SELECT content_json FROM section_materials WHERE paper_id=? AND section=? AND group_key=?",
            (question["paper_id"], question["section"], question["group_key"] or ""),
        ).fetchone()
        if material:
            content = json.loads(material["content_json"] or "{}")
            keys.update(
                p["label"]
                for p in content.get("paragraphs", [])
                if isinstance(p, dict) and isinstance(p.get("label"), str)
            )
            keys.update(
                str(lbl).upper()
                for lbl in content.get("map_labels", [])
                if isinstance(lbl, str) and lbl.strip()
            )
    # Missing source options do not make a valid A-Z key impossible to correct.
    return keys or set("ABCD" if qtype == "mcq" else "ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _normalize_answer(conn, question, value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(400, "作答必须是选项字母或文本")
    if question["section"] not in OBJECTIVE_SECTIONS:
        return value
    if question["qtype"] == "fill":
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 200:
            raise HTTPException(400, "填空作答不能超过 200 字符")
        return cleaned
    value = value.strip().upper()
    if not value:
        return None
    if value not in _choice_keys(conn, question):
        raise HTTPException(400, f"{question['uid']} 的选项无效")
    return value


def _normalize_fix(conn, question, field: str, value):
    if field == "answer":
        if question["section"] not in OBJECTIVE_SECTIONS:
            raise HTTPException(400, "仅支持校正客观题的选项答案")
        return _normalize_answer(conn, question, value)
    if field == "stem":
        if value is not None and (not isinstance(value, str) or len(value) > 8000):
            raise HTTPException(400, "题干必须为不超过 8000 字符的文本或空值")
        return value
    raise HTTPException(400, "不支持的校正字段")


def _question_public(
    r: sqlite3.Row,
    with_answer: bool = False,
    exam: str | None = None,
    ky: _KaoyanContext | None = None,
) -> dict:
    exam = exam or kaoyan.exam_of_key(r["paper_key"])
    flags = json.loads(r["flags_json"] or "[]")
    ajson = json.loads(r["analysis_json"] or "{}") if r["analysis_json"] else {}
    d = {
        "uid": r["uid"], "paper_key": r["paper_key"], "exam_type": exam,
        "section": r["section"], "section_cn": _section_cn(r["section"], exam),
        "q_no": r["q_no"], "q_index": r["q_index"], "qtype": r["qtype"],
        "group_key": r["group_key"], "stem": r["stem"],
        "options": json.loads(r["options_json"] or "[]"),
        # Kaoyan rows store an object (canonical type, category); the UI only knows flag lists.
        "status": r["status"], "flags": flags if isinstance(flags, list) else [],
        "source_file": r["source_file"], "source_page": r["source_page"],
        "has_answer": r["answer"] is not None,
        "has_analysis": bool(r["analysis_text"]),
    }
    if isinstance(ajson, dict) and ajson.get("word_limit"):
        d["word_limit"] = ajson["word_limit"]
    if exam == "kaoyan":
        return _kaoyan_question(r, d, with_answer, ky or _KaoyanContext())
    if with_answer:
        d["answer"] = r["answer"]
        d["answer_source"] = r["answer_source"]
        d["analysis_text"] = r["analysis_text"]
        d["answer_word"] = ajson.get("answer_word", "") if isinstance(ajson, dict) else ""
        if r["qtype"] == "blank" and r["manual_locked"]:
            # Derive the displayed word from the corrected key without rewriting analysis.
            d["answer_word"] = next((o.get("text", "") for o in d["options"] if o.get("key") == r["answer"]), "")
    return d


def _kaoyan_question(r: sqlite3.Row, d: dict, with_answer: bool, ky: _KaoyanContext) -> dict:
    variant = kaoyan.question_variant(r["section"], ky.layouts.get(r["paper_id"]), r["answer"])
    # source_file is a lazynote section URL, not a local PDF: expose it as source_url so no 原 PDF link breaks.
    d.update(
        section_cn=kaoyan.section_label(r["section"], variant),
        variant=variant,
        options=kaoyan.clean_options(d["options"]),
        source_file=None,
        source_url=r["source_file"],
    )
    if with_answer:
        d["answer"] = r["answer"]
        d["answer_source"] = kaoyan.answer_source(r["section"])
        d["analysis_text"] = r["analysis_text"]
        d["answer_word"] = kaoyan.answer_word(r["section"], d["options"], r["answer"])
        if r["section"] in OBJECTIVE_SECTIONS:
            url = ky.urls.get(r["paper_id"]) or (
                r["answer_source"] if str(r["answer_source"] or "").startswith("http") else None
            )
            d["answer_check"] = kaoyan.answer_check(r["answer"], r["manual_locked"], ky.checks.get(r["uid"]), url)
    return d


def _kaoyan_paper(p) -> dict:
    """A kaoyan paper row plus its track, title and coverage note (month is never meaningful)."""
    return {**dict(p), **kaoyan.paper_fields(p), "coverage_note": kaoyan.coverage_note(p["year"])}


def _kaoyan_sections(
    conn,
    paper_id: int,
    include_refs: bool,
    layout: dict | None = None,
    section: str | None = None,
) -> dict:
    rows = conn.execute(
        "SELECT * FROM section_materials WHERE paper_id=?"
        + (" AND section=?" if section else "")
        + " ORDER BY section, group_key",
        (paper_id, section) if section else (paper_id,),
    ).fetchall()
    if layout is None:
        layout = _kaoyan_layouts(conn, [paper_id]).get(paper_id)
    return kaoyan.materials(rows, layout, include_refs)


def _safe_source_path(rel_path: str, root: Path | None = None) -> Path:
    """只允许访问题库根目录内的文件，防目录穿越。"""
    root = get_root() if root is None else root
    rel_path = rel_path.replace("\\", "/")
    if ".." in rel_path.split("/") or rel_path.startswith("/") or PureWindowsPath(rel_path).drive or "\x00" in rel_path:
        raise HTTPException(403, "非法路径")
    try:
        p = (root / rel_path).resolve()
    except (OSError, ValueError) as exc:
        raise HTTPException(403, "非法路径") from exc
    if not p.is_relative_to(root.resolve()):
        raise HTTPException(403, "非法路径")
    return p


def _audio_available(path) -> bool:
    if get_audio_edition() == "NoAudio" or not path:
        return False
    try:
        return _safe_source_path(path).is_file()
    except (HTTPException, OSError):
        return False


class TextMark(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    paper_key: str = Field(min_length=1, max_length=100)
    section: Literal["listening", "cloze", "matching", "reading1", "reading2", "writing", "translation"]
    passage_index: int = Field(ge=0, le=999999)
    start_offset: int = Field(ge=0, le=1000000)
    end_offset: int = Field(ge=1, le=1000000)
    text: str = Field(min_length=1, max_length=500)
    created_at: str


def _validate_mark(conn, row):
    try:
        mark = TextMark(**row)
        uuid.UUID(mark.id)
        datetime.fromisoformat(mark.created_at)
        if mark.end_offset <= mark.start_offset or mark.end_offset - mark.start_offset != len(mark.text.encode("utf-16-le")) // 2:
            raise ValueError("offset")
        if not conn.execute("SELECT 1 FROM papers WHERE paper_key=?", (mark.paper_key,)).fetchone():
            raise ValueError("paper")
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, "标记记录无效") from exc
    return mark.model_dump()
