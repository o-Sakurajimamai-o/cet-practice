"""Temporary learner data and a loopback-only Chat Completions test double."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import tempfile
import threading
import unittest

from test_auto_merge import db, db_merge, request


class MockAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), payload))
        result = self.server.responses.pop(0)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps(result)}}]}).encode())


class CoachFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock = HTTPServer(("127.0.0.1", 0), MockAPI)
        cls.provider = {"base": f"http://127.0.0.1:{cls.mock.server_port}/v1", "model": "mock"}
        threading.Thread(target=cls.mock.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.mock.shutdown()
        cls.mock.server_close()

    def setUp(self):
        self.mock.calls = []
        self.mock.responses = []
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / "sandbox.db"
        db.init_db()
        with closing(db.connect()) as c, c:
            for i, exam in enumerate(("cet4", "cet6"), 1):
                c.execute("INSERT INTO papers(id, paper_key, year,month,set_no,exam_type) VALUES(?,?,2025,6,1,?)",
                          (i, exam, exam))
                for n in range(1,6):
                    uid = f"{exam}:{n}"
                    section = "listening" if n == 1 else "reading1"
                    c.execute("""INSERT INTO questions(uid,paper_id,paper_key,section,q_no,q_index,qtype,answer)
                                 VALUES(?,?,?,?,?,?,'mcq',?)""", (uid,i,exam,section,n,n,None if n == 5 else "A"))
                    c.execute("INSERT INTO wrong_book(uid,wrong_count,resolved) VALUES(?,?,?)", (uid,n,int(n==4)))
            c.execute("INSERT INTO text_marks VALUES('m','cet6','reading1',0,0,8,'evidence','2026-12-11')")
        self.base = {"exam":"cet6", "minutes":5, "count":3, "goal":"推荐阅读题"}

    def tearDown(self):
        db.DB_PATH = self.previous
        self.tmp.cleanup()

    def post(self, method, data, status=200):
        code, out = request("POST", "/api/coach/" + method, json_body=data, headers={"X-Study-Key": "test-only"})
        self.assertEqual(code,status,out)
        return out


class CoachTests(CoachFixture):
    def test_scope_budget_marks_and_explicit_redo(self):
        r = self.post("recommend",self.base)
        self.assertEqual([row["uid"] for row in r["items"]],["cet6:3"])
        self.assertEqual(r["items"][0]["marks"],1)
        with closing(db.connect()) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],0)
        code, out = request("POST","/api/sessions/redo",json_body={"uids":["cet6:3"]})
        self.assertEqual(code,200,out)

    def test_empty_never_substitutes(self):
        self.assertFalse(self.post("recommend",dict(self.base,focus="matching"))["items"])
        with closing(db.connect()) as c, c:
            c.execute("UPDATE wrong_book SET resolved=1")
        self.assertFalse(self.post("recommend",self.base)["items"])
        self.assertTrue(self.post("recommend",dict(self.base,source="bank"))["items"])

    def test_online_tool_selection_aggregate_only(self):
        self.mock.responses = [{"focus":"reading","order":"marked","count":18}, {"tip":"定位依据。"}]
        r=self.post("recommend",dict(self.base,provider=self.provider))
        self.assertEqual(len(r["items"]),1)
        self.assertIn("定位依据", r["tip"])
        self.assertEqual(len(self.mock.calls),2)
        for path,auth,body in self.mock.calls:
            self.assertEqual(path,"/v1/chat/completions")
            self.assertEqual(auth,"Bearer test-only")
            for token in ("cet6:3","evidence","test-only","paper_key"):
                self.assertNotIn(token,json.dumps(body))

    def test_unapproved_action(self):
        self.mock.responses = [{"focus":"reading","order":"recent","count":1,"sql":"anything"}]
        self.post("recommend",dict(self.base,provider=self.provider),502)

    def test_plan_read_isolation_and_minutes(self):
        with closing(db.connect()) as c,c:
            c.execute("DROP TABLE wrong_book")
            c.execute("DROP TABLE text_marks")
        r=self.post("plan",{"exam":"cet4","minutes":23,"goal":"翻译"})
        self.assertEqual(sum(x["minutes"] for x in r["blocks"]),23)
        self.mock.responses = [{"blocks":[{"action":"练习听力","minutes":55}]}]
        self.post("plan",{"exam":"cet6","minutes":20,"provider":self.provider},502)

    def test_deck_retention_backup_and_merge(self):
        self.assertFalse(self.post("deck",{"exam":"cet4"})["cards"])
        self.assertEqual(self.post("deck",{"exam":"cet6"})["cards"][0]["word"],"evidence")
        self.assertEqual(self.post("rate",{"exam":"cet6","word":"evidence","known":True})["delay"],86400)
        self.assertFalse(self.post("deck",{"exam":"cet6"})["cards"])
        with closing(db.connect()) as c,c:
            c.execute("DELETE FROM text_marks")
            c.execute("DELETE FROM wrong_book")
            c.execute("UPDATE coach_words SET due=1")
        self.assertTrue(self.post("deck",{"exam":"cet6"})["cards"][0]["due"])
        self.assertEqual(self.post("rate",{"exam":"cet6","word":"evidence","known":False})["delay"],600)
        code,backup=request("GET","/api/backup/export")
        self.assertEqual(code,200)
        self.assertEqual(backup["coach_words"][0]["stage"],0)
        with closing(db.connect()) as c,c:
            self.assertEqual(db_merge.extract_sqlite_payload(c)["data"]["coach_words"],backup["coach_words"])
            c.execute("DELETE FROM coach_words")
        code,r=request("POST","/api/backup/import",json_body={"data":backup})
        self.assertEqual(code,200,r)
        self.assertEqual(r["imported"]["coach_words"],1)

    def test_feedback_and_quote_guard(self):
        for kind in ("essay","translation"):
            item={"task":"读书有帮助","draft":"Reading help.","exam":"cet6","provider":self.provider,"kind":kind}
            response={"score":8,"rationale":"基本达意","evidence":"Reading","criteria":[{"score":3,"reason":"具体反馈"}]*3,"edits":[
                {"quote":"Reading help","replacement":"Reading helps","why":"单数"}],"next_step":"检查谓语"}
            self.mock.responses=[response]
            self.assertEqual(self.post("grade",item),response)
            response["edits"][0]["quote"]="absent"
            self.mock.responses=[response]
            self.post("grade",item,502)
            response["criteria"][0]["score"]=8
            self.mock.responses=[response]
            self.post("grade",item,502)

    def test_untrusted_origin_and_http(self):
        code,_=request("POST","/api/coach/recommend",json_body=self.base,headers={"Origin":"https://example.org"})
        self.assertEqual(code,403)
        self.post("recommend",dict(self.base,provider={"base":"http://example.org/v1","model":"mock"}),400)
        self.assertEqual(self.mock.calls,[])


    def test_prefix_and_repeat_and_follow_no_lookup(self):
        data=dict(self.base,thread="prefix-trial-0000000001",provider=self.provider)
        self.mock.responses=[{"focus":"reading","order":"repeat","count":1},{"tip":"找依据。"},{"tip":"一题。"}]
        first=self.post("recommend",data)
        self.assertEqual(first["usage"]["unknown"],2)
        second=self.post("recommend",data)
        self.assertEqual(second["usage"]["local"],2)
        self.assertEqual(second["usage"]["calls"],0)
        self.assertEqual(len(self.mock.calls),2)
        with closing(db.connect()) as c,c:
            c.execute("DROP TABLE wrong_book")
        context=dict(kind="recommend",exam="cet6",provider=self.provider,thread=data["thread"])
        self.post("follow",dict(context,goal="几道题？"))
        a,b,c = [payload["messages"] for _,_,payload in self.mock.calls]
        self.assertEqual([len(a),len(b),len(c)],[2,4,6])
        self.assertEqual(a,b[:2])
        self.assertEqual(b,c[:4])
        self.post("forget",context)
        self.post("follow",dict(context,goal="几道题？"),409)

    def test_different_exam_and_model_never_inherit_history(self):
        data=dict(self.base,thread="isolation-000000000000",provider=self.provider)
        self.mock.responses=[{"focus":"reading","order":"repeat","count":1},{"tip":"试试看"}]
        self.post("recommend",data)
        follow=dict(kind="recommend",goal="为什么",exam="cet6",provider=self.provider,thread=data["thread"])
        self.post("follow",dict(follow,exam="cet4"),409)
        self.post("follow",dict(follow,provider=dict(self.provider,model="second")),409)
        self.post("follow",dict(follow,kind="plan"),409)
        self.assertEqual(len(self.mock.calls),2)

    def test_repeated_selection_refreshes_sqlite(self):
        data=dict(self.base,thread="data-refresh-00000000000",provider=self.provider)
        self.mock.responses=[{"focus":"reading","order":"repeat","count":1},{"tip":"找证据"}]
        first=self.post("recommend",data)
        with closing(db.connect()) as c,c:
            c.execute("UPDATE wrong_book SET resolved=1 WHERE uid=?",(first["items"][0]["uid"],))
        second=self.post("recommend",data)
        self.assertNotEqual(second["items"][0]["uid"],first["items"][0]["uid"])
        self.assertEqual(len(self.mock.calls),2)
        self.mock.responses=[{"focus":"reading","order":"repeat","count":1}]
        self.assertFalse(self.post("recommend",dict(data,goal="再来一题"),)["items"])

    def test_cache_metadata(self):
        from app.study_cache import usage_counts
        self.assertEqual(usage_counts({"prompt_tokens":483,"prompt_tokens_details":{"cached_tokens":256}}),(256,483))
        self.assertEqual(usage_counts({"prompt_cache_hit_tokens":20,"prompt_cache_miss_tokens":80}),(20,100))
        self.assertIsNone(usage_counts({"prompt_tokens":40}))
        self.assertIsNone(usage_counts({"prompt_tokens":40,"prompt_cache_hit_tokens":70}))

    def test_invalid_feedback_never_cached(self):
        data=dict(thread="retry-00000000000000000",exam="cet6",provider=self.provider,kind="essay",
                  task="Write a sentence",draft="The sun shines.")
        r={"score":11,"rationale":"清晰","evidence":"sun","criteria":[{"score":4,"reason":"清晰"}]*3,"next_step":"再写一句。"}
        self.mock.responses=[dict(r,edits=[{"quote":"absent","replacement":"other","why":"错"}]),dict(r,edits=[])]
        self.post("grade",data,502)
        self.post("grade",data)
        self.assertEqual(self.post("grade",data)["usage"]["local"],1)
        self.assertEqual(len(self.mock.calls),2)


if __name__ == "__main__":
    unittest.main()
