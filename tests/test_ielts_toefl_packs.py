"""Tests for IELTS/TOEFL exam boards, tolerant fill grading, and BYO local pack import."""
from __future__ import annotations

import asyncio
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi import HTTPException, UploadFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import db, ielts_grading  # noqa: E402
from backend.app.common import get_root, set_runtime_paths  # noqa: E402
from backend.app.routers import media, packs, papers, sessions  # noqa: E402


class TestIeltsToeflPacks(unittest.TestCase):
    def test_ielts_fill_tolerant_grading(self):
        # British vs American spelling
        self.assertTrue(ielts_grading.grade_fill_answer("color", "colour"))
        self.assertTrue(ielts_grading.grade_fill_answer("GRAY", "grey"))
        self.assertTrue(ielts_grading.grade_fill_answer("center", "centre"))
        self.assertTrue(ielts_grading.grade_fill_answer("organize", "organise"))

        # Optional parenthetical words & slash alternatives
        self.assertTrue(ielts_grading.grade_fill_answer("library", "(the) library"))
        self.assertTrue(ielts_grading.grade_fill_answer("the library", "(the) library"))
        self.assertTrue(ielts_grading.grade_fill_answer("12", "12 / twelve"))
        self.assertTrue(ielts_grading.grade_fill_answer("Twelve", "12 / twelve"))
        self.assertTrue(ielts_grading.grade_fill_answer("gray color", "grey (colour) / gray (color)"))
        self.assertTrue(ielts_grading.grade_fill_answer("grey", "grey (colour) / gray (color)"))

        # Hyphen & punctuation tolerance
        self.assertTrue(ielts_grading.grade_fill_answer("well known", "well-known"))
        self.assertFalse(ielts_grading.grade_fill_answer("wrong answer", "native plants"))
        self.assertFalse(ielts_grading.grade_fill_answer("", "native plants"))

    def test_demo_packs_and_ielts_session_grading(self):
        orig_db = db.DB_PATH
        orig_root = get_root()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            res_dir = tmp_path / "resources"
            res_dir.mkdir()
            db.DB_PATH = tmp_path / "test.db"
            set_runtime_paths(root=res_dir)
            try:
                db.init_db()

                # 1. Seed original demo packs for IELTS & TOEFL
                seeded = packs.seed_demo_packs(exam="all")
                self.assertTrue(seeded["ok"])
                self.assertEqual(len(seeded["imported"]), 2)

                # 2. Verify both boards list their papers
                ielts_list = papers.list_papers(exam="ielts")["papers"]
                toefl_list = papers.list_papers(exam="toefl")["papers"]
                self.assertTrue(any(p["paper_key"] == "ielts-demo-academic-1" for p in ielts_list))
                self.assertTrue(any(p["paper_key"] == "toefl-demo-2026-1" for p in toefl_list))

                # 3. Create IELTS session and answer fill (US spelling), map_match, tfng, ynng
                sess = sessions.create_session(paper_key="ielts-demo-academic-1")
                sid = sess["session_id"]
                answers = {
                    "ielts-demo-academic-1:listening:1": "twelve",
                    "ielts-demo-academic-1:listening:2": "gray color",
                    "ielts-demo-academic-1:listening:3": "B",
                    "ielts-demo-academic-1:listening:4": "C",
                    "ielts-demo-academic-1:reading1:5": "TRUE",
                    "ielts-demo-academic-1:reading1:6": "FALSE",
                    "ielts-demo-academic-1:reading1:7": "NOT GIVEN",
                    "ielts-demo-academic-1:reading1:8": "YES",
                    "ielts-demo-academic-1:reading1:9": "native plants",
                    "ielts-demo-academic-1:reading1:10": "maintenance",
                }
                save_res = sessions.save_state(sid, sessions.SaveState(answers=answers))
                self.assertTrue(save_res["ok"])

                sub = sessions.submit_session(sid)
                self.assertTrue(sub["ok"])
                self.assertEqual(sub["result"]["correct"], 10)
                self.assertEqual(sub["result"]["wrong"], 0)

                # 4. Import a custom ZIP pack with a diagram image & delete it
                buf = io.BytesIO()
                manifest = {
                    "exam_type": "ielts",
                    "paper_key": "ielts-zip-test-1",
                    "title": "Custom ZIP Pack",
                    "year": 2026,
                    "materials": [
                        {
                            "section": "listening",
                            "content": {"diagram_file": "images/map.svg", "map_labels": ["A", "B"]},
                        }
                    ],
                    "questions": [
                        {"section": "listening", "q_no": 1, "qtype": "map_match", "stem": "Find entrance", "answer": "A"}
                    ],
                }
                with zipfile.ZipFile(buf, "w") as zf:
                    zf.writestr("manifest.json", json.dumps(manifest))
                    zf.writestr("images/map.svg", "<svg xmlns='http://www.w3.org/2000/svg'></svg>")
                buf.seek(0)

                upload = UploadFile(filename="pack.zip", file=buf)
                imp = asyncio.run(packs.import_pack(upload))
                self.assertTrue(imp["ok"])
                self.assertEqual(imp["paper_key"], "ielts-zip-test-1")

                resp = media.pack_media_file("ielts-zip-test-1", "map.svg")
                self.assertTrue(Path(resp.path).is_file())

                del_res = packs.delete_pack("ielts-zip-test-1")
                self.assertTrue(del_res["ok"])
                with self.assertRaises(HTTPException):
                    media.pack_media_file("ielts-zip-test-1", "map.svg")
            finally:
                db.DB_PATH = orig_db
                set_runtime_paths(root=orig_root)


if __name__ == "__main__":
    unittest.main()
