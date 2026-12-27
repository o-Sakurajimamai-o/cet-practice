"""Read only the submitted exercise the learner selected. Never accept client answer keys."""
from __future__ import annotations

import json
from collections import Counter
from contextlib import closing

from fastapi import HTTPException
from pydantic import Field

from . import db
from .common import _section_cn_map
from .study_cache import Turn, digest, forget
from .study_model import Strict, Text, ask
from .study_paper import material, submitted

BATCH = 4
SYSTEM = """操作 tutor。你是四六级错题辅导员。仔细阅读当前工具资料与本轮问题。沿用本对话的资料回答追问。
每个 case 的 ref 是局部编号，no 是题号，choice 是学生选项，answer 是交卷时的答案。以 verdict 为准。
current 模式只谈当前题。wrong 模式先解释本卷各类错题分布，再比较本组案例，找出可以验证的共性。
不得把未作答或无答案题说成做错，不猜测心理或概括长期能力。只讨论提供的题，不补写缺失材料。
先直接回答问题。逐题说明考点、材料如何支持答案、学生选项为什么有迷惑性及具体不符之处。
听力依据听力文本，匹配比较两段，选词检查词性和搭配。答案缺失或材料矛盾时明确不确定，禁止自定标准答案。
返回严格 JSON，items 按顺序覆盖本组每一个 ref 一次。quote 必须从该题 source、analysis 或 stem 逐字短摘连续片段，
不得改写或用省略号拼接，优先原文。材料不够则 quote 为空串，指出限制。不要输出任何链接或 Markdown。
{"answer":"直接回答，120字以内","items":[{"ref":1,"quote":"证据原句","why":"本题解析，150字内"}],"practice":"一个具体的自测动作"}"""


class Finding(Strict):
    ref: int = Field(ge=1, le=BATCH)
    quote: str = Field(max_length=480)
    why: Text


class Explanation(Strict):
    answer: Text
    items: list[Finding] = Field(min_length=1, max_length=BATCH)
    practice: Text


def source(q, entry, mat):
    if q["section"] == "listening":
        for group in mat.get("groups") or []:
            if (group.get("key") and group["key"] == q["group_key"]) or (
                    group.get("from", 100) <= q["q_no"] <= group.get("to", 0)):
                return "\n".join(line.get("en") or "" for line in group.get("lines", []))
        return ""
    if q["section"] == "matching":
        labels = {entry.get("choice"), entry.get("answer")}
        return "\n".join(f'{x["label"]}. {x.get("text", "")}' for x in mat.get("paragraphs", [])
                          if x.get("label") in labels)
    return mat.get("passage") or ""


def _case(conn, q, entry, ref, batch):
    mat = material(conn, q)
    excerpt = source(q, entry, mat)
    return dict(ref=ref, no=q["q_no"], section=q["section"], stem=(q["stem"] or "")[:1000],
                options=json.loads(q["options_json"] or "[]"), choice=entry.get("choice"),
                answer=entry.get("answer"), verdict=entry["verdict"],
                analysis=(q["analysis_text"] or "")[:650 if batch else 1600],
                source=excerpt[:2200 if batch else 6500], truncated=len(excerpt) > (2200 if batch else 6500))


def explain(p, key):
    batch = p.scope == "wrong"
    labels = _section_cn_map(p.exam)
    with closing(db.connect()) as conn:
        session, result, questions = submitted(conn, p.sid, p.exam)
        entries = result["detail"]
        objective = {u: q for u, q in questions.items() if entries[u].get("kind") == "objective"}
        wrong = [u for u in objective if entries[u].get("verdict") == "wrong"]
        section_counts = Counter(labels.get(objective[u]["section"], objective[u]["section"]) for u in wrong)
        if batch:
            uids = wrong[p.offset:p.offset + BATCH]
            if not uids:
                raise HTTPException(400, "这组没有已判错的客观题。")
        elif p.uid not in objective:
            raise HTTPException(400, "请选择本次练习的客观题。")
        else:
            uids = [p.uid]
        scope = "tutor:" + digest([p.sid, session["session_key"], p.scope, uids]).hex()
        if p.clear:
            if p.provider:
                forget(p.thread, p.provider, key, p.exam, scope)
            return {"ok": True}
        cases = [_case(conn, objective[u], entries[u], i, batch) for i, u in enumerate(uids, 1)]
    items = [dict(uid=u, quote="", why=case["analysis"] or "暂无题库解析，请对照原材料核实。",
                  origin="题库解析") for u, case in zip(uids, cases)]
    next_offset = p.offset + BATCH if batch and p.offset + BATCH < len(wrong) else None
    counts = "、".join(f"{s} {n} 题" for s, n in section_counts.items())
    answer = f"本次共错 {len(wrong)} 题，{counts}。" if batch else "已调出本题交卷记录和题库解析。"
    response = dict(items=items, next_offset=next_offset, answer=answer, practice="合上解析，找一句能排除干扰项的原文。")
    if not p.provider:
        return response
    context = dict(scope=p.scope, cases=cases, exam=p.exam)
    if batch:
        context.update(wrong_by_section=dict(section_counts), total_wrong=len(wrong))
    fingerprint = digest(context).hex()
    with Turn(p, key, scope) as turn:
        data = dict(op="tutor", question=p.goal)
        # After history trimming the first material may be gone. Re-send only when needed.
        if fingerprint not in turn.seen():
            data.update(context)
            turn.ids.add(fingerprint)
        reply = ask(p.provider, key, SYSTEM, data, Explanation, turn)
        if [x.ref for x in reply.items] != list(range(1, len(cases) + 1)):
            raise HTTPException(502, "解析没有逐题对应，已拦截。请重试或查看题库解析。")
        for item, case, note in zip(items, cases, reply.items):
            quote = note.quote.strip()
            origin = next((label for k, label in (("source", "材料"), ("analysis", "题库解析"), ("stem", "题干"))
                           if quote and quote in case[k]), None)
            if quote and not origin:
                raise HTTPException(502, "引文无法在对应题目中定位，已拦截。请重试或查看题库解析。")
            item.update(why=note.why, quote=quote, origin=origin or "未提供可核验引文")
        response.update(answer=(answer if batch else "") + reply.answer, practice=reply.practice, usage=turn.metrics)
    return response
