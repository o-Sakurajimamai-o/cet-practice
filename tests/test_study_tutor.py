"""CET tutor and paper scores on invented learner records, no public network."""
from contextlib import closing
import json
import unittest
from uuid import uuid4

import test_coach
from test_auto_merge import db, request


ESSAY = """Daily reading gives students a quiet space to think. Many of us move from one short video to another without ever asking whether a claim is true. A book slows that habit down.

Last term I spent ten minutes reading before breakfast each day. I kept a notebook and tried to explain the previous chapter in two sentences. At first, I could barely recall the main argument. After a month, I could point out weak evidence in a class discussion and ask more precise questions.

Reading also help me relax. The aim is not to finish as many books as possible, but to notice how a writer builds an idea. Even a short daily routine gives us a chance to practise that skill."""
TRANSLATION = "The library opened exactly 100 years ago. Today it still welcomes visitors on weekends."
PASSAGE = "The pilot extended library hours, but attendance did not rise. Students valued the quieter rooms instead."
FEEDBACK = dict(score=11, evidence="Daily reading", rationale="论述较清楚。", edits=[],
                criteria=[dict(score=4, reason="表达清楚")]*3, next_step="检查谓语。")


class TutorTests(test_coach.CoachFixture):

    def exercise(self, submit=True, translation=TRANSLATION):
        with closing(db.connect()) as c, c:
            c.execute("""UPDATE questions SET stem='What did students value?',analysis_text='关注 instead 引出的信息。',
                      options_json=? WHERE paper_key='cet6'""",
                      (json.dumps([dict(key="A", text="Quiet rooms"),dict(key="B", text="More visitors")]),))
            for section, kind, prompt in [
                ("writing","essay","Write 120 to 180 words on the benefits of daily reading."),
                ("translation","translation","图书馆于一百多年前开放。如今它周末仍免费接待读者。")]:
                c.execute("""INSERT INTO questions(uid,paper_id,paper_key,section,q_no,q_index,qtype,stem)
                             VALUES(?,2,'cet6',?,1,0,?,?)""", (kind, section, kind, prompt))
            c.execute("""INSERT INTO section_materials(paper_id,section,content_json)
                         VALUES(2,'reading1',?)""", (json.dumps(dict(passage=PASSAGE,secret="must-not-share")),))
        code, data = request("POST","/api/sessions?paper_key=cet6")
        self.assertEqual(code,200,data)
        sid = data["session_id"]
        answers = {"cet6:1":"A", "cet6:2":"B", "cet6:3":"B", "essay":ESSAY, "translation":translation}
        code, data = request("PUT",f"/api/sessions/{sid}",json_body=dict(answers=answers))
        self.assertEqual(code,200,data)
        if submit:
            code, data = request("POST",f"/api/sessions/{sid}/submit")
            self.assertEqual(code,200,data)
        return dict(sid=sid,exam="cet6",provider=self.provider,thread=str(uuid4()))

    def test_scope_and_no_reveal(self):
        p = dict(self.exercise(False),scope="current",uid="cet6:2",goal="为什么")
        self.post("tutor",p,409)
        request("POST",f"/api/sessions/{p['sid']}/submit")
        for uid in ["essay", "cet4:2", "missing"]:
            self.post("tutor",dict(p,uid=uid),400)
        self.post("tutor",dict(p,exam="cet4"),400)
        self.assertFalse(self.mock.calls)

    def test_offline_wrong_and_no_key(self):
        p = dict(self.exercise(),provider=None,scope="wrong",goal="我的错题")
        self.assertEqual([r["uid"] for r in self.post("tutor",p)["items"]],["cet6:2","cet6:3"])
        self.post("tutor",dict(p,offset=4),400)
        self.post("tutor",dict(p,scope="current",uid="cet6:5"))
        self.assertFalse(self.mock.calls)

    def test_continuity_grounding_scope_and_reset(self):
        p = dict(self.exercise(),scope="current",uid="cet6:2",goal="为什么错")
        item = dict(ref=1, quote="quieter rooms", why="注意转折")
        reply = dict(answer="关注 instead",items=[item],practice="复述")
        self.mock.responses = [reply]*5
        self.post("tutor",p)
        self.assertEqual(self.post("tutor",p)["usage"]["local"],1)
        self.post("tutor",dict(p,goal="哪个词？"))
        self.post("tutor",dict(p,uid="cet6:3"))
        self.post("tutor",dict(p,clear=True))
        self.post("tutor",p)
        a,b,c,d = [body["messages"] for _,_,body in self.mock.calls]
        self.assertEqual(a,b[:2])
        self.assertNotIn(PASSAGE,b[-1]["content"])
        self.assertEqual(len(c),2)
        self.assertEqual(a,d)
        for token in ["must-not-share","cet6:2","Daily reading","test-only"]:
            self.assertNotIn(token,json.dumps(b))
        self.mock.responses=[dict(reply,items=[dict(item,quote="invented")]),dict(reply,items=[dict(item,ref=3)])]
        for i in range(2):
            self.post("tutor",dict(p,goal="找证据"),502)

    def test_grade_partial_retry_snapshot_history(self):
        p = self.exercise()
        self.mock.responses=[FEEDBACK,dict(FEEDBACK,score=16)]
        out = self.post("paper-grade",p)
        self.assertEqual(len(out["errors"]),1)
        self.assertEqual(out["report"]["covered"],22)
        request("PUT",f"/api/sessions/{p['sid']}/drafts",json_body=dict(drafts={"essay":"New text."}))
        self.mock.responses=[dict(FEEDBACK,evidence="library",score=9)]
        out = self.post("paper-grade",p)
        self.assertFalse(out["errors"])
        self.assertEqual(out["report"]["earned"],21)
        self.assertEqual(out["report"]["covered"],37)
        self.assertEqual(self.post("paper-grade",p)["report"],out["report"])
        self.assertEqual(len(self.mock.calls),3)
        r = request("GET",f"/api/sessions/{p['sid']}/result")[1]
        self.assertEqual(r["detail"]["essay"]["text"],"New text.")
        self.assertEqual(r["detail"]["essay"]["submitted_text"],ESSAY)
        self.assertEqual(r["cet_grade"],out["report"])
        self.assertEqual(r["accuracy"],0.3333)

    def test_blind_second_reading_never_regrades_or_changes_total(self):
        p = self.exercise(translation="")
        r = dict(p,review_uid="essay")
        self.post("paper-grade",r,400)
        self.mock.responses = [dict(FEEDBACK,rationale="FIRST-PRIVATE"),dict(score=8,evidence="Daily reading",rationale="复核依据")]
        first = self.post("paper-grade",p)["report"]
        second = self.post("paper-grade",r)["report"]
        self.assertEqual(first["earned"],second["earned"])
        self.assertEqual(second["grades"]["essay"]["review"]["score"],8)
        self.assertNotIn("FIRST-PRIVATE",json.dumps(self.mock.calls[-1]))
        self.assertFalse(self.post("paper-grade",r)["usage"])
        self.assertEqual(len(self.mock.calls),2)

    def test_empty_skipped_and_zero(self):
        p = self.exercise(translation="   ")
        self.mock.responses=[FEEDBACK]
        result = self.post("paper-grade",p)
        self.assertEqual(len(self.mock.calls),1)
        self.assertEqual(result["report"]["grades"]["translation"],dict(score=0,blank=True))

    def test_evidence_selection_by_material_type(self):
        from app.study_tutor import source
        q = {"section":"listening","group_key":"g2","q_no":6}
        mat = dict(groups=[dict(key="g1",lines=[dict(en="Other.")]),
                           dict(key="g2",lines=[dict(en="My text.",zh="not shared")])])
        self.assertEqual(source(q,{},mat),"My text.")
        paragraphs = [dict(label=x,text=x.lower()) for x in "ABC"]
        self.assertEqual(source(dict(section="matching"),dict(choice="B",answer="C"),
                                dict(paragraphs=paragraphs)),"B. b\nC. c")

    def test_no_grading_legacy_or_unsubmitted_or_redo(self):
        p = self.exercise(False)
        self.post("paper-grade",p,409)
        request("POST",f"/api/sessions/{p['sid']}/submit")
        with closing(db.connect()) as c,c:
            raw=json.loads(c.execute("SELECT result_json FROM sessions").fetchone()[0])
            del raw["detail"]["essay"]["submitted_text"]
            c.execute("UPDATE sessions SET result_json=?", (json.dumps(raw),))
        self.post("paper-grade",p,409)
        with closing(db.connect()) as c,c:
            c.execute("UPDATE sessions SET mode='redo'")
        self.post("paper-grade",p,400)
        self.assertFalse(self.mock.calls)

    def test_snapshot_survives_answer_correction(self):
        p = dict(self.exercise(),scope="current",uid="cet6:2",goal="为什么错")
        with closing(db.connect()) as c,c:
            c.execute("UPDATE questions SET answer='B' WHERE uid='cet6:2'")
        self.mock.responses=[dict(answer="依据",items=[dict(ref=1,quote="instead",why="转折")],practice="复述")]
        self.post("tutor",p)
        case = json.loads(self.mock.calls[-1][2]["messages"][-1]["content"])["cases"][0]
        self.assertEqual((case["choice"],case["answer"],case["verdict"]),("B","A","wrong"))

    def test_weights_and_missing_keys(self):
        from app.study_paper import summary
        sections=["listening"]*25+["cloze"]*10+["matching"]*10+["reading1"]*5+["reading2"]*5
        questions={i:dict(q_no=i,section=section) for i,section in enumerate(sections,1)}
        details={i:dict(kind="objective",verdict="correct") for i in questions}
        grades={"e":{"score":15},"t":{"score":15}}
        report=summary(questions,dict(detail=details),grades)
        self.assertEqual((report["earned"],report["covered"]),(100,100))
        details[26]["verdict"]="unanswered"
        details[16]["verdict"]="wrong"
        details[46]["verdict"]="no_key"
        report=summary(questions,dict(detail=details),grades)
        self.assertEqual((report["earned"],report["covered"]),(95.5,98))


if __name__ == "__main__":
    unittest.main()
