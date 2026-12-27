"""做题会话与作答历史路由（含交卷后写作/翻译草稿保存接口）。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .. import db, ielts_grading, kaoyan
from ..common import (
    OBJECTIVE_SECTIONS,
    SECTION_CN,
    SECTION_ORDER,
    _audio_available,
    _ids,
    _kaoyan_context,
    _kaoyan_layouts,
    _kaoyan_paper,
    _normalize_answer,
    _paper_or_404,
    _question_public,
    _scope_uids,
    _section_cn_map,
    _session_or_404,
    get_audio_edition,
)

router = APIRouter()


class SaveState(BaseModel):
    answers: dict[str, str | None] | None = None
    current_uid: str | None = None
    elapsed_sec: int | None = Field(default=None, ge=0, le=2147483647)
    audio_pos: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    audio_paper_key: str | None = None
    client_id: str | None = Field(default=None, min_length=1, max_length=128)
    client_revision: int | None = Field(default=None, ge=0, le=9223372036854775806)
    base_revision: int | None = Field(default=None, ge=0, le=9223372036854775806)


class SaveDrafts(BaseModel):
    drafts: dict[str, str | None]
    client_id: str | None = Field(default=None, min_length=1, max_length=128)
    client_revision: int | None = Field(default=None, ge=0, le=9223372036854775806)


class RevealBody(BaseModel):
    uid: str


class RedoBody(BaseModel):
    uids: list[str] = Field(max_length=10000)
    mode: Literal["redo", "wrong_redo"] = "redo"


def _paper_brief(p) -> dict:
    brief = {
        "paper_key": p["paper_key"],
        "exam_type": p["exam_type"],
        "year": p["year"],
        "month": p["month"],
        "set_no": p["set_no"],
    }
    return {**brief, **kaoyan.paper_fields(p)} if p["exam_type"] == "kaoyan" else brief


def _kaoyan_pdfs(conn, papers) -> dict[str, list]:
    """Whole-paper PDFs registered as materials.section='full'; paths are relative to ROOT for /api/pdf."""
    keys = {p["id"]: p["paper_key"] for p in papers}
    out: dict[str, list] = {key: [] for key in keys.values()}
    ids, ph = _ids(keys)
    for r in conn.execute(
        f"SELECT paper_id, kind, file_path FROM materials WHERE section='full' AND kind IN ('question','analysis') "
        f"AND paper_id IN ({ph}) ORDER BY paper_id, kind DESC, file_path",
        ids,
    ):
        out[keys[r["paper_id"]]].append(
            {
                "label": kaoyan.PDF_LABEL[r["kind"]],
                "path": r["file_path"],
                "url": kaoyan.PDF_LINKS.get(keys[r["paper_id"]], {}).get(r["kind"]),
            }
        )
    return out


@router.post("/api/sessions")
def create_session(paper_key: str, mode: Literal["full", "redo", "wrong_redo"] = "full", restart: bool = False):
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        p = _paper_or_404(conn, paper_key)
        if mode == "full" and not restart:
            row = conn.execute(
                "SELECT id, submitted_at FROM sessions WHERE paper_id=? AND mode='full' "
                "ORDER BY id DESC LIMIT 1",
                (p["id"],),
            ).fetchone()
            if row:
                return {
                    "session_id": row["id"],
                    "resumed": not bool(row["submitted_at"]),
                    "reviewing": bool(row["submitted_at"]),
                }
        cur = conn.execute(
            "INSERT INTO sessions(paper_id, mode, session_key) VALUES(?,?,?)",
            (p["id"], mode, str(uuid.uuid4())),
        )
        conn.commit()
        return {"session_id": cur.lastrowid, "resumed": False}
    finally:
        conn.close()


@router.post("/api/sessions/redo")
def create_redo(body: RedoBody):
    """错题重做：跨试卷按 uid 建会话，不覆盖旧记录。"""
    if not body.uids:
        raise HTTPException(400, "uids 为空")
    conn = db.connect()
    try:
        uids = list(dict.fromkeys(body.uids))
        ph = ",".join("?" for _ in uids)
        rows = conn.execute(
            f"SELECT q.uid, q.paper_id, p.exam_type FROM questions q JOIN papers p ON p.id=q.paper_id WHERE q.uid IN ({ph})",
            uids,
        ).fetchall()
        if len(rows) != len(uids):
            raise HTTPException(404, "部分题目不存在，请刷新题目列表")
        # A session belongs to one exam: labels, ordering, grading notes and history all follow it.
        if len({row["exam_type"] for row in rows}) > 1:
            raise HTTPException(400, "不能把不同考试的题目放在同一次重做中，请分别重做")
        pid = next(row["paper_id"] for row in rows if row["uid"] == uids[0])
        cur = conn.execute(
            "INSERT INTO sessions(paper_id, mode, scope_json, session_key) VALUES(?,?,?,?)",
            (pid, body.mode, json.dumps(uids), str(uuid.uuid4())),
        )
        conn.commit()
        return {"session_id": cur.lastrowid}
    finally:
        conn.close()


@router.post("/api/sessions/{sid}/restart")
def restart_session(sid: int):
    """Open a blank attempt with the same scope; preserve all previous answers and results."""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        previous = _session_or_404(conn, sid)
        cur = conn.execute(
            "INSERT INTO sessions(paper_id, mode, scope_json, session_key) VALUES(?,?,?,?)",
            (previous["paper_id"], previous["mode"], previous["scope_json"] or "[]", str(uuid.uuid4())),
        )
        conn.commit()
        return {"session_id": cur.lastrowid, "resumed": False}
    finally:
        conn.close()


@router.get("/api/sessions/{sid}")
def get_session(sid: int):
    conn = db.connect()
    try:
        conn.execute("BEGIN")
        sess = _session_or_404(conn, sid)
        uids = _scope_uids(conn, sess)
        ph = ",".join("?" for _ in uids)
        submitted = bool(sess["submitted_at"])
        rows = conn.execute(f"SELECT * FROM questions WHERE uid IN ({ph})", uids).fetchall()
        p = conn.execute("SELECT * FROM papers WHERE id=?", (sess["paper_id"],)).fetchone()
        paper_keys = sorted({r["paper_key"] for r in rows} | {p["paper_key"]})
        paper_ph = ",".join("?" for _ in paper_keys)
        papers = {
            row["paper_key"]: row
            for row in conn.execute(
                f"SELECT * FROM papers WHERE paper_key IN ({paper_ph}) ORDER BY paper_key", paper_keys
            )
        }
        exam_of = {key: papers[key]["exam_type"] if key in papers else kaoyan.exam_of_key(key) for key in paper_keys}
        ky = _kaoyan_context(conn, [r for r in rows if exam_of[r["paper_key"]] == "kaoyan"], with_answer=submitted)
        qs = [_question_public(r, submitted, exam_of[r["paper_key"]], ky) for r in rows]
        if p["exam_type"] == "kaoyan":
            qs = kaoyan.kaoyan_order(qs, uids)
        else:
            order = {s: i for i, s in enumerate(SECTION_ORDER)}
            qs.sort(key=lambda q: (order.get(q["section"], 99), q["q_index"]))
        smats = conn.execute(
            f"SELECT sm.*, p.paper_key FROM section_materials sm JOIN papers p ON p.id=sm.paper_id WHERE p.paper_key IN ({paper_ph}) "
            "ORDER BY p.paper_key, sm.section, sm.group_key",
            paper_keys,
        ).fetchall()
        sections_by_paper = {}
        kaoyan_mats: dict[str, list] = {}
        for r in smats:
            sections = sections_by_paper.setdefault(r["paper_key"], {})
            if exam_of[r["paper_key"]] == "kaoyan":
                kaoyan_mats.setdefault(r["paper_key"], []).append(r)  # normalized below, one paper at a time
                continue
            sections.setdefault(r["section"], {})[r["group_key"] or "main"] = {
                "directions": r["directions"],
                "content": json.loads(r["content_json"] or "{}") if r["content_json"] else {},
                "translation": json.loads(r["translation_json"] or "{}") if r["translation_json"] else {},
                "analysis_text": r["analysis_text"],
                "status": r["status"],
            }
        if kaoyan_mats:
            ids = [papers[key]["id"] for key in kaoyan_mats]
            layouts = {**_kaoyan_layouts(conn, [pid for pid in ids if pid not in ky.layouts]), **ky.layouts}
            for key, mats in kaoyan_mats.items():
                # Reference translations, model essays and paragraph translations appear only after submission.
                sections_by_paper[key] = kaoyan.materials(mats, layouts.get(papers[key]["id"]), include_refs=submitted)
        result = {
            "session": {
                "id": sess["id"],
                "paper_id": sess["paper_id"],
                "mode": sess["mode"],
                "paper_key": p["paper_key"],
                "started_at": sess["started_at"],
                "submitted_at": sess["submitted_at"],
                "answers": json.loads(sess["answers_json"] or "{}"),
                "current_uid": sess["current_uid"],
                "elapsed_sec": sess["elapsed_sec"],
                "audio_pos": sess["audio_pos"],
                "audio_paper_key": sess["audio_paper_key"] or p["paper_key"],
                "state_revision": sess["state_revision"],
                "revealed": json.loads(sess["revealed_uids"] or "[]"),
                "scope": uids,
                "result": json.loads(sess["result_json"]) if sess["result_json"] else None,
            },
            "paper": _kaoyan_paper(p) if p["exam_type"] == "kaoyan" else dict(p),
            "questions": qs,
            "sections": sections_by_paper.get(p["paper_key"], {}),
            "sections_by_paper": sections_by_paper,
            "audio_by_paper": {
                row["paper_key"]: f"/api/audio/{row['paper_key']}" if _audio_available(row["audio_path"]) else None
                for row in conn.execute(
                    f"SELECT paper_key, audio_path FROM papers WHERE paper_key IN ({paper_ph})", paper_keys
                )
            },
            "audio_url": f"/api/audio/{p['paper_key']}" if _audio_available(p["audio_path"]) else None,
            "audio_edition": get_audio_edition(),
            "papers_by_key": {key: _paper_brief(row) for key, row in papers.items()},
        }
        kaoyan_papers = [row for row in papers.values() if row["exam_type"] == "kaoyan"]
        if kaoyan_papers:
            result["pdfs_by_paper"] = _kaoyan_pdfs(conn, kaoyan_papers)
        return result
    finally:
        conn.close()


@router.put("/api/sessions/{sid}")
@router.post("/api/sessions/{sid}")  # sendBeacon uses POST when a tab closes or reloads.
def save_state(sid: int, body: SaveState):
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        sess = _session_or_404(conn, sid)
        if sess["submitted_at"]:
            raise HTTPException(400, "已交卷，不能再修改作答")
        versioned = body.client_id is not None or body.client_revision is not None or body.base_revision is not None
        if versioned:
            if body.client_id is None or body.client_revision is None or body.base_revision is None:
                raise HTTPException(400, "保存版本字段不完整")
            if body.client_id == sess["state_client_id"]:
                if body.client_revision <= sess["state_client_revision"]:
                    return {"ok": True, "ignored": True, "state_revision": sess["state_revision"]}
            elif body.base_revision != sess["state_revision"]:
                raise HTTPException(409, "另一页面已修改此练习，请保留当前作答并刷新核对")
        scope = _scope_uids(conn, sess)
        ph = ",".join("?" for _ in scope)
        questions = {
            row["uid"]: row
            for row in conn.execute(f"SELECT * FROM questions WHERE uid IN ({ph})", scope)
        }
        answers = json.loads(sess["answers_json"] or "{}")
        if body.answers is not None:
            if any(uid not in questions for uid in body.answers):
                raise HTTPException(400, "作答包含本次练习范围以外的题目")
            for uid, value in body.answers.items():
                value = _normalize_answer(conn, questions[uid], value)
                if value is None or value == "":
                    answers.pop(uid, None)
                else:
                    answers[uid] = value
        cur = sess["current_uid"] if "current_uid" not in body.model_fields_set else body.current_uid
        if cur is not None and cur not in questions:
            raise HTTPException(400, "当前题目不在本次练习范围内")
        elapsed = sess["elapsed_sec"] if body.elapsed_sec is None else body.elapsed_sec
        audio = sess["audio_pos"] if body.audio_pos is None else body.audio_pos
        audio_key = body.audio_paper_key if body.audio_paper_key is not None else sess["audio_paper_key"]
        if audio_key is not None and audio_key not in {q["paper_key"] for q in questions.values()}:
            raise HTTPException(400, "音频所属试卷不在本次练习范围内")
        revision = sess["state_revision"] + 1
        conn.execute(
            "UPDATE sessions SET answers_json=?, current_uid=?, elapsed_sec=?, audio_pos=?, audio_paper_key=?, "
            "state_revision=?, state_client_id=?, state_client_revision=?, "
            "updated_at=datetime('now','localtime') WHERE id=?",
            (
                json.dumps(answers, ensure_ascii=False),
                cur,
                elapsed,
                audio,
                audio_key,
                revision,
                body.client_id,
                body.client_revision or 0,
                sid,
            ),
        )
        conn.commit()
        return {"ok": True, "saved": len(answers), "state_revision": revision}
    finally:
        conn.close()


@router.put("/api/sessions/{sid}/drafts")
@router.post("/api/sessions/{sid}/drafts")  # sendBeacon uses POST when a tab closes or reloads.
def save_drafts(sid: int, body: SaveDrafts):
    """交卷后仅允许补充或修订写作/翻译草稿，不改动客观题判分、错题本或交卷时间。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        sess = _session_or_404(conn, sid)
        if not sess["submitted_at"]:
            raise HTTPException(400, "尚未交卷，请使用常规保存接口")
        if (body.client_id is None) != (body.client_revision is None):
            raise HTTPException(400, "保存版本字段不完整")
        if (
            body.client_id is not None
            and body.client_id == sess["state_client_id"]
            and body.client_revision <= sess["state_client_revision"]
        ):
            return {"ok": True, "ignored": True, "state_revision": sess["state_revision"]}
        if not body.drafts:
            return {"ok": True, "saved": 0, "state_revision": sess["state_revision"]}
        scope = set(_scope_uids(conn, sess))
        if not set(body.drafts).issubset(scope):
            raise HTTPException(400, "作答包含本次练习范围以外的题目")
        draft_uids = list(body.drafts.keys())
        ph = ",".join("?" for _ in draft_uids)
        questions = {
            row["uid"]: row
            for row in conn.execute(
                f"SELECT uid, section, qtype FROM questions WHERE uid IN ({ph})",
                draft_uids,
            )
        }
        for uid in draft_uids:
            q = questions.get(uid)
            if q is None or q["section"] in OBJECTIVE_SECTIONS or q["qtype"] not in ("essay", "translation"):
                raise HTTPException(400, "已交卷后仅支持修改写作与翻译草稿")
        answers = json.loads(sess["answers_json"] or "{}")
        result = json.loads(sess["result_json"]) if sess["result_json"] else None
        detail = result.get("detail") if isinstance(result, dict) and isinstance(result.get("detail"), dict) else None
        for uid, value in body.drafts.items():
            if value is None or value == "":
                answers.pop(uid, None)
                text = ""
            else:
                answers[uid] = value
                text = value
            if detail is not None:
                entry = detail.get(uid)
                if isinstance(entry, dict) and entry.get("kind") == "subjective":
                    entry["text"] = text
        revision = sess["state_revision"] + 1
        client_id = body.client_id if body.client_id is not None else sess["state_client_id"]
        client_revision = body.client_revision if body.client_revision is not None else sess["state_client_revision"]
        conn.execute(
            "UPDATE sessions SET answers_json=?, result_json=?, state_revision=?, "
            "state_client_id=?, state_client_revision=?, "
            "updated_at=datetime('now','localtime') WHERE id=?",
            (
                json.dumps(answers, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False) if result is not None else sess["result_json"],
                revision,
                client_id,
                client_revision,
                sid,
            ),
        )
        conn.commit()
        return {"ok": True, "saved": len(body.drafts), "state_revision": revision}
    finally:
        conn.close()


@router.post("/api/sessions/{sid}/reveal")
def mark_revealed(sid: int, body: RevealBody):
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        sess = _session_or_404(conn, sid)
        if body.uid not in _scope_uids(conn, sess):
            raise HTTPException(400, "题目不在本次练习范围内")
        if sess["submitted_at"]:
            return {"ok": True}
        rev = set(json.loads(sess["revealed_uids"] or "[]"))
        rev.add(body.uid)
        conn.execute(
            "UPDATE sessions SET revealed_uids=? WHERE id=?",
            (json.dumps(sorted(rev)), sid),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.post("/api/sessions/{sid}/submit")
def submit_session(sid: int):
    """交卷：判客观题（缺标准答案的题不判分），作文/翻译不计入统计。"""
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        sess = _session_or_404(conn, sid)
        if sess["submitted_at"]:
            return {
                "ok": True,
                "already": True,
                "result": json.loads(sess["result_json"]) if sess["result_json"] else None,
            }
        uids = _scope_uids(conn, sess)
        ph = ",".join("?" for _ in uids)
        qrows = {
            r["uid"]: r
            for r in conn.execute(f"SELECT * FROM questions WHERE uid IN ({ph})", uids).fetchall()
        }
        paper = conn.execute("SELECT exam_type, year FROM papers WHERE id=?", (sess["paper_id"],)).fetchone()
        is_kaoyan = paper is not None and paper["exam_type"] == "kaoyan"
        if is_kaoyan:
            # Statistics follow the exam order, so per_section reads 完形 → 阅读 → 新题型.
            uids = [q["uid"] for q in kaoyan.kaoyan_order([qrows[uid] for uid in uids if uid in qrows], uids)]
        answers = json.loads(sess["answers_json"] or "{}")
        revealed = set(json.loads(sess["revealed_uids"] or "[]"))
        detail = {}
        per_section: dict[str, dict[str, int]] = {}
        for uid in uids:
            q = qrows.get(uid)
            if q is None:
                continue
            choice = answers.get(uid)
            obj = q["section"] in OBJECTIVE_SECTIONS
            if not obj:
                text = choice if isinstance(choice, str) else ""
                detail[uid] = {"kind": "subjective", "text": text}
                # Later edits are drafts. Only the immutable submission can receive a paper score.
                if paper and paper["exam_type"] in ("cet4", "cet6") and sess["mode"] == "full":
                    detail[uid]["submitted_text"] = text
                continue
            if not q["answer"]:
                detail[uid] = {
                    "kind": "objective",
                    "verdict": "no_key",
                    "choice": choice or None,
                    "revealed": uid in revealed,
                }
                st = per_section.setdefault(
                    q["section"],
                    {"correct": 0, "wrong": 0, "unanswered": 0, "no_key": 0, "revealed": 0},
                )
                st["no_key"] += 1
                st["revealed"] += int(uid in revealed)
                continue
            if not choice:
                verdict = "unanswered"
            elif q["qtype"] == "fill":
                verdict = "correct" if ielts_grading.grade_fill_answer(choice, q["answer"]) else "wrong"
            else:
                verdict = "correct" if str(choice).strip().upper() == str(q["answer"]).strip().upper() else "wrong"
            detail[uid] = {
                "kind": "objective",
                "verdict": verdict,
                "choice": choice or None,
                "answer": q["answer"],
                "revealed": uid in revealed,
            }
            st = per_section.setdefault(
                q["section"],
                {"correct": 0, "wrong": 0, "unanswered": 0, "no_key": 0, "revealed": 0},
            )
            st[verdict] += 1
            if uid in revealed:
                st["revealed"] += 1
        correct = sum(1 for d in detail.values() if d.get("kind") == "objective" and d["verdict"] == "correct")
        wrong = sum(1 for d in detail.values() if d.get("kind") == "objective" and d["verdict"] == "wrong")
        unanswered = sum(1 for d in detail.values() if d.get("kind") == "objective" and d["verdict"] == "unanswered")
        no_key = sum(1 for d in detail.values() if d.get("kind") == "objective" and d["verdict"] == "no_key")
        graded = correct + wrong
        exam_type = paper["exam_type"] if paper is not None else "cet6"
        labels = _section_cn_map(exam_type)
        if is_kaoyan:
            result_note = kaoyan.RESULT_NOTE
        elif exam_type == "ielts":
            result_note = "正确率为客观题（含填空容错、T/F/NG、Y/N/NG、地图匹配）正确数/已作答且有答案的题数，非官方 IELTS Band 分数。"
        elif exam_type == "toefl":
            result_note = "正确率为客观题正确数/已作答且有答案的题数，非官方 TOEFL iBT 分数。"
        else:
            result_note = "正确率为客观题正确数/已作答且有标准答案的题数，非四六级考试成绩。"
        result = {
            "submitted_at": datetime.now().isoformat(timespec="seconds"),
            "correct": correct,
            "wrong": wrong,
            "unanswered": unanswered,
            "no_key": no_key,
            "accuracy": round(correct / graded, 4) if graded else None,
            "per_section": {labels.get(k, k): v for k, v in per_section.items()},
            "detail": detail,
            "note": result_note,
        }
        if is_kaoyan and sess["mode"] == "full" and paper["year"] >= kaoyan.SCORE_FROM_YEAR:
            # Extra key: _backup_result ignores it, and backups carry result_json verbatim.
            result["score"] = kaoyan.score(
                (qrows[uid]["section"], d["verdict"])
                for uid, d in detail.items()
                if d.get("kind") == "objective"
            )
        conn.execute(
            "UPDATE sessions SET submitted_at=datetime('now','localtime'), result_json=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False), sid),
        )
        for uid, d in detail.items():
            if d.get("kind") == "objective" and d["verdict"] == "wrong":
                changed_at = datetime.now().isoformat(timespec="microseconds")
                conn.execute(
                    "INSERT INTO wrong_book(uid, session_id, wrong_count, last_wrong_at, updated_at) "
                    "VALUES(?,?,1,?,?) "
                    "ON CONFLICT(uid) DO UPDATE SET wrong_count=wrong_count+1, "
                    "resolved=0, session_id=excluded.session_id, "
                    "last_wrong_at=excluded.last_wrong_at, updated_at=excluded.updated_at",
                    (uid, sid, changed_at, changed_at),
                )
            elif d.get("kind") == "objective" and d["verdict"] == "correct" and not d["revealed"]:
                conn.execute(
                    "UPDATE wrong_book SET resolved=1, updated_at=? WHERE uid=?",
                    (datetime.now().isoformat(timespec="microseconds"), uid),
                )
        conn.commit()
        return {"ok": True, "result": result}
    finally:
        conn.close()


@router.get("/api/sessions/{sid}/result")
def get_result(sid: int):
    conn = db.connect()
    try:
        sess = _session_or_404(conn, sid)
        if not sess["result_json"]:
            raise HTTPException(400, "尚未交卷")
        return json.loads(sess["result_json"])
    finally:
        conn.close()


@router.get("/api/history")
def history(limit: int = Query(100, ge=1, le=1000)):
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT s.id, s.mode, s.started_at, s.submitted_at, s.result_json, "
            "p.paper_key, p.year, p.month, p.set_no, p.exam_type "
            "FROM sessions s JOIN papers p ON p.id=s.paper_id "
            "WHERE s.submitted_at IS NOT NULL ORDER BY s.submitted_at DESC, s.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            exam = d.pop("exam_type")
            res = json.loads(d.pop("result_json") or "{}")
            d["correct"] = res.get("correct")
            d["wrong"] = res.get("wrong")
            d["accuracy"] = res.get("accuracy")
            if exam in ("cet4", "cet6") and isinstance(res.get("cet_grade"), dict):
                d["practice_score"] = {k: res["cet_grade"].get(k) for k in ("earned", "covered")}
            if exam == "kaoyan":
                d.update(exam_type=exam, **kaoyan.paper_fields(r))
                if isinstance(res.get("score"), dict):
                    d["score"] = {"earned": res["score"].get("earned"), "total": res["score"].get("total")}
            out.append(d)
        return {"history": out}
    finally:
        conn.close()
