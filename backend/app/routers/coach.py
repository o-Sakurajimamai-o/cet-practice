"""A bounded study agent. Each endpoint grants only the tools its button names."""
from __future__ import annotations

import re
import time
from collections import Counter
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from .. import db
from ..study_paper import grade_paper
from ..study_tutor import explain
from ..study_cache import Turn, forget
from ..common import ExamType, _section_cn_map
from ..study_model import Provider, Strict, Text, ask, grade
from .backup import _guard_local
from .dictionary import batch_lookup, BatchLookupRequest


def local(request: Request):
    _guard_local(request, require_custom_header=True)


router = APIRouter(prefix="/api/coach", dependencies=[Depends(local)])


class Task(Strict):
    exam: ExamType
    provider: Provider | None = None
    thread: str | None = Field(default=None, pattern="^[a-zA-Z0-9-]{20,64}$")


class Study(Task):
    minutes: int = Field(ge=5, le=120)
    goal: str = Field(default="", max_length=280)


Focus = Literal["all", "reading", "listening", "cloze", "matching"]


class Practice(Study):
    focus: Focus = "all"
    count: int = Field(ge=1, le=20)
    source: Literal["wrong", "bank"] = "wrong"


class Select(Strict):
    focus: Focus
    order: Literal["repeat", "marked", "recent"]
    count: int = Field(ge=1, le=20)


class Advice(Strict):
    tip: Text


class Block(Strict):
    minutes: int = Field(ge=1, le=120)
    action: Text


class Plan(Strict):
    blocks: list[Block] = Field(min_length=1, max_length=6)


class Draft(Task):
    kind: Literal["essay", "translation"]
    task: str = Field(min_length=1, max_length=6000)
    draft: str = Field(min_length=1, max_length=8000)


class Deck(Strict):
    exam: ExamType
    words: str = Field(default="", max_length=500)


class Rating(Strict):
    exam: ExamType
    word: str = Field(pattern="^[a-z][a-z'-]{0,59}$")
    known: bool


def key(request: Request):
    return request.headers.get("x-study-key", "")


# Reuse the same system prompt across planning, observation and questions.
# Fixed examples and contracts stay at the front. Changing state is appended only.
ADVICE = """操作 explain：只依据本会话可见内容回答追问，不推荐新题、不编造记录。没有信息则直接说明。
只输出 {"tip":"不超过250字"}。"""

REVIEW = """操作 select：根据目标和之前的讨论，返回选题参数。
只输出 {"focus":"all|reading|listening|cloze|matching","order":"repeat|marked|recent","count":整数}。
每项只能取一个值。reading 是仔细阅读，matching 是长篇匹配，cloze 是选词或完形。
重复出错优先用 repeat，最近优先用 recent，重视标记用 marked。
“再来”“换一组”等追问承接之前题型，明确新要求优先。数量不超过 limit，不能改变考试、来源或执行 SQL。
操作 observe：只根据当前工具汇总给出具体复习建议。不推断具体错因、题意或能力，不编造题号。
只输出 {"tip":"不超过100字"}。
""" + ADVICE

SCHEDULE = """操作 plan：根据目标、考试、分钟数和上轮安排规划一次学习。若要求调整，保留未改变的偏好。
分成1至6个步骤，每步写清能验收的动作，用正整数分钟，总和必须等于请求分钟数。不要虚构历史。
只输出 {"blocks":[{"minutes":整数,"action":"具体做法"}]}。
""" + ADVICE


def choose(p: Practice, secret: str, turn):
    if p.provider:
        chosen = ask(p.provider, secret, REVIEW, dict(op="select", goal=p.goal, exam=p.exam,
                     source=p.source, filter=p.focus, limit=p.count, minutes=p.minutes), Select, turn)
    else:
        focus = next((f for pattern, f in [(r"长篇|匹配", "matching"), (r"阅读", "reading"),
                      (r"听力|精听", "listening"), (r"选词|完形", "cloze")] if re.search(pattern, p.goal)), "all")
        count = re.search(r"(\d{1,2})\s*[道题]", p.goal)
        chosen = Select(focus=focus, count=max(1, int(count[1])) if count and int(count[1]) <= 20 else p.count,
                        order="marked" if re.search("划|标记", p.goal) else "recent" if "最近" in p.goal else "repeat")
    if p.focus != "all":
        chosen.focus = p.focus
    chosen.count = min(p.count, chosen.count)
    return chosen


def candidates(p: Practice, selection: Select):
    # A mark belongs to a passage or section, not necessarily to an individual question.
    wrong = p.source == "wrong"
    join = "JOIN wrong_book w ON w.uid=q.uid AND w.resolved=0" if wrong else ""
    history = "w.wrong_count AS errors, w.last_wrong_at AS last_error" if wrong else "0 AS errors, NULL AS last_error"
    order = {"marked": "marks DESC, errors DESC, last_error DESC",
             "recent": "last_error DESC, errors DESC, marks DESC",
             "repeat": "errors DESC, marks DESC, last_error DESC"}[selection.order]
    if not wrong:
        order = "random()"
    params = [p.exam]
    section = ""
    if selection.focus == "reading":
        section = " AND q.section IN ('reading1','reading2','reading3')"
    elif selection.focus != "all":
        section = " AND q.section=?"
        params.append(selection.focus)
    marks = """(SELECT COUNT(*) FROM text_marks t WHERE t.paper_key=q.paper_key
                AND t.section=q.section)""" if wrong else "0"
    with closing(db.connect()) as conn:
        rows = conn.execute(f"""SELECT q.uid,q.paper_key,q.q_no,q.section,p.title,
            {history}, {marks} AS marks FROM questions q JOIN papers p ON p.id=q.paper_id {join}
            WHERE p.exam_type=? AND q.status='ok' AND q.answer IS NOT NULL AND trim(q.answer)!=''
              AND q.section IN ('reading1','reading2','reading3','listening','matching','cloze')
              {section} ORDER BY {order},q.uid LIMIT 1000""", params).fetchall()
    return [dict(row) for row in rows]


@router.post("/recommend")
def recommend(p: Practice, request: Request):
    if not p.provider:
        return _recommend(p, request, None)
    with Turn(p, key(request), "recommend") as turn:
        result = _recommend(p, request, turn)
        return dict(result, usage=turn.metrics)


def _recommend(p, request, turn):
    sel = choose(p, key(request), turn)
    rows = candidates(p, sel)
    if turn and re.search("换一|再来|不要重复|不重复|另一组|没练过", p.goal):
        seen = turn.seen()
        rows = [r for r in rows if r["uid"] not in seen]
    labels = _section_cn_map(p.exam)
    selected = []
    remaining = p.minutes
    for row in rows:
        cost = 3 if row["section"].startswith("reading") else 2
        if remaining < cost:
            continue
        selected.append(dict(**row, label=labels.get(row["section"], row["section"]), minutes=cost))
        remaining -= cost
        if len(selected) == sel.count:
            break
    trace = ["解析本次目标", "查询未掌握错题和同卷同题型标记" if p.source == "wrong" else "从题库抽样",
             "校验考试、题型与时间"]
    tip = ""
    if selected:
        counts = Counter(row["label"] for row in selected)
        repeated = sum(row["errors"] >= 2 for row in selected)
        tip = "、".join(f"{k} {v} 道" for k, v in counts.items()) + "。"
        if p.source == "wrong":
            tip += f"其中 {repeated} 道曾答错至少两次。"
        if p.provider:
            turn.ids.update(row["uid"] for row in selected)
            advice = ask(p.provider, key(request), REVIEW,
                         dict(op="observe", sections=dict(counts), minutes=p.minutes - remaining,
                              repeated_errors=repeated if p.source == "wrong" else None), Advice, turn)
            tip += advice.tip
            trace.append("根据选题汇总生成复习方法")
        else:
            tip += "作答前先找证据，交卷后对照解析，记下自己被哪个选项或关键词误导。"
    if turn and not selected:
        turn.new.extend([{"role":"user","content":'{"op":"observe","sections":{}}'},
                         {"role":"assistant","content":'{"tip":"没有符合条件的题。"}'}])
    return {"items": selected, "tip": tip, "minutes": p.minutes - remaining,
            "trace": trace, "order": sel.order, "focus": sel.focus, "source": p.source}


@router.post("/plan")
def plan(p: Study, request: Request):
    if p.provider:
        with Turn(p, key(request), "plan") as turn:
            result = ask(p.provider, key(request), SCHEDULE,
                         dict(op="plan", exam=p.exam, goal=p.goal, minutes=p.minutes), Plan, turn)
            if sum(b.minutes for b in result.blocks) != p.minutes:
                raise HTTPException(502, "模型分配的时间与预算不符，已拦截。可改用离线规划。")
            return dict(result.model_dump(), usage=turn.metrics)
    n = p.minutes // 5
    task = next((action for pattern, action in [
        ("听力|精听", "先盲听，再逐句复听，把听漏的表达补进听写稿。"),
        ("翻译", "分句标出主谓，完成初译后核对否定、数字和时态。"),
        ("写作|作文", "写出主题句和两条论据，完成一段有明确衔接的草稿。"),
        ("词|背", "先遮住释义回忆，再为想不起来的词各写一个短句。"),
    ] if re.search(pattern, p.goal)), "限时读一段英文，为每个判断标出原文依据，再核对理解。")
    return Plan(blocks=[Block(minutes=n, action="不看笔记回忆上次学习内容，写下本次最想解决的一个问题。"),
                        Block(minutes=p.minutes-2*n, action=task),
                        Block(minutes=n, action="合上材料复述要点，写下一处需要明天再检查的内容。")])


@router.post("/grade")
def correct(p: Draft, request: Request):
    if p.exam not in ("cet4", "cet6"):
        raise HTTPException(400, "此批改量表仅用于四级和六级。")
    if not p.provider or not p.task.strip() or not p.draft.strip():
        raise HTTPException(400, "请提供模型配置、题目或原文以及你的草稿。")
    with Turn(p, key(request), p.kind, remember=False) as turn:
        feedback = grade(p.provider, key(request), p.kind, p.exam, p.task, p.draft, turn)
        return dict(feedback, usage=turn.metrics) if p.thread else feedback


class PaperGrade(Task):
    review_uid: str | None = Field(default=None, min_length=1, max_length=250)
    sid: int = Field(gt=0)
    provider: Provider
    thread: str = Field(pattern="^[a-zA-Z0-9-]{20,64}$")


@router.post("/paper-grade")
def evaluate_paper(p: PaperGrade, request: Request):
    return grade_paper(p, key(request))


class Tutor(Task):
    sid: int = Field(gt=0)
    thread: str = Field(pattern="^[a-zA-Z0-9-]{20,64}$")
    scope: Literal["current", "wrong"]
    uid: str | None = Field(default=None, max_length=250)
    offset: int = Field(default=0, ge=0, le=10000)
    goal: Text
    clear: bool = False


@router.post("/tutor")
def tutor(p: Tutor, request: Request):
    return explain(p, key(request))


class Conversation(Task):
    provider: Provider
    thread: str = Field(pattern="^[a-zA-Z0-9-]{20,64}$")
    kind: Literal["recommend", "plan", "essay", "translation"]


class Follow(Conversation):
    goal: Text


@router.post("/follow")
def follow(p: Follow, request: Request):
    if p.kind not in ("recommend", "plan"):
        raise HTTPException(400, "批改任务独立处理。")
    with Turn(p, key(request), p.kind, follow=True) as turn:
        result = ask(p.provider, key(request), REVIEW if p.kind == "recommend" else SCHEDULE,
                     dict(op="explain", question=p.goal), Advice, turn)
        return dict(tip=result.tip, usage=turn.metrics)


@router.post("/forget")
def reset(p: Conversation, request: Request):
    forget(p.thread, p.provider, key(request), p.exam, p.kind)
    return {"ok": True}


def tokens(text: str):
    return re.findall(r"[a-z]+(?:['-][a-z]+)*", text.lower().replace("’", "'"))


@router.post("/deck")
def deck(p: Deck):
    now = int(time.time())
    with closing(db.connect()) as conn:
        explicit = tokens(p.words)
        counts = Counter()
        if p.words.strip():
            counts.update(explicit[:100])
        else:
            rows = conn.execute("""SELECT t.text FROM text_marks t JOIN papers p ON p.paper_key=t.paper_key
                WHERE p.exam_type=? ORDER BY t.created_at DESC LIMIT 1500""", (p.exam,))
            for row in rows:
                words = tokens(row["text"])
                if 0 < len(words) <= 5:
                    counts.update(w for w in words if len(w) >= 3 and len(w) <= 60)
        progress = {r["word"]: r["due"] for r in conn.execute(
            "SELECT word,due FROM coach_words WHERE exam=?", (p.exam,))}
    due = [w for w in progress if progress[w] <= now] if not p.words.strip() else []
    fresh = [w for w, _ in counts.most_common() if len(w) <= 60 and progress.get(w, 0) <= now]
    wanted = list(dict.fromkeys(sorted(due, key=progress.get) + fresh))[:100]
    result = batch_lookup(BatchLookupRequest(words=wanted))["items"]
    cards = [dict(word=w, meanings=result[w]["meanings"][:3], phonetic=result[w]["phonetic"],
                  marked=0 if explicit else counts[w], due=w in progress)
             for w in wanted if result.get(w, {}).get("meanings")]
    return {"cards": cards[:12], "pending": sum(t > now for w, t in progress.items()
                                                if not p.words.strip() or w in counts)}


@router.post("/rate")
def rate(p: Rating):
    if not batch_lookup(BatchLookupRequest(words=[p.word]))["items"].get(p.word, {}).get("meanings"):
        raise HTTPException(400, "词库中没有这个单词。")
    with closing(db.connect()) as conn, conn:
        row = conn.execute("SELECT stage FROM coach_words WHERE exam=? AND word=?", (p.exam, p.word)).fetchone()
        stage = min((row["stage"] if row else 0) + 1, 5) if p.known else 0
        delay = db.REVIEW_DELAYS[stage]
        due = int(time.time()) + delay
        conn.execute("INSERT OR REPLACE INTO coach_words(exam,word,stage,due) VALUES(?,?,?,?)",
                     (p.exam, p.word, stage, due))
    return {"delay": delay, "due": due}
