"""CET practice scoring. Subjective grades are tied to the first submitted version."""
from __future__ import annotations

import json
import threading
from contextlib import closing

from fastapi import HTTPException

from . import db
from .common import _scope_uids, _session_or_404
from .study_cache import Turn
from .study_model import grade, second_reading

_lock = threading.Lock()
_pending = set()
WEIGHTS = {"cloze": .5, "matching": 1, "reading1": 2, "reading2": 2}


def submitted(conn, sid, exam):
    session = _session_or_404(conn, sid)
    if not session["submitted_at"] or not session["result_json"]:
        raise HTTPException(409, "交卷后才可查看解析或批改交卷稿。")
    paper = conn.execute("SELECT exam_type FROM papers WHERE id=?", (session["paper_id"],)).fetchone()
    if exam not in ("cet4", "cet6") or not paper or paper[0] != exam:
        raise HTTPException(400, "仅支持当前四、六级练习。")
    result = json.loads(session["result_json"])
    scope = _scope_uids(conn, session)
    if not scope:
        raise HTTPException(409, "练习范围已失效。")
    ph = ",".join("?" for _ in scope)
    rows = conn.execute(f"""SELECT q.* FROM questions q JOIN papers p ON p.id=q.paper_id
                             WHERE q.uid IN ({ph}) AND p.exam_type=?""", [*scope, exam])
    questions = {r["uid"]: r for r in rows if r["uid"] in result["detail"]}
    return session, result, {uid: questions[uid] for uid in scope if uid in questions}


def material(conn, q):
    row = conn.execute("""SELECT content_json FROM section_materials WHERE paper_id=? AND section=?
                          ORDER BY group_key='main' DESC, id LIMIT 1""", (q["paper_id"], q["section"])).fetchone()
    return json.loads(row[0] or "{}") if row else {}


def summary(questions, result, grades):
    """Each missing or unkeyed item reduces coverage. Unanswered keyed items earn zero."""
    parts = {"listening": [0, 0], "reading": [0, 0]}
    for uid, q in questions.items():
        entry = result["detail"][uid]
        if entry.get("kind") != "objective" or entry.get("verdict") not in ("correct", "wrong", "unanswered"):
            continue
        if q["section"] == "listening":
            name, points = "listening", 1 if q["q_no"] <= 15 else 2
        else:
            name, points = "reading", WEIGHTS.get(q["section"], 0)
        parts[name][1] += points
        if entry["verdict"] == "correct":
            parts[name][0] += points
    earned = sum(x[0] for x in parts.values()) + sum(x["score"] for x in grades.values())
    covered = sum(x[1] for x in parts.values()) + len(grades) * 15
    return dict(parts=parts, earned=earned, covered=covered, grades=grades)


def _paper(conn, p):
    session, result, questions = submitted(conn, p.sid, p.exam)
    if session["mode"] != "full":
        raise HTTPException(400, "错题重做不计整卷分。")
    tasks = {}
    for uid, q in questions.items():
        if q["qtype"] not in ("essay", "translation"):
            continue
        draft = result["detail"][uid].get("submitted_text")
        if not isinstance(draft, str):
            raise HTTPException(409, "旧练习没有交卷原稿，请使用草稿批改。")
        task = material(conn, q).get("prompt") or q["stem"] or ""
        tasks[uid] = (q["qtype"], task, draft)
    if not tasks or len(tasks) > 2:
        raise HTTPException(409, "本卷缺少可识别的主观题。")
    return (session["session_key"], session["submitted_at"], tasks), result, questions


def grade_paper(p, key):
    with _lock:
        if p.sid in _pending:
            raise HTTPException(409, "本卷正在批改，请稍后重新打开。")
        _pending.add(p.sid)
    try:
        return _grade_paper(p, key)
    finally:
        with _lock:
            _pending.discard(p.sid)


def _grade_paper(p, key):
    with closing(db.connect()) as conn:
        identity, result, questions = _paper(conn, p)
    grades = result.get("cet_grade", {}).get("grades", {})
    errors = []
    usage = []
    if p.review_uid:
        record = grades.get(p.review_uid)
        if not record or record.get("blank") or p.review_uid not in identity[2]:
            raise HTTPException(400, "请先完成这份原稿的初评。")
        if not record.get("review"):
            kind, task, draft = identity[2][p.review_uid]
            with Turn(p, key, "second-" + kind, remember=False) as turn:
                review = second_reading(p.provider, key, kind, p.exam, task, draft, turn)
                record["review"] = dict(review, model=p.provider.model)
                usage.append(turn.metrics)
    for uid, (kind, task, draft) in identity[2].items():
        if p.review_uid or uid in grades:
            continue
        if not draft.strip():
            grades[uid] = {"score": 0, "blank": True}
            continue
        label = "作文" if kind == "essay" else "翻译"
        if not task.strip() or len(task) > 6000 or len(draft) > 8000:
            errors.append(label + "题目缺失或文本过长，请使用草稿批改。")
            continue
        try:
            with Turn(p, key, kind, remember=False) as turn:
                feedback = grade(p.provider, key, kind, p.exam, task, draft, turn)
                grades[uid] = dict(feedback, model=p.provider.model, rubric="CET-2016-v1")
                usage.append(turn.metrics)
        except HTTPException as exc:
            errors.append(f"{label}未计分。{exc.detail}")
    # Do not hold a SQLite transaction over inference. Preserve concurrent draft saves.
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        current, result, questions = _paper(conn, p)
        if current != identity:
            raise HTTPException(409, "练习或试题已变动，已放弃写入。")
        report = summary(questions, result, grades)
        result["cet_grade"] = report
        conn.execute("""UPDATE sessions SET result_json=?,updated_at=datetime('now','localtime')
                        WHERE id=?""", (json.dumps(result, ensure_ascii=False), p.sid))
    return dict(report=report, errors=errors, usage=usage)
