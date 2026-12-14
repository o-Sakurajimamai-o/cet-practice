"""试卷库路由：列表（批量查询，避免 N+1）与单套详情。"""
from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter

from .. import db, kaoyan
from ..common import (
    ExamType,
    OBJECTIVE_QTYPES,
    OBJECTIVE_SECTIONS,
    SECTION_CN,
    SECTION_ORDER_SQL,
    _audio_available,
    _has_table,
    _ids,
    _kaoyan_context,
    _kaoyan_paper,
    _kaoyan_sections,
    _paper_or_404,
    _question_public,
    _section_cn_map,
    get_audio_edition,
)

router = APIRouter()


def _answer_check_counts(conn, paper_ids) -> dict[int, dict]:
    """Objective questions per answer-check status; no row counts as source_only, a manual fix as manual."""
    ids, ph = _ids(paper_ids)
    if not ids:
        return {}
    joined = _has_table(conn, "answer_checks")
    rows = conn.execute(
        f"SELECT q.paper_id, q.manual_locked, {'a.status' if joined else 'NULL'} AS status FROM questions q "
        f"{'LEFT JOIN answer_checks a ON a.uid=q.uid ' if joined else ''}"
        f"WHERE q.paper_id IN ({ph}) AND q.section IN ('cloze','reading1','matching')",
        ids,
    ).fetchall()
    statuses: dict[int, list] = {pid: [] for pid in ids}
    for r in rows:
        statuses[r["paper_id"]].append("manual" if r["manual_locked"] else r["status"] or "source_only")
    return {pid: kaoyan.check_counts(values) for pid, values in statuses.items()}


@router.get("/api/papers")
def list_papers(
    year: int | None = None,
    month: int | None = None,
    section: str | None = None,
    exam: ExamType | None = None,
):
    conn = db.connect()
    try:
        sql = "SELECT * FROM papers"
        cond, args = [], []
        if exam:
            cond.append("exam_type=?")
            args.append(exam)
        if year:
            cond.append("year=?")
            args.append(year)
        if month:
            cond.append("month=?")
            args.append(month)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY year DESC, month DESC, set_no"
        papers = [dict(r) for r in conn.execute(sql, args).fetchall()]
        section_cn = _section_cn_map(exam)
        if not papers:
            return {"papers": [], "section_cn": section_cn}

        paper_ids = [p["id"] for p in papers]
        ph = ",".join("?" for _ in paper_ids)

        # Query 2: bulk question counts grouped by paper_id, section, qtype.
        q_rows_by_paper: dict[int, list[sqlite3.Row]] = {}
        for r in conn.execute(
            f"SELECT paper_id, section, qtype, COUNT(*) AS n, SUM(answer IS NOT NULL) AS na "
            f"FROM questions WHERE paper_id IN ({ph}) GROUP BY paper_id, section, qtype",
            paper_ids,
        ).fetchall():
            q_rows_by_paper.setdefault(r["paper_id"], []).append(r)

        # Query 3: bulk latest & last_submitted mode='full' sessions via window functions.
        latest_by_paper: dict[int, sqlite3.Row] = {}
        last_sub_by_paper: dict[int, sqlite3.Row] = {}
        for r in conn.execute(
            f"SELECT id, paper_id, started_at, updated_at, submitted_at, answers_json, rn_all, rn_sub "
            f"FROM ("
            f"  SELECT id, paper_id, started_at, updated_at, submitted_at, answers_json, "
            f"         ROW_NUMBER() OVER (PARTITION BY paper_id ORDER BY id DESC) AS rn_all, "
            f"         CASE WHEN submitted_at IS NOT NULL AND submitted_at != '' "
            f"              THEN ROW_NUMBER() OVER ("
            f"                  PARTITION BY paper_id, CASE WHEN submitted_at IS NOT NULL AND submitted_at != '' THEN 1 ELSE 0 END "
            f"                  ORDER BY id DESC) "
            f"         END AS rn_sub "
            f"  FROM sessions WHERE paper_id IN ({ph}) AND mode='full'"
            f") WHERE rn_all = 1 OR rn_sub = 1",
            paper_ids,
        ).fetchall():
            if r["rn_all"] == 1:
                latest_by_paper[r["paper_id"]] = r
            if r["rn_sub"] == 1:
                last_sub_by_paper[r["paper_id"]] = r

        # Query 4 (conditional): bulk question scopes only for papers with an active (unsubmitted) latest session.
        active_paper_ids = [pid for pid, row in latest_by_paper.items() if row["submitted_at"] is None]
        scopes_by_paper: dict[int, dict[str, str]] = {}
        if active_paper_ids:
            aph = ",".join("?" for _ in active_paper_ids)
            for r in conn.execute(
                f"SELECT paper_id, uid, qtype FROM questions WHERE paper_id IN ({aph})",
                active_paper_ids,
            ).fetchall():
                scopes_by_paper.setdefault(r["paper_id"], {})[r["uid"]] = r["qtype"]

        # Query 5 (conditional): kaoyan answer-check counts only when kaoyan papers are present.
        # Never touches kaoyan_canonical.document_json (≈72 MB); the counts come from answer_checks.
        check_counts = _answer_check_counts(conn, [p["id"] for p in papers if p["exam_type"] == "kaoyan"])

        audio_edition = get_audio_edition()
        audio_cache: dict[str | None, bool] = {}

        def audio_ok(path: str | None) -> bool:
            if path not in audio_cache:
                audio_cache[path] = _audio_available(path)
            return audio_cache[path]

        for p in papers:
            obj_n = obj_key = 0
            sections = {}
            for r in q_rows_by_paper.get(p["id"], ()):
                sections[r["section"]] = {"n": r["n"], "answers": r["na"] or 0}
                if r["section"] in OBJECTIVE_SECTIONS:
                    obj_n += r["n"]
                    obj_key += r["na"] or 0
            p["question_counts"] = sections
            p["objective_total"] = obj_n
            p["objective_keyed"] = obj_key
            p["has_audio"] = audio_ok(p["audio_path"])
            p["audio_edition"] = audio_edition
            p["shared_sources"] = json.loads(p.get("shared_sources_json") or "{}")

            latest = latest_by_paper.get(p["id"])
            last_submitted_row = last_sub_by_paper.get(p["id"])
            last_submitted = last_submitted_row["submitted_at"] if last_submitted_row else None
            answered = 0
            active = None
            has_work = False
            # The newest attempt owns the current status. Older attempts remain available.
            if latest and latest["submitted_at"] is None:
                active = latest["id"]
                try:
                    answers = json.loads(latest["answers_json"] or "{}")
                    scope = scopes_by_paper.get(p["id"], {})
                    filled = {
                        uid: value
                        for uid, value in answers.items()
                        if uid in scope and isinstance(value, str) and value.strip()
                    }
                    has_work = bool(filled)
                    answered = sum(scope[uid] in OBJECTIVE_QTYPES for uid in filled)
                except (ValueError, TypeError, AttributeError):
                    pass
            p["active_session_id"] = active
            p["active_updated_at"] = (latest["updated_at"] or latest["started_at"]) if active else None
            p["active_answered"] = answered
            p["last_submitted_at"] = last_submitted
            p["last_submitted_session_id"] = last_submitted_row["id"] if last_submitted_row else None
            p["status"] = (
                ("in_progress" if has_work else "not_started")
                if active
                else ("done" if last_submitted else "not_started")
            )
            p["_filtered_out"] = bool(section and section not in sections)
            if p["exam_type"] == "kaoyan":
                p.update(
                    kaoyan.paper_fields(p),
                    coverage_note=kaoyan.coverage_note(p["year"]),
                    answer_check_counts=check_counts.get(p["id"], {}),
                )
        if section:
            papers = [p for p in papers if not p["_filtered_out"]]
        return {"papers": papers, "section_cn": section_cn}
    finally:
        conn.close()


@router.get("/api/papers/{paper_key}")
def paper_detail(paper_key: str):
    conn = db.connect()
    try:
        p = _paper_or_404(conn, paper_key)
        materials = [
            dict(r)
            for r in conn.execute(
                "SELECT section, kind, file_path, pages FROM materials WHERE paper_id=?",
                (p["id"],),
            ).fetchall()
        ]
        raw_pdfs = [m["file_path"] for m in materials if m["kind"] in ("question", "analysis")]
        if p["exam_type"] == "kaoyan":
            rows = conn.execute("SELECT * FROM questions WHERE paper_id=? ORDER BY q_no", (p["id"],)).fetchall()
            ky = _kaoyan_context(conn, rows, with_answer=False)
            return {
                "paper": _kaoyan_paper(p),
                "sections": _kaoyan_sections(conn, p["id"], False, ky.layouts.get(p["id"])),
                "questions": [_question_public(r, False, "kaoyan", ky) for r in rows],
                "raw_pdfs": raw_pdfs,
                "audio_url": None,
            }
        smats = conn.execute(
            "SELECT * FROM section_materials WHERE paper_id=? ORDER BY section, group_key",
            (p["id"],),
        ).fetchall()
        sections = {}
        for r in smats:
            sections.setdefault(r["section"], {})[r["group_key"] or "main"] = {
                "directions": r["directions"],
                "content": json.loads(r["content_json"] or "{}") if r["content_json"] else {},
                "translation": json.loads(r["translation_json"] or "{}") if r["translation_json"] else {},
                "analysis_text": r["analysis_text"],
                "status": r["status"],
                "source_file": r["source_file"],
            }
        questions = [
            _question_public(r, exam=p["exam_type"])
            for r in conn.execute(
                f"SELECT * FROM questions WHERE paper_id=? ORDER BY {SECTION_ORDER_SQL}, q_index",
                (p["id"],),
            ).fetchall()
        ]
        return {
            "paper": dict(p),
            "sections": sections,
            "questions": questions,
            "raw_pdfs": raw_pdfs,
            "audio_url": f"/api/audio/{paper_key}" if _audio_available(p["audio_path"]) else None,
        }
    finally:
        conn.close()
