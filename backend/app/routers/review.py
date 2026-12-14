"""解析、收藏、笔记、人工校正、错题本与题库导入报告路由。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db, kaoyan
from ..common import (
    ExamType,
    SECTION_CN,
    _has_table,
    _ids,
    _kaoyan_context,
    _kaoyan_layouts,
    _kaoyan_sections,
    _normalize_fix,
    _question_or_404,
    _question_public,
    get_project,
)

router = APIRouter()


class NoteBody(BaseModel):
    text: str = Field(max_length=10000)


class FixBody(BaseModel):
    field: str          # answer / stem
    value: Any


@router.get("/api/questions/{uid}")
def question_detail(uid: str, session: int | None = None):
    conn = db.connect()
    try:
        r = conn.execute("SELECT * FROM questions WHERE uid=?", (uid,)).fetchone()
        if r is None:
            raise HTTPException(404, "题目不存在")
        paper = conn.execute("SELECT exam_type FROM papers WHERE id=?", (r["paper_id"],)).fetchone()
        exam = paper["exam_type"] if paper else kaoyan.exam_of_key(r["paper_key"])
        if exam == "kaoyan":
            # The UI records a reveal before opening this, so references and evidence are always included.
            ky = _kaoyan_context(conn, [r], with_answer=True)
            q = _question_public(r, True, exam, ky)
            mats = _kaoyan_sections(conn, r["paper_id"], True, ky.layouts.get(r["paper_id"]), r["section"]).get(
                r["section"], {}
            )
            if session is not None:
                # A practice page asks with its session: until that session is submitted, only this question's own references.
                sess = conn.execute("SELECT submitted_at FROM sessions WHERE id=?", (session,)).fetchone()
                if sess is None or not sess["submitted_at"]:
                    mats = kaoyan.own_references(mats, r)
            q["materials"] = list(mats.values())
        else:
            q = _question_public(r, with_answer=True, exam=exam)
            mats = conn.execute(
                "SELECT * FROM section_materials WHERE paper_id=? AND section=? ORDER BY section, group_key",
                (r["paper_id"], r["section"]),
            ).fetchall()
            q["materials"] = [
                {
                    "group_key": m["group_key"],
                    "directions": m["directions"],
                    "content": json.loads(m["content_json"] or "{}") if m["content_json"] else {},
                    "translation": json.loads(m["translation_json"] or "{}") if m["translation_json"] else {},
                    "analysis_text": m["analysis_text"],
                }
                for m in mats
            ]
        note = conn.execute("SELECT text FROM notes WHERE uid=?", (uid,)).fetchone()
        fav = conn.execute("SELECT 1 FROM favorites WHERE uid=?", (uid,)).fetchone()
        q["note"] = note["text"] if note else ""
        q["favorite"] = bool(fav)
        return q
    finally:
        conn.close()


@router.post("/api/favorites/{uid}")
def add_favorite(uid: str):
    conn = db.connect()
    try:
        _question_or_404(conn, uid)
        conn.execute("INSERT OR IGNORE INTO favorites(uid) VALUES(?)", (uid,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.delete("/api/favorites/{uid}")
def del_favorite(uid: str):
    conn = db.connect()
    try:
        conn.execute("DELETE FROM favorites WHERE uid=?", (uid,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.put("/api/notes/{uid}")
def save_note(uid: str, body: NoteBody):
    conn = db.connect()
    try:
        _question_or_404(conn, uid)
        conn.execute(
            "INSERT INTO notes(uid, text, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(uid) DO UPDATE SET text=excluded.text, "
            "updated_at=excluded.updated_at",
            (uid, body.text, datetime.now().isoformat(timespec="microseconds")),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.post("/api/questions/{uid}/fix")
def manual_fix(uid: str, body: FixBody):
    """人工校正：写入题目并锁定，不再被后续导入覆盖。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        question = _question_or_404(conn, uid)
        value = _normalize_fix(conn, question, body.field, body.value)
        conn.execute(f"UPDATE questions SET {body.field}=?, manual_locked=1 WHERE uid=?", (value, uid))
        conn.execute(
            "INSERT INTO manual_fixes(uid, field, value, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(uid, field) DO UPDATE SET value=excluded.value, created_at=excluded.created_at",
            (uid, body.field, json.dumps(value, ensure_ascii=False), datetime.now().isoformat(timespec="microseconds")),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def _review_papers(conn, rows) -> tuple[dict, dict]:
    """Paper rows and kaoyan layouts behind wrong-book / favorite rows, read once per request."""
    ids, ph = _ids(r["paper_id"] for r in rows)
    papers = (
        {
            p["id"]: p
            for p in conn.execute(
                f"SELECT id, paper_key, exam_type, year, month, set_no FROM papers WHERE id IN ({ph})", ids
            )
        }
        if ids
        else {}
    )
    return papers, _kaoyan_layouts(conn, [pid for pid, p in papers.items() if p["exam_type"] == "kaoyan"])


def _review_row(r, row: dict, papers: dict, layouts: dict) -> dict:
    """Kaoyan rows gain paper and layout fields plus a readable preview; CET rows stay exactly as they were."""
    paper = papers.get(r["paper_id"])
    if paper is None or paper["exam_type"] != "kaoyan":
        return row
    layout = layouts.get(r["paper_id"])
    variant = kaoyan.question_variant(r["section"], layout)
    row.update(
        section_cn=kaoyan.section_label(r["section"], variant),
        options=kaoyan.clean_options(row["options"]),
        exam_type="kaoyan",
        year=paper["year"],
        month=paper["month"],
        set_no=paper["set_no"],
        **kaoyan.paper_fields(paper),
        group_key=r["group_key"],
        variant=variant,
        preview=kaoyan.preview(r["section"], r["q_no"], r["stem"], layout),
    )
    return row


@router.get("/api/review/wrong")
def wrong_book():
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT w.uid, w.wrong_count, w.first_wrong_at, w.last_wrong_at, w.resolved, "
            "q.section, q.q_no, q.stem, q.paper_key, q.options_json, q.answer, q.status, q.flags_json, q.paper_id, q.group_key "
            "FROM wrong_book w JOIN questions q ON q.uid=w.uid "
            "ORDER BY w.resolved ASC, w.last_wrong_at DESC",
        ).fetchall()
        papers, layouts = _review_papers(conn, rows)
        out = []
        for r in rows:
            flags = json.loads(r["flags_json"] or "[]")
            out.append(
                _review_row(
                    r,
                    {
                        "uid": r["uid"],
                        "wrong_count": r["wrong_count"],
                        "last_wrong_at": r["last_wrong_at"],
                        "resolved": bool(r["resolved"]),
                        "section": r["section"],
                        "section_cn": SECTION_CN.get(r["section"], r["section"]),
                        "q_no": r["q_no"],
                        "stem": (r["stem"] or "")[:120],
                        "paper_key": r["paper_key"],
                        "options": json.loads(r["options_json"] or "[]"),
                        "has_answer": r["answer"] is not None,
                        "status": r["status"],
                        "flags": flags if isinstance(flags, list) else [],
                    },
                    papers,
                    layouts,
                )
            )
        return {"wrong": out}
    finally:
        conn.close()


@router.get("/api/review/favorites")
def favorites_list():
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT f.uid, f.created_at, q.section, q.q_no, q.stem, q.paper_key, q.options_json, q.paper_id, q.group_key "
            "FROM favorites f JOIN questions q ON q.uid=f.uid ORDER BY f.created_at DESC",
        ).fetchall()
        papers, layouts = _review_papers(conn, rows)
        return {
            "favorites": [
                _review_row(
                    r,
                    {
                        "uid": r["uid"],
                        "created_at": r["created_at"],
                        "section": r["section"],
                        "section_cn": SECTION_CN.get(r["section"], r["section"]),
                        "q_no": r["q_no"],
                        "stem": (r["stem"] or "")[:120],
                        "paper_key": r["paper_key"],
                        "options": json.loads(r["options_json"] or "[]"),
                    },
                    papers,
                    layouts,
                )
                for r in rows
            ]
        }
    finally:
        conn.close()


def _kaoyan_report(conn, summary: dict, import_issues: list) -> dict:
    """题库报告（考研）：逐套明细、答案核验分布与待核对清单都取自数据库。"""
    papers = conn.execute("SELECT * FROM papers WHERE exam_type='kaoyan' ORDER BY year DESC, set_no").fetchall()
    created = conn.execute("SELECT MAX(created_at) FROM papers WHERE exam_type='kaoyan'").fetchone()[0]
    summary["generated_at"] = created.replace(" ", "T") if created else None
    counts: dict[int, dict] = {}
    for r in conn.execute(
        "SELECT q.paper_id, q.section, COUNT(*) n, SUM(q.answer IS NOT NULL) a FROM questions q "
        "JOIN papers p ON p.id=q.paper_id WHERE p.exam_type='kaoyan' GROUP BY q.paper_id, q.section"
    ):
        counts.setdefault(r["paper_id"], {})[r["section"]] = {"questions": r["n"], "answers": r["a"] or 0}
    with_essay = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT paper_id FROM section_materials WHERE section='writing' AND content_json LIKE '%model_essay%'"
        )
    }
    with_reference = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT paper_id FROM section_materials WHERE section='translation' AND content_json LIKE '%reference_translation%'"
        )
    }
    joined = _has_table(conn, "answer_checks")
    checks = conn.execute(
        "SELECT q.uid, q.paper_id, q.paper_key, q.section, q.q_no, q.answer, q.manual_locked, "
        + (
            "a.status, a.answer AS checked_answer, a.summary "
            if joined
            else "NULL AS status, NULL AS checked_answer, NULL AS summary "
        )
        + "FROM questions q JOIN papers p ON p.id=q.paper_id "
        + ("LEFT JOIN answer_checks a ON a.uid=q.uid " if joined else "")
        + "WHERE p.exam_type='kaoyan' AND q.section IN ('cloze','reading1','matching') ORDER BY q.paper_key, q.q_no"
    ).fetchall()
    statuses: dict[int, list] = {}
    # Ordered by paper, then coverage note, import issues and per-question checks (in q_no order).
    issues = [(r["paper_key"], 1, i, r) for i, r in enumerate(import_issues)]
    for r in checks:
        status = "manual" if r["manual_locked"] else r["status"] or "source_only"
        statuses.setdefault(r["paper_id"], []).append(status)
        base = {"paper_key": r["paper_key"], "section": r["section"], "uid": r["uid"]}
        if status in ("disputed_resolved", "disputed_unresolved"):
            issues.append(
                (
                    r["paper_key"],
                    2,
                    r["q_no"],
                    {
                        **base,
                        "level": "info" if status == "disputed_resolved" else "warn",
                        "message": r["summary"] or kaoyan.CHECK_SUMMARY[status],
                    },
                )
            )
        if r["status"] and status != "manual" and r["checked_answer"] != r["answer"]:
            issues.append(
                (
                    r["paper_key"],
                    2,
                    r["q_no"],
                    {
                        **base,
                        "level": "warn",
                        "message": f"答案核验记录已过期：核对时为 {r['checked_answer'] or '空'}，题库现为 {r['answer'] or '空'}",
                    },
                )
            )
    for p in papers:
        note = kaoyan.coverage_note(p["year"])
        if note:
            issues.append(
                (
                    p["paper_key"],
                    0,
                    0,
                    {"paper_key": p["paper_key"], "section": None, "uid": None, "level": "info", "message": note},
                )
            )
    rows = []
    for p in papers:
        sections = {}
        for section in kaoyan.SECTION_ORDER:
            if section in counts.get(p["id"], {}):
                sections[section] = dict(counts[p["id"]][section])
                if section == "writing":
                    sections[section]["essay"] = p["id"] in with_essay
                elif section == "translation":
                    sections[section]["reference_translation"] = p["id"] in with_reference
        rows.append(
            {
                "paper_key": p["paper_key"],
                **kaoyan.paper_fields(p),
                "coverage_note": kaoyan.coverage_note(p["year"]),
                "sections": sections,
                "answer_check_counts": kaoyan.check_counts(statuses.get(p["id"], [])),
            }
        )
    meta = conn.execute("SELECT value FROM meta WHERE key='kaoyan_answer_checks'").fetchone()
    try:
        sources = json.loads(meta["value"]) if meta else None
    except ValueError:
        sources = None
    return {
        "summary": summary,
        "answer_checks": kaoyan.check_counts(s for values in statuses.values() for s in values),
        "answer_sources": sources,
        "papers": rows,
        "issues": [item for *_, item in sorted(issues, key=lambda entry: entry[:3])],
    }


@router.get("/api/report")
def import_report(exam: ExamType | None = None):
    data = {}
    if exam != "kaoyan":  # import-report.json is written by the CET importer and knows no kaoyan paper.
        report_path = get_project() / "data" / "import-report.json"
        if not report_path.exists():
            raise HTTPException(404, "尚未生成导入报告")
        data = json.loads(report_path.read_text(encoding="utf-8"))
    conn = db.connect()
    try:
        issues = [
            dict(r)
            for r in conn.execute(
                "SELECT paper_key, section, uid, level, message FROM import_issues "
                "ORDER BY paper_key, section"
            ).fetchall()
        ]
        stats = conn.execute(
            "SELECT COUNT(DISTINCT paper_key) papers, COUNT(*) questions, "
            "SUM(answer IS NOT NULL) answers FROM questions"
        ).fetchone()
        obj = conn.execute(
            "SELECT COUNT(*) n, SUM(answer IS NOT NULL) a FROM questions "
            "WHERE qtype IN ('mcq','blank','match')"
        ).fetchone()
        subj = conn.execute(
            "SELECT COUNT(*) n FROM questions WHERE qtype IN ('essay','translation')"
        ).fetchone()
        # Count papers, not material rows: a kaoyan paper has separate Part A / Part B essays.
        essays = conn.execute(
            "SELECT COUNT(DISTINCT paper_id) c FROM section_materials WHERE section='writing' "
            "AND content_json LIKE '%model_essay%'"
        ).fetchone()
        trans = conn.execute(
            "SELECT COUNT(DISTINCT paper_id) c FROM section_materials WHERE section='translation' "
            "AND content_json LIKE '%reference_translation%'"
        ).fetchone()
        if exam:
            keys = {r[0] for r in conn.execute("SELECT paper_key FROM papers WHERE exam_type=?", (exam,))}
            issues = [r for r in issues if r["paper_key"] in keys]
            data["papers"] = [r for r in data.get("papers", []) if r["paper_key"] in keys]
            stats = conn.execute(
                "SELECT COUNT(DISTINCT q.paper_key) papers, COUNT(*) questions, SUM(q.answer IS NOT NULL) answers "
                "FROM questions q JOIN papers p ON q.paper_id=p.id WHERE p.exam_type=?",
                (exam,),
            ).fetchone()
            obj = conn.execute(
                "SELECT COUNT(*) n, SUM(q.answer IS NOT NULL) a FROM questions q JOIN papers p ON q.paper_id=p.id "
                "WHERE p.exam_type=? AND q.qtype IN ('mcq','blank','match')",
                (exam,),
            ).fetchone()
            subj = conn.execute(
                "SELECT COUNT(*) n FROM questions q JOIN papers p ON q.paper_id=p.id "
                "WHERE p.exam_type=? AND q.qtype IN ('essay','translation')",
                (exam,),
            ).fetchone()
            essays = conn.execute(
                "SELECT COUNT(DISTINCT s.paper_id) c FROM section_materials s JOIN papers p ON s.paper_id=p.id "
                "WHERE p.exam_type=? AND s.section='writing' AND s.content_json LIKE '%model_essay%'",
                (exam,),
            ).fetchone()
            trans = conn.execute(
                "SELECT COUNT(DISTINCT s.paper_id) c FROM section_materials s JOIN papers p ON s.paper_id=p.id "
                "WHERE p.exam_type=? AND s.section='translation' AND s.content_json LIKE '%reference_translation%'",
                (exam,),
            ).fetchone()
        summary = {
            "papers": stats["papers"],
            "questions": stats["questions"],
            "objective": {"questions": obj["n"], "with_answers": obj["a"]},
            "subjective": subj["n"],
            "writing_with_model_essay": essays["c"],
            "translation_with_reference": trans["c"],
            "generated_at": data.get("generated_at"),
        }
        if exam == "kaoyan":
            return _kaoyan_report(conn, summary, issues)
        return {
            "summary": summary,
            "papers": data.get("papers", []),
            "issues": issues,
        }
    finally:
        conn.close()
