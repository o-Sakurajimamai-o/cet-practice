"""个人学习记录备份与原子恢复路由。"""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import db
from ..common import _normalize_answer, _normalize_fix, _scope_uids, _validate_mark

router = APIRouter()


class BackupImport(BaseModel):
    data: dict


def _backup_json(value, expected, label):
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"{label} 不是有效的 JSON，未修改任何数据") from exc
    if not isinstance(parsed, expected):
        raise HTTPException(400, f"{label} 类型不正确，未修改任何数据")
    return parsed


def _backup_int(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 9223372036854775806:
        raise HTTPException(400, f"{label} 必须是有效的整数，未修改任何数据")
    return value


def _backup_time(value, label):
    if value is None:
        return None
    try:
        if not isinstance(value, str):
            raise ValueError(label)
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(400, f"{label} 时间无效，未修改任何数据") from exc
    return value


def _time_number(value):
    if not value:
        return float("-inf")
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OSError, OverflowError):
        return float("-inf")


def _backup_result(value, scope):
    result = _backup_json(value, dict, "交卷结果")
    detail = result.get("detail")
    if not isinstance(detail, dict) or set(detail) != set(scope):
        raise HTTPException(400, "交卷结果的题目范围无效，未修改任何数据")
    counts = dict.fromkeys(("correct", "wrong", "unanswered", "no_key"), 0)
    for item in detail.values():
        if not isinstance(item, dict) or item.get("kind") not in ("objective", "subjective"):
            raise HTTPException(400, "交卷结果的题目判定无效，未修改任何数据")
        if item["kind"] == "objective":
            if item.get("verdict") not in counts:
                raise HTTPException(400, "交卷结果的题目判定无效，未修改任何数据")
            counts[item["verdict"]] += 1
    for key, count in counts.items():
        if _backup_int(result.get(key), f"交卷结果 {key}") != count:
            raise HTTPException(400, "交卷结果统计与明细不一致，未修改任何数据")
    accuracy = result.get("accuracy")
    graded = counts["correct"] + counts["wrong"]
    expected = round(counts["correct"] / graded, 4) if graded else None
    if accuracy != expected or isinstance(accuracy, bool):
        raise HTTPException(400, "交卷结果正确率无效，未修改任何数据")
    sections = result.get("per_section")
    if not isinstance(sections, dict):
        raise HTTPException(400, "交卷结果分题型统计无效，未修改任何数据")
    for section in sections.values():
        if not isinstance(section, dict):
            raise HTTPException(400, "交卷结果分题型统计无效，未修改任何数据")
        for key in (*counts, "revealed"):
            _backup_int(section.get(key, 0), f"分题型统计 {key}")
    return result


def _prepare_backup(conn, data):
    """Validate the entire payload before deleting or applying any record."""
    if data.get("format") != "cet6-backup" or type(data.get("version")) is not int or data["version"] != 1:
        raise HTTPException(400, "文件格式或备份版本不正确")
    required = {
        "sessions": ("id", "paper_id"),
        "wrong_book": ("uid",),
        "favorites": ("uid",),
        "notes": ("uid",),
        "manual_fixes": ("uid", "field"),
    }
    prepared = {}
    for table, fields in required.items():
        if not isinstance(data.get(table), list):
            raise HTTPException(400, f"文件缺少 {table} 列表，未修改任何数据")
        prepared[table] = []
        seen = set()
        for row in data[table]:
            if not isinstance(row, dict) or any(row.get(field) is None for field in fields):
                raise HTTPException(400, f"{table} 记录格式无效，未修改任何数据")
            key = (row.get("uid"), row.get("field")) if table == "manual_fixes" else row.get("id" if table == "sessions" else "uid")
            if isinstance(key, (list, dict)) or (isinstance(key, tuple) and any(not isinstance(v, str) for v in key)):
                raise HTTPException(400, f"{table} 记录标识无效，未修改任何数据")
            if key in seen:
                raise HTTPException(400, f"{table} 含重复记录，未修改任何数据")
            seen.add(key)
            prepared[table].append(dict(row))
    marks = data.get("text_marks", [])
    if not isinstance(marks, list):
        raise HTTPException(400, "标记列表无效，未修改任何数据")
    prepared["text_marks"] = []
    mark_ids = set()
    for row in marks:
        if not isinstance(row, dict):
            raise HTTPException(400, "标记记录无效，未修改任何数据")
        mark = _validate_mark(conn, row)
        if mark["id"] in mark_ids:
            raise HTTPException(400, "标记记录重复，未修改任何数据")
        mark_ids.add(mark["id"])
        prepared["text_marks"].append(mark)
    papers = {row["paper_key"]: row["id"] for row in conn.execute("SELECT id, paper_key FROM papers")}
    paper_ids = {pid: key for key, pid in papers.items()}
    questions = {
        row["uid"]: row
        for row in conn.execute("SELECT uid, paper_id, paper_key, section, qtype, options_json, group_key FROM questions")
    }

    def require_uids(uids, label):
        if any(not isinstance(uid, str) or uid not in questions for uid in uids):
            raise HTTPException(400, f"{label} 包含题库中不存在的题目，未修改任何数据")

    for session in prepared["sessions"]:
        _backup_int(session["id"], "会话编号", 1)
        _backup_int(session["paper_id"], "试卷编号", 1)
        session_key = session.get("session_key")
        if session_key is not None:
            try:
                if not isinstance(session_key, str):
                    raise ValueError("session_key")
                session["session_key"] = str(uuid.UUID(session_key))
            except (ValueError, AttributeError) as exc:
                raise HTTPException(400, "练习记录标识无效，未修改任何数据") from exc
        mode = session.get("mode", "full")
        if mode not in ("full", "redo", "wrong_redo"):
            raise HTTPException(400, "会话模式无效，未修改任何数据")
        session["mode"] = mode
        scope = _backup_json(session.get("scope_json", "[]"), list, "练习范围")
        answers = _backup_json(session.get("answers_json", "{}"), dict, "作答内容")
        revealed = _backup_json(session.get("revealed_uids", "[]"), list, "查看解析记录")
        require_uids(scope, "练习范围")
        require_uids(answers, "作答内容")
        require_uids(revealed, "查看解析记录")
        scope = list(dict.fromkeys(scope))
        # v1 backups from older builds can often recover their stable key from question UIDs.
        key = session.get("paper_key")
        if key is None:
            candidate_uids = scope or list(answers) or ([session["current_uid"]] if session.get("current_uid") else [])
            require_uids(candidate_uids, "当前题目")
            candidate_keys = {questions[uid]["paper_key"] for uid in candidate_uids}
            key = (
                (questions[scope[0]]["paper_key"] if scope else next(iter(candidate_keys)))
                if candidate_keys
                else paper_ids.get(session["paper_id"])
            )
            if not scope and len(candidate_keys) > 1:
                raise HTTPException(400, "旧备份无法确定试卷归属，未修改任何数据")
        if not isinstance(key, str) or key not in papers:
            raise HTTPException(400, "备份所需的试卷尚未导入，未修改任何数据")
        session["paper_id"] = papers[key]
        effective_scope = scope or [uid for uid, q in questions.items() if q["paper_key"] == key]
        allowed = set(effective_scope)
        if not set(answers).issubset(allowed) or not set(revealed).issubset(allowed):
            raise HTTPException(400, "作答或查看解析记录超出练习范围，未修改任何数据")
        current = session.get("current_uid")
        if current is not None and (not isinstance(current, str) or current not in allowed):
            raise HTTPException(400, "当前题目不在练习范围内，未修改任何数据")
        cleaned = {}
        for uid, answer in answers.items():
            normalized = _normalize_answer(conn, questions[uid], answer)
            if normalized is not None and normalized != "":
                cleaned[uid] = normalized
        session["answers_json"] = json.dumps(cleaned, ensure_ascii=False)
        session["scope_json"] = json.dumps(scope)
        session["revealed_uids"] = json.dumps(list(dict.fromkeys(revealed)))
        session["elapsed_sec"] = _backup_int(session.get("elapsed_sec", 0), "练习用时")
        audio = session.get("audio_pos", 0)
        if isinstance(audio, bool) or not isinstance(audio, (int, float)) or not math.isfinite(audio) or audio < 0:
            raise HTTPException(400, "音频播放位置无效，未修改任何数据")
        session["audio_pos"] = audio
        audio_key = session.get("audio_paper_key")
        if audio_key is not None and (
            not isinstance(audio_key, str) or audio_key not in {questions[uid]["paper_key"] for uid in allowed}
        ):
            raise HTTPException(400, "音频所属试卷不在练习范围内，未修改任何数据")
        for field in ("started_at", "updated_at", "submitted_at"):
            _backup_time(session.get(field), f"会话 {field}")
        session["state_revision"] = _backup_int(session.get("state_revision", 0), "保存版本")
        result = session.get("result_json")
        if bool(session.get("submitted_at")) != (result is not None):
            raise HTTPException(400, "交卷时间和结果不一致，未修改任何数据")
        if result is not None:
            _backup_result(result, effective_scope)
        session["_scope"] = allowed
    session_keys = [s["session_key"] for s in prepared["sessions"] if s.get("session_key")]
    if len(session_keys) != len(set(session_keys)):
        raise HTTPException(400, "备份含重复的练习记录标识，未修改任何数据")
    for table in ("wrong_book", "favorites", "notes", "manual_fixes"):
        for row in prepared[table]:
            require_uids([row["uid"]], table)
    for row in prepared["wrong_book"]:
        row["wrong_count"] = _backup_int(row.get("wrong_count", 1), "答错次数", 1)
        if type(row.get("resolved", 0)) not in (int, bool) or row.get("resolved", 0) not in (0, 1):
            raise HTTPException(400, "错题掌握状态无效，未修改任何数据")
        if row.get("session_id") is not None:
            _backup_int(row["session_id"], "错题会话编号", 1)
        for field in ("first_wrong_at", "last_wrong_at", "updated_at"):
            _backup_time(row.get(field), f"错题 {field}")
    for row in prepared["favorites"]:
        _backup_time(row.get("created_at"), "收藏创建时间")
    for row in prepared["notes"]:
        if not isinstance(row.get("text", ""), str) or len(row.get("text", "")) > 10000:
            raise HTTPException(400, "笔记文本无效或超过 10000 字符，未修改任何数据")
        _backup_time(row.get("updated_at"), "笔记更新时间")
    for row in prepared["manual_fixes"]:
        raw = row.get("value")
        value = raw
        if isinstance(raw, str):
            try:
                value = json.loads(raw)
            except ValueError:
                pass  # Also accept old hand-edited v1 files with an unquoted string.
        row["_value"] = _normalize_fix(conn, questions[row["uid"]], row["field"], value)
        row["value"] = json.dumps(row["_value"], ensure_ascii=False)
        _backup_time(row.get("created_at"), "人工校正更新时间")
    return prepared


def _session_backup_identity(session):
    """Content identity for v1 backups produced before stable session keys existed."""
    fields = (
        "paper_id", "mode", "started_at", "updated_at", "submitted_at", "current_uid",
        "elapsed_sec", "audio_pos", "audio_paper_key",
    )
    values = [session.get(field) for field in fields]
    for field, default in (
        ("answers_json", "{}"),
        ("scope_json", "[]"),
        ("revealed_uids", "[]"),
        ("result_json", "null"),
    ):
        values.append(json.loads(session.get(field) or default))
    return json.dumps(values, ensure_ascii=False, sort_keys=True, allow_nan=False)


@router.get("/api/backup/export")
def backup_export():
    """导出个人数据：作答会话、错题本、收藏、笔记、人工校正。不含题库本体。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN")
        data = {
            "format": "cet6-backup",
            "version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "sessions": [
                dict(r)
                for r in conn.execute(
                    "SELECT s.*, p.paper_key FROM sessions s JOIN papers p ON p.id=s.paper_id ORDER BY s.id"
                ).fetchall()
            ],
            "wrong_book": [dict(r) for r in conn.execute("SELECT * FROM wrong_book").fetchall()],
            "favorites": [dict(r) for r in conn.execute("SELECT * FROM favorites").fetchall()],
            "notes": [dict(r) for r in conn.execute("SELECT * FROM notes").fetchall()],
            "text_marks": [dict(r) for r in conn.execute("SELECT * FROM text_marks").fetchall()],
            "manual_fixes": [dict(r) for r in conn.execute("SELECT * FROM manual_fixes").fetchall()],
        }
        fname = f"cet6-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        return JSONResponse(
            content=data,
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    finally:
        conn.close()


@router.post("/api/backup/import")
def backup_import(body: BackupImport, merge: bool = Query(True)):
    """原子恢复学习记录；保留较新的题目校正，避免丢失无法还原的校正台账。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        d = _prepare_backup(conn, body.data)
        counts = dict.fromkeys(d, 0)
        existing = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM sessions")} if merge else {}
        by_key = {row["session_key"]: row["id"] for row in existing.values() if row["session_key"]}
        legacy_identities = {_session_backup_identity(row): row["id"] for row in existing.values()}
        used_ids = set(existing)
        next_id = max([*used_ids, *(s["id"] for s in d["sessions"]), 0]) + 1
        session_ids = {}
        imports = []
        for session in d["sessions"]:
            old_id = session["id"]
            session_key = session.get("session_key")
            duplicate = by_key.get(session_key) if session_key else legacy_identities.get(_session_backup_identity(session))
            if duplicate is not None:
                session_ids[old_id] = duplicate
                continue
            new_id = old_id
            if new_id in used_ids:
                new_id = next_id
                next_id += 1
            session_ids[old_id] = new_id
            session["id"] = new_id
            session["session_key"] = session_key or str(uuid.uuid4())
            used_ids.add(new_id)
            imports.append(session)
        # References follow the incoming record, even when its numeric ID collided.
        surviving_scopes = {sid: set(_scope_uids(conn, row)) for sid, row in existing.items()}
        surviving_scopes.update({s["id"]: s["_scope"] for s in imports})
        for row in d["wrong_book"]:
            sid = row.get("session_id")
            if sid is not None:
                sid = session_ids.get(sid, sid)
                row["session_id"] = sid
            if sid is not None and row["uid"] not in surviving_scopes.get(sid, set()):
                raise HTTPException(400, "错题的会话引用无效或与本地编号冲突，未修改任何数据")
        previous_revisions = {row["id"]: row["state_revision"] for row in conn.execute("SELECT id, state_revision FROM sessions")}
        if not merge:
            for session in d["sessions"]:
                if session["id"] in previous_revisions:
                    # A queued save from a page opened before replacement must conflict.
                    session["state_revision"] = _backup_int(
                        max(session["state_revision"], previous_revisions[session["id"]]) + 1,
                        "恢复后的保存版本",
                    )
        if not merge:
            conn.execute("DELETE FROM wrong_book")
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM favorites")
            conn.execute("DELETE FROM notes")
            conn.execute("DELETE FROM text_marks")
        for s in imports:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, submitted_at, "
                "answers_json, current_uid, elapsed_sec, audio_pos, revealed_uids, result_json, scope_json, "
                "audio_paper_key, state_revision, session_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    s["id"], s["paper_id"], s.get("mode", "full"),
                    s.get("started_at"), s.get("updated_at"), s.get("submitted_at"),
                    s["answers_json"], s.get("current_uid"), s["elapsed_sec"], s["audio_pos"],
                    s["revealed_uids"], s.get("result_json"), s["scope_json"],
                    s.get("audio_paper_key"), s["state_revision"], s["session_key"],
                ),
            )
            counts["sessions"] += 1
        for row in d["wrong_book"]:
            current = conn.execute("SELECT * FROM wrong_book WHERE uid=?", (row["uid"],)).fetchone()
            incoming_time = row.get("updated_at") or row.get("last_wrong_at")
            if current is None:
                conn.execute(
                    "INSERT INTO wrong_book(uid, session_id, wrong_count, first_wrong_at, last_wrong_at, resolved, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        row["uid"], row.get("session_id"), row["wrong_count"], row.get("first_wrong_at"),
                        row.get("last_wrong_at"), int(row.get("resolved", 0)), incoming_time,
                    ),
                )
                counts["wrong_book"] += 1
            else:
                values = dict(current)
                values["wrong_count"] = max(current["wrong_count"], row["wrong_count"])
                if _time_number(row.get("last_wrong_at")) > _time_number(current["last_wrong_at"]):
                    values.update(last_wrong_at=row.get("last_wrong_at"), session_id=row.get("session_id"))
                if row.get("first_wrong_at") and (
                    not current["first_wrong_at"]
                    or _time_number(row["first_wrong_at"]) < _time_number(current["first_wrong_at"])
                ):
                    values["first_wrong_at"] = row["first_wrong_at"]
                if _time_number(incoming_time) > _time_number(current["updated_at"] or current["last_wrong_at"]):
                    values.update(resolved=int(row.get("resolved", 0)), updated_at=incoming_time)
                if values != dict(current):
                    conn.execute(
                        "UPDATE wrong_book SET session_id=:session_id, wrong_count=:wrong_count, first_wrong_at=:first_wrong_at, "
                        "last_wrong_at=:last_wrong_at, resolved=:resolved, updated_at=:updated_at WHERE uid=:uid",
                        values,
                    )
                    counts["wrong_book"] += 1
        for row in d["favorites"]:
            counts["favorites"] += conn.execute(
                "INSERT OR IGNORE INTO favorites(uid, created_at) VALUES(?,?)",
                (row["uid"], row.get("created_at")),
            ).rowcount
        for row in d["notes"]:
            current = conn.execute("SELECT updated_at FROM notes WHERE uid=?", (row["uid"],)).fetchone()
            if current is not None and _time_number(row.get("updated_at")) <= _time_number(current["updated_at"]):
                continue
            conn.execute(
                "INSERT INTO notes(uid, text, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(uid) DO UPDATE SET text=excluded.text, updated_at=excluded.updated_at",
                (row["uid"], row.get("text", ""), row.get("updated_at")),
            )
            counts["notes"] += 1
        for mark in d["text_marks"]:
            counts["text_marks"] += conn.execute(
                "INSERT OR IGNORE INTO text_marks(id,paper_key,section,passage_index,start_offset,end_offset,text,created_at) "
                "VALUES(:id,:paper_key,:section,:passage_index,:start_offset,:end_offset,:text,:created_at)",
                mark,
            ).rowcount
        retained_fixes = {(row["uid"], row["field"]) for row in conn.execute("SELECT uid, field FROM manual_fixes")}
        for fx in d["manual_fixes"]:
            current = conn.execute(
                "SELECT created_at FROM manual_fixes WHERE uid=? AND field=?",
                (fx["uid"], fx["field"]),
            ).fetchone()
            if current is not None and _time_number(fx.get("created_at")) <= _time_number(current["created_at"]):
                continue
            conn.execute(
                "INSERT INTO manual_fixes(uid, field, value, created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(uid, field) DO UPDATE SET value=excluded.value, created_at=excluded.created_at",
                (fx["uid"], fx["field"], fx["value"], fx.get("created_at")),
            )
            conn.execute(f"UPDATE questions SET {fx['field']}=?, manual_locked=1 WHERE uid=?", (fx["_value"], fx["uid"]))
            retained_fixes.discard((fx["uid"], fx["field"]))
            counts["manual_fixes"] += 1
        conn.commit()
        return {"ok": True, "imported": counts, "retained_manual_fixes": len(retained_fixes)}
    except HTTPException:
        conn.rollback()
        raise
    except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError) as exc:
        conn.rollback()
        raise HTTPException(400, "备份记录无效，已回滚本次导入") from exc
    finally:
        conn.close()
