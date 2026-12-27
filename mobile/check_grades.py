"""Compare the shipping mobile grader against desktop submissions on an isolated seed."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
BANK = ROOT / "build/mobile-bank"
NODE = """
const fs = require("fs")
const grade = require("./grades.js").grade
const bank = process.argv[1]
const read = name => JSON.parse(fs.readFileSync(bank+"/"+name+".json"))
const index = read("index")
for(const test of JSON.parse(fs.readFileSync("cases.json"))) {
  const data=read(test.paper_key)
  const questions=data.questions.map(q=>({...q,...data.extra[q.uid]}))
  const result=grade(index,test,questions,data.note,"fixture")
  fs.writeFileSync(test.paper_key+".json", JSON.stringify(result))
}
"""


def check(temp):
    for k in list(os.environ):
        if k.startswith(("CET6_", "CET_")):
            del os.environ[k]
    db_file = temp / "test.db"
    shutil.copyfile(ROOT / "seed/cet6.db", db_file)
    os.environ.update(CET6_DB_PATH=str(db_file), CET6_PROJECT_DIR=str(temp), CET_AUTO_MERGE="0")
    from app import db
    from app.routers import sessions
    db.init_db()
    cases = []
    expected = {}
    index = json.loads((BANK / "index.json").read_text(encoding="utf-8"))
    for exam, board in index["exams"].items():
        for paper in board["papers"]:
            key = paper["paper_key"]
            item = json.loads((BANK / (key + ".json")).read_text(encoding="utf-8"))
            answers = {}
            revealed = []
            for i, q in enumerate(item["questions"]):
                uid = q["uid"]
                assert "answer" not in q
                answer = item["extra"][uid].get("answer")
                if i % 4 == 0:
                    revealed.append(uid)
                if q["section"] not in index["objective"]:
                    answers[uid] = "practice draft"
                elif i % 3 == 0 and answer:
                    answers[uid] = answer
                elif i % 3 == 1:
                    answers[uid] = "B" if answer == "A" else "A"
            sid = sessions.create_session(key)["session_id"]
            with closing(db.connect()) as conn:
                conn.execute("UPDATE sessions SET answers_json=?, revealed_uids=? WHERE id=?",
                             (json.dumps(answers), json.dumps(revealed), sid))
                conn.commit()
            result = sessions.submit_session(sid)["result"]
            result["submitted_at"] = "fixture"
            expected[key] = result
            cases.append(dict(paper_key=key, exam=exam, mode="full", answers=answers, revealed=revealed))
    (temp / "cases.json").write_text(json.dumps(cases), encoding="utf8")
    tsc = ROOT / "frontend/node_modules/typescript/bin/tsc"
    subprocess.run(["node", tsc, ROOT / "frontend/src/mobile/grades.ts", "--target", "es2020",
                    "--module", "commonjs", "--skipLibCheck", "--outDir", temp], check=True)
    subprocess.run(["node", "-e", NODE, BANK], cwd=temp, check=True)
    for key, actual in expected.items():
        mobile = json.loads((temp / (key + ".json")).read_text(encoding="utf-8"))
        if actual != mobile:
            diff = [k for k in actual if actual[k] != mobile.get(k)]
            raise AssertionError((key, diff, str(actual[diff[0]])[:150], str(mobile.get(diff[0]))[:150]))
    print("Matched",len(cases),"papers and",sum(len(r["detail"]) for r in expected.values()),"question results")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        check(Path(td))
