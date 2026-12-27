"""Compile offline read-only phone assets from a clean seed, never the user's database."""
import json
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
OUT = ROOT / "build/mobile-bank"


def emit(name, obj):
    content = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    (OUT / (name + ".json")).write_text(content, encoding="utf8")


def export(folder):
    for key in list(os.environ):
        if key.startswith(("CET6_", "CET_")):
            del os.environ[key]
    (folder / "data").mkdir()
    path = folder / "data/cet6.db"
    shutil.copyfile(ROOT / "seed/cet6.db", path)
    shutil.copyfile(ROOT / "seed/import-report.json", folder / "data/import-report.json")
    os.environ.update(CET6_DB_PATH=str(path), CET6_PROJECT_DIR=str(folder), CET_AUTO_MERGE="0",
                      CET_AUDIO_EDITION="NoAudio")
    from app import main, db, kaoyan, listening
    from app.routers import sessions, papers, dictionary, review, media
    from app.common import OBJECTIVE_SECTIONS
    main.startup()
    with closing(sqlite3.connect(path)) as conn:
        for table in ("sessions", "wrong_book", "notes", "favorites", "text_marks", "manual_fixes", "coach_words"):
            if conn.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
                raise ValueError("Personal records found in seed: " + table)
    OUT.mkdir(exist_ok=True, parents=True)
    for stale in OUT.glob("*.json"):
        stale.unlink()
    catalog = media.listening_catalog()
    emit("audio", {"url": listening.ARCHIVE, "length": listening.ARCHIVE_SIZE,
                   "files": list(listening.CATALOG.values())})
    index = {"audio": catalog, "exams": {}, "version": main.APP_VERSION,
             "weights": kaoyan.HALF_POINTS, "scoreFrom": kaoyan.SCORE_FROM_YEAR,
             "rule": kaoyan.SCORE_RULE, "objective": sorted(OBJECTIVE_SECTIONS)}
    count = 0
    for exam in ("cet4", "cet6", "kaoyan"):
        board = papers.list_papers(exam=exam)
        index["exams"][exam] = board
        report = review.import_report(exam)
        emit("report-" + exam, report)
        for paper in board["papers"]:
            key = paper["paper_key"]
            if not key.replace("-", "").isalnum():
                raise ValueError(key)
            sid = sessions.create_session(key)["session_id"]
            before = sessions.get_session(sid)
            result = sessions.submit_session(sid)["result"]
            after = sessions.get_session(sid)
            # Keep answers and reference-only fields separate until reveal or submission.
            public = before["questions"]
            count += len(public)
            additions = {}
            for first, full in zip(public, after["questions"], strict=True):
                assert first["uid"] == full["uid"]
                first["source_file"] = None
                full["source_file"] = None
                extra = {k: v for k, v in full.items() if k not in first or v != first[k]}
                additions[first["uid"]] = extra
            payload = {"questions": public, "extra": additions, "note": result["note"],
                       "sections": before["sections"], "paper": after["papers_by_key"][key]}
            if before["sections"] != after["sections"]:
                payload["solutions"] = after["sections"]
            emit(key, payload)
        print(exam, len(board["papers"]), "papers")
    index["count"] = count
    emit("index", index)
    words = dictionary._load_dict()["words"]
    emit("dictionary", {word: dictionary._format_entry(word, entry, words)
                        for word, entry in sorted(words.items())})
    print(count, "questions,", len(words), "words,", len(catalog), "audio tracks")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="cet-mobile-") as work:
        export(Path(work))
