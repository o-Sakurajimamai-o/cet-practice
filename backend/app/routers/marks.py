"""文章划词标记 CRUD 路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import db
from ..common import (
    EXAM_FALLBACK_SQL,
    ExamType,
    TextMark,
    _section_cn,
    _validate_mark,
)

router = APIRouter()


@router.get("/api/marks")
def get_marks(paper_key: str, section: str):
    conn = db.connect()
    try:
        return {
            "marks": [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM text_marks WHERE paper_key=? AND section=? ORDER BY created_at",
                    (paper_key, section),
                )
            ]
        }
    finally:
        conn.close()


@router.get("/api/marks/all")
def all_marks(exam: ExamType | None = None):
    """复习空间：全部标记连同试卷信息，最新在前；试卷缺失的标记也保留。"""
    conn = db.connect()
    try:
        # Orphan marks have no paper row, so the exam falls back to the paper_key pattern.
        exam_sql = f"COALESCE(p.exam_type, {EXAM_FALLBACK_SQL.format(key='t.paper_key')})"
        sql = (
            f"SELECT t.*, {exam_sql} AS exam_type, p.year, p.month, p.set_no, p.id IS NULL AS paper_missing "
            "FROM text_marks t LEFT JOIN papers p ON p.paper_key=t.paper_key"
        )
        args: list[Any] = []
        if exam:
            sql += f" WHERE {exam_sql}=?"
            args.append(exam)
        rows = conn.execute(sql + " ORDER BY t.created_at DESC, t.rowid DESC", args).fetchall()
        return {
            "marks": [
                {
                    **dict(r),
                    "paper_missing": bool(r["paper_missing"]),
                    "section_cn": _section_cn(r["section"], r["exam_type"]),
                }
                for r in rows
            ]
        }
    finally:
        conn.close()


@router.post("/api/marks")
def add_mark(body: TextMark):
    conn = db.connect()
    try:
        row = _validate_mark(conn, body.model_dump())
        conn.execute(
            "INSERT INTO text_marks(id,paper_key,section,passage_index,start_offset,end_offset,text,created_at) "
            "VALUES(:id,:paper_key,:section,:passage_index,:start_offset,:end_offset,:text,:created_at)",
            row,
        )
        conn.commit()
        return row
    finally:
        conn.close()


@router.delete("/api/marks/{mark_id}")
def delete_mark(mark_id: str):
    conn = db.connect()
    try:
        conn.execute("DELETE FROM text_marks WHERE id=?", (mark_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
