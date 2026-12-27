"""Post-update automatic record merge, legacy discovery, and SQLite DB import tests."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parents[1]
SEED_DB = PROJECT / "seed" / "cet6.db"

if str(PROJECT / "backend") not in sys.path:
    sys.path.insert(0, str(PROJECT / "backend"))

_BOOT_DIR = tempfile.TemporaryDirectory(prefix="cet-auto-merge-boot-")
os.environ["CET6_DB_PATH"] = str(Path(_BOOT_DIR.name) / "boot.db")
os.environ["CET_AUTO_MERGE"] = "0"

from app import common, db, db_merge, main as app_main  # noqa: E402


async def asgi_call(method: str, target: str, *, json_body=None, raw_body: bytes = b"", headers=None):
    parsed = urlsplit(target)
    body = json.dumps(json_body, ensure_ascii=False).encode("utf-8") if json_body is not None else raw_body
    raw_headers = [(b"host", b"localhost")]
    if json_body is not None:
        raw_headers.append((b"content-type", b"application/json"))
    raw_headers += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": parsed.path,
        "raw_path": parsed.path.encode(),
        "query_string": parsed.query.encode(),
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8765),
    }
    sent = False
    status = 500
    chunks: list[bytes] = []

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app_main.app(scope, receive, send)
    payload = b"".join(chunks)
    try:
        return status, json.loads(payload.decode("utf-8"))
    except ValueError:
        return status, payload.decode("utf-8", errors="replace")


def request(method: str, target: str, *, json_body=None, raw_body: bytes = b"", headers=None, include_custom_header: bool = True):
    merged_headers = dict(headers or {})
    if include_custom_header and "X-CET-Request" not in merged_headers:
        merged_headers["X-CET-Request"] = "1"
    return asyncio.run(asgi_call(method, target, json_body=json_body, raw_body=raw_body, headers=merged_headers))


def build_multipart(field_name: str, filename: str, content: bytes) -> tuple[bytes, dict[str, str]]:
    boundary = "----CetAutoMergeTestBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pick_sample_paper_and_question(db_path: Path) -> tuple[int, str, str]:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT p.id, p.paper_key, q.uid FROM papers p JOIN questions q ON q.paper_id=p.id "
            "WHERE q.qtype='mcq' AND q.section='listening' LIMIT 1"
        ).fetchone()
        assert row is not None
        return row["id"], row["paper_key"], row["uid"]


def _init_db_at(path: Path) -> None:
    prev = db.DB_PATH
    try:
        db.DB_PATH = path
        db.init_db()
    finally:
        db.DB_PATH = prev


def create_mini_seed_db(path: Path) -> tuple[int, str, str]:
    """Create a fast self-contained seed DB (or copy from real seed if available)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if SEED_DB.is_file():
        shutil.copy2(SEED_DB, path)
        _init_db_at(path)
        return pick_sample_paper_and_question(path)
    _init_db_at(path)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "INSERT INTO papers(paper_key, year, month, set_no, exam_type, title) VALUES(?,?,?,?,?,?)",
            ("2025-06-set1", 2025, 6, 1, "cet6", "2025年6月六级第1套"),
        )
        pid = conn.execute("SELECT id FROM papers WHERE paper_key='2025-06-set1'").fetchone()[0]
        uid = "2025-06-set1:listening:1"
        conn.execute(
            "INSERT INTO questions(uid, paper_id, paper_key, section, q_no, q_index, qtype, stem, options_json, answer) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, pid, "2025-06-set1", "listening", 1, 0, "mcq", "Q1", '["A","B","C","D"]', "A"),
        )
        conn.commit()
        return pid, "2025-06-set1", uid


class AutoMergeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cet-auto-merge-case-")
        self.tmp = Path(self._tmp.name)
        self._orig_db_path = db.DB_PATH
        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "CET6_DB_PATH",
                "CET6_PROJECT_DIR",
                "CET6_APP_HOME",
                "CET6_USER_ROOT",
                "CET_SETTINGS_PATH",
                "CET_AUTO_MERGE",
                "CET_INSTALL_REGISTRY_PATH",
                "CET_RESOURCE_ROOT",
                "CET6_RESOURCE_ROOT",
                "CET_PDF_RESOURCE_ROOT",
                "CET_AUDIO_EDITION",
            )
        }
        self._orig_main_paths = (app_main.PROJECT, app_main.ROOT, app_main.PDF_ROOT, app_main.AUDIO_EDITION)
        self.registry_path = self.tmp / "registry" / "known-installs.json"
        os.environ["CET_INSTALL_REGISTRY_PATH"] = str(self.registry_path)
        os.environ["CET_AUTO_MERGE"] = "0"

    def tearDown(self):
        db.DB_PATH = self._orig_db_path
        app_main.PROJECT, app_main.ROOT, app_main.PDF_ROOT, app_main.AUDIO_EDITION = self._orig_main_paths
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _activate_target(self, target_home: Path, target_db: Path):
        db.DB_PATH = target_db
        os.environ["CET6_DB_PATH"] = str(target_db)
        os.environ["CET6_PROJECT_DIR"] = str(target_home)
        os.environ["CET6_APP_HOME"] = str(target_home)
        os.environ["CET6_USER_ROOT"] = str(target_home)
        os.environ["CET_SETTINGS_PATH"] = str(target_home / "settings.json")
        app_main.PROJECT = target_home
        common.set_runtime_paths(root=target_home / "resources", pdf_root=None, audio_edition="NoAudio")

    def test_legacy_v1_schema_extraction_and_source_immutability(self):
        target_db = self.tmp / "target" / "data" / "cet6.db"
        _pid, paper_key, uid = create_mini_seed_db(target_db)

        # Build a minimal legacy v1.0 DB missing text_marks, exam_type, title,
        # session_key, scope_json, state_revision, audio_paper_key, and wrong_book.updated_at.
        legacy_db = self.tmp / "legacy" / "data" / "cet6.db"
        legacy_db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.executescript(
                """
                CREATE TABLE papers (id INTEGER PRIMARY KEY, paper_key TEXT UNIQUE NOT NULL);
                CREATE TABLE sessions (
                    id INTEGER PRIMARY KEY,
                    paper_id INTEGER NOT NULL,
                    mode TEXT DEFAULT 'full',
                    started_at TEXT,
                    updated_at TEXT,
                    submitted_at TEXT,
                    answers_json TEXT DEFAULT '{}',
                    current_uid TEXT,
                    elapsed_sec INTEGER DEFAULT 0,
                    audio_pos REAL DEFAULT 0,
                    revealed_uids TEXT DEFAULT '[]',
                    result_json TEXT
                );
                CREATE TABLE wrong_book (
                    uid TEXT PRIMARY KEY,
                    session_id INTEGER,
                    wrong_count INTEGER DEFAULT 1,
                    first_wrong_at TEXT,
                    last_wrong_at TEXT,
                    resolved INTEGER DEFAULT 0
                );
                CREATE TABLE favorites (uid TEXT PRIMARY KEY, created_at TEXT);
                CREATE TABLE notes (uid TEXT PRIMARY KEY, text TEXT, updated_at TEXT);
                CREATE TABLE manual_fixes (uid TEXT, field TEXT, value TEXT, created_at TEXT, PRIMARY KEY(uid, field));
                """
            )
            # Use a deliberately different numeric paper_id (999) to test paper_key remapping.
            conn.execute("INSERT INTO papers(id, paper_key) VALUES(999, ?)", (paper_key,))
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, current_uid, elapsed_sec) "
                "VALUES(7, 999, 'full', '2025-10-01T10:00:00', '2025-10-01T10:15:00', ?, ?, 320)",
                (json.dumps({uid: "B"}), uid),
            )
            conn.execute(
                "INSERT INTO wrong_book(uid, session_id, wrong_count, first_wrong_at, last_wrong_at, resolved) "
                "VALUES(?, 7, 2, '2025-10-01T10:05:00', '2025-10-01T10:15:00', 0)",
                (uid,),
            )
            conn.execute("INSERT INTO favorites(uid, created_at) VALUES(?, '2025-10-01T10:06:00')", (uid,))
            conn.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, '旧版笔记', '2025-10-01T10:07:00')", (uid,))
            conn.execute(
                "INSERT INTO manual_fixes(uid, field, value, created_at) VALUES(?, 'answer', '\"C\"', '2025-10-01T10:08:00')",
                (uid,),
            )
            conn.commit()

        before_hash = file_sha256(legacy_db)
        res = db_merge.merge_sqlite_db(legacy_db, target_db, merge=True, create_backup=False)
        after_hash = file_sha256(legacy_db)

        self.assertEqual(before_hash, after_hash, "Source DB must never be modified")
        self.assertEqual(res["imported"]["sessions"], 1)
        self.assertEqual(res["imported"]["wrong_book"], 1)
        self.assertEqual(res["imported"]["favorites"], 1)
        self.assertEqual(res["imported"]["notes"], 1)
        self.assertEqual(res["imported"]["manual_fixes"], 1)
        self.assertEqual(sum(res["skipped"].values()), 0)

        with closing(db_merge._connect_target(target_db)) as conn:
            s = conn.execute("SELECT * FROM sessions").fetchone()
            self.assertIsNotNone(s)
            self.assertEqual(json.loads(s["answers_json"]), {uid: "B"})
            self.assertEqual(s["elapsed_sec"], 320)
            self.assertEqual(conn.execute("SELECT text FROM notes WHERE uid=?", (uid,)).fetchone()[0], "旧版笔记")
            self.assertEqual(conn.execute("SELECT answer, manual_locked FROM questions WHERE uid=?", (uid,)).fetchone()[:], ("C", 1))

    def test_wal_recovery_without_touching_source_dir(self):
        target_db = self.tmp / "target" / "data" / "cet6.db"
        pid, _paper_key, uid = create_mini_seed_db(target_db)

        src_db = self.tmp / "wal_src" / "data" / "cet6.db"
        create_mini_seed_db(src_db)

        # Keep an open reader so a WAL write stays uncheckpointed inside cet6.db-wal.
        reader = sqlite3.connect(src_db)
        reader.execute("PRAGMA journal_mode=WAL")
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM papers").fetchall()

        writer = sqlite3.connect(src_db)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, 'WAL未落盘笔记', '2026-01-02T12:00:00')", (uid,))
        writer.commit()
        writer.close()

        wal_file = Path(f"{src_db}-wal")
        self.assertTrue(wal_file.is_file() and wal_file.stat().st_size > 0, "Expected active WAL frames")
        before_files = sorted(p.name for p in src_db.parent.iterdir())
        before_db_hash = file_sha256(src_db)

        try:
            res = db_merge.merge_sqlite_db(src_db, target_db, merge=True, create_backup=False)
            self.assertEqual(before_db_hash, file_sha256(src_db))
            self.assertEqual(before_files, sorted(p.name for p in src_db.parent.iterdir()))
        finally:
            reader.close()

        self.assertEqual(res["imported"]["notes"], 1)
        with closing(db_merge._connect_target(target_db)) as conn:
            self.assertEqual(conn.execute("SELECT text FROM notes WHERE uid=?", (uid,)).fetchone()[0], "WAL未落盘笔记")

    def test_self_import_and_corrupt_db_rejected(self):
        target_db = self.tmp / "target" / "data" / "cet6.db"
        create_mini_seed_db(target_db)

        with self.assertRaises(ValueError):
            db_merge.merge_sqlite_db(target_db, target_db)

        not_sqlite = self.tmp / "fake.db"
        not_sqlite.write_bytes(b"not a sqlite database file")
        with self.assertRaises(ValueError):
            db_merge.merge_sqlite_db(not_sqlite, target_db)

        unrelated = self.tmp / "unrelated.db"
        with closing(sqlite3.connect(unrelated)) as conn:
            conn.execute("CREATE TABLE foo (id INTEGER PRIMARY KEY)")
            conn.commit()
        with self.assertRaises(ValueError):
            db_merge.merge_sqlite_db(unrelated, target_db)

    def test_byo_pack_reading3_mark_media_and_orphan_skipping(self):
        target_home = self.tmp / "new_ver"
        target_db = target_home / "data" / "cet6.db"
        pid, _paper_key, valid_uid = create_mini_seed_db(target_db)

        # Pre-populate a local session id=1 on target to verify wrong_book.session_id doesn't mis-link to it.
        with closing(db_merge._connect_target(target_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, session_key) "
                "VALUES(1, ?, 'full', '2026-01-01T08:00:00', '2026-01-01T08:10:00', '{}', ?)",
                (pid, str(uuid.uuid4())),
            )
            conn.commit()

        src_home = self.tmp / "old_ver"
        src_db = src_home / "data" / "cet6.db"
        create_mini_seed_db(src_db)

        # Add a BYO IELTS pack + reading3 text mark + media file + orphan rows to source DB.
        byo_key = "ielts-custom-demo"
        byo_uid = f"{byo_key}:reading3:1"
        media_src = src_home / "resources" / "packs" / byo_key / "audio.mp3"
        media_src.parent.mkdir(parents=True, exist_ok=True)
        media_src.write_bytes(b"FAKE-MP3-BYTES")

        mark_id = str(uuid.uuid4())
        with closing(db_merge._connect_target(src_db)) as conn:
            conn.execute(
                "INSERT INTO papers(paper_key, year, month, set_no, exam_type, title, audio_path) "
                "VALUES(?, 2026, 1, 1, 'ielts', 'IELTS Custom', ?)",
                (byo_key, f"packs/{byo_key}/audio.mp3"),
            )
            byo_pid = conn.execute("SELECT id FROM papers WHERE paper_key=?", (byo_key,)).fetchone()[0]
            conn.execute(
                "INSERT INTO section_materials(paper_id, section, group_key, directions, content_json) "
                "VALUES(?, 'reading3', 'p1', 'Passage 3', ?)",
                (byo_pid, json.dumps({"passage": "Hello IELTS reading3 passage."})),
            )
            conn.execute(
                "INSERT INTO questions(uid, paper_id, paper_key, section, q_no, q_index, qtype, stem, options_json, answer) "
                "VALUES(?, ?, ?, 'reading3', 1, 0, 'mcq', 'IELTS Q1', '[\"A\",\"B\"]', 'A')",
                (byo_uid, byo_pid, byo_key),
            )
            conn.execute(
                "INSERT INTO text_marks(id, paper_key, section, passage_index, start_offset, end_offset, text, created_at) "
                "VALUES(?, ?, 'reading3', 0, 0, 5, 'Hello', '2026-01-05T10:00:00')",
                (mark_id, byo_key),
            )
            # Dangling wrong_book.session_id=1 (no session 1 in source DB) on valid_uid must become NULL, NOT link to target's session 1!
            conn.execute(
                "INSERT INTO wrong_book(uid, session_id, wrong_count, first_wrong_at, last_wrong_at, resolved, updated_at) "
                "VALUES(?, 1, 2, '2026-01-05T10:00:00', '2026-01-05T10:01:00', 0, '2026-01-05T10:01:00')",
                (valid_uid,),
            )
            # Orphan rows referencing a deleted paper/question must be skipped cleanly without aborting.
            conn.execute(
                "INSERT INTO notes(uid, text, updated_at) VALUES('ielts-deleted:reading1:99', 'orphan', '2026-01-05T10:00:00')"
            )
            conn.execute(
                "INSERT INTO favorites(uid, created_at) VALUES('ielts-deleted:reading1:99', '2026-01-05T10:00:00')"
            )
            conn.commit()

        res = db_merge.merge_sqlite_db(
            src_db,
            target_db,
            merge=True,
            create_backup=True,
            source_resource_root=src_home / "resources",
            target_resource_root=target_home / "resources",
        )
        self.assertEqual(res["imported"]["byo_packs"], 1)
        self.assertEqual(res["imported"]["text_marks"], 1)
        self.assertEqual(res["imported"]["wrong_book"], 1)
        self.assertEqual(res["skipped"]["notes"], 1)
        self.assertEqual(res["skipped"]["favorites"], 1)
        self.assertEqual(res["media_copied"], 1)
        self.assertTrue((target_home / "resources" / "packs" / byo_key / "audio.mp3").is_file())
        self.assertIsNotNone(res["backup_file"])
        self.assertTrue(Path(res["backup_file"]).is_file())

        with closing(db_merge._connect_target(target_db)) as conn:
            wb = conn.execute("SELECT session_id, wrong_count FROM wrong_book WHERE uid=?", (valid_uid,)).fetchone()
            self.assertIsNone(wb["session_id"], "Unmapped source session_id must not bind to an unrelated local session")
            self.assertEqual(wb["wrong_count"], 2)
            self.assertIsNotNone(conn.execute("SELECT 1 FROM papers WHERE paper_key=?", (byo_key,)).fetchone())
            self.assertIsNotNone(conn.execute("SELECT 1 FROM text_marks WHERE id=?", (mark_id,)).fetchone())

    def test_startup_auto_merge_sibling_wrapper_settings_and_anti_zombie(self):
        # Simulate Windows Explorer Extract-All wrapper layout:
        # <downloads>/CET-Practice-v1.6.0-Windows-x64/CET-Practice/data/cet6.db
        # <downloads>/CET-Practice-v1.6.1-Windows-x64/CET-Practice/data/cet6.db (fresh!)
        downloads = self.tmp / "Downloads"
        old_home = downloads / "CET-Practice-v1.6.0-Windows-x64" / "CET-Practice"
        old_db = old_home / "data" / "cet6.db"
        old_pid, _paper_key, uid = create_mini_seed_db(old_db)
        (old_home / "CET-Practice.exe").write_bytes(b"stub")

        # Put an audio file inside old_home/resources and a PDF dir in old settings.json.
        old_audio = old_home / "resources" / "2025-06" / "sample.m4a"
        old_audio.parent.mkdir(parents=True, exist_ok=True)
        old_audio.write_bytes(b"audio")
        pdf_dir = self.tmp / "my_pdfs"
        pdf_dir.mkdir(parents=True, exist_ok=True)
        (old_home / "settings.json").write_text(
            json.dumps({"pdf_resource_directory": str(pdf_dir)}, ensure_ascii=False),
            encoding="utf-8",
        )

        # Also create an empty staging dir that must be ignored.
        staging_db = downloads / ".cet-update-abc" / "data" / "cet6.db"
        create_mini_seed_db(staging_db)

        s_key = str(uuid.uuid4())
        with closing(db_merge._connect_target(old_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, session_key) "
                "VALUES(1, ?, 'full', '2026-02-01T09:00:00', '2026-02-01T09:30:00', ?, ?)",
                (old_pid, json.dumps({uid: "A"}), s_key),
            )
            conn.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, '旧目录笔记', '2026-02-01T09:31:00')", (uid,))
            conn.commit()

        new_home = downloads / "CET-Practice-v1.6.1-Windows-x64" / "CET-Practice"
        new_db = new_home / "data" / "cet6.db"
        create_mini_seed_db(new_db)
        self._activate_target(new_home, new_db)

        # Test isolation guard: when CET_AUTO_MERGE != '1', nothing happens and registry is untouched.
        os.environ["CET_AUTO_MERGE"] = "0"
        self.assertIsNone(db_merge.run_startup_auto_merge(new_db))
        self.assertFalse(self.registry_path.exists())

        # Enable auto-merge and run startup auto-merge on fresh target.
        os.environ["CET_AUTO_MERGE"] = "1"
        notice = db_merge.run_startup_auto_merge(new_db)
        self.assertIsNotNone(notice)
        self.assertEqual(notice["totals"]["sessions"], 1)
        self.assertEqual(notice["totals"]["notes"], 1)
        self.assertIn("resource_directory", notice["settings_migrated"])
        self.assertIn("pdf_resource_directory", notice["settings_migrated"])
        self.assertTrue(self.registry_path.is_file())

        # Live runtime paths and target settings.json should reflect carried-over paths.
        self.assertEqual(common.get_root().resolve(), (old_home / "resources").resolve())
        self.assertEqual(common.get_pdf_root().resolve(), pdf_dir.resolve())
        saved_settings = json.loads((new_home / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(saved_settings["resource_directory"]).resolve(), (old_home / "resources").resolve())
        self.assertEqual(Path(saved_settings["pdf_resource_directory"]).resolve(), pdf_dir.resolve())

        # Verify notice HTTP endpoints.
        st, body = request("GET", "/api/backup/auto-merge/status")
        self.assertEqual(st, 200)
        self.assertEqual(body["notice"]["id"], notice["id"])
        st, _ = request("POST", "/api/backup/auto-merge/dismiss")
        self.assertEqual(st, 200)
        st, body = request("GET", "/api/backup/auto-merge/status")
        self.assertEqual(st, 200)
        self.assertIsNone(body["notice"])

        # Anti-zombie test: delete all sessions in new_db, move old folder to a different sibling name,
        # even reset auto_merge_initial_done, and verify deleted records are NOT resurrected!
        with closing(db_merge._connect_target(new_db)) as conn:
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM notes")
            conn.execute("DELETE FROM meta WHERE key='auto_merge_initial_done'")
            conn.commit()

        moved_old = downloads / "CET-Practice-Archive" / "CET-Practice"
        moved_old.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_home), str(moved_old))

        res_again = db_merge.run_startup_auto_merge(new_db)
        self.assertIsNone(res_again)
        with closing(db_merge._connect_target(new_db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_registry_discovery_across_unrelated_folders_and_ordering(self):
        # Two older versions in totally unrelated directories registered in known-installs.json.
        v1_home = self.tmp / "drive_d" / "old_v1"
        v1_db = v1_home / "data" / "cet6.db"
        _pid1, _pk1, uid = create_mini_seed_db(v1_db)
        with closing(db_merge._connect_target(v1_db)) as conn:
            conn.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, '更早的笔记', '2026-01-01T10:00:00')", (uid,))
            conn.commit()
        db_merge.register_current_install(v1_db, v1_home, v1_home, v1_home / "settings.json", registry_path=self.registry_path)

        v2_home = self.tmp / "drive_e" / "newer_v2"
        v2_db = v2_home / "data" / "cet6.db"
        create_mini_seed_db(v2_db)
        with closing(db_merge._connect_target(v2_db)) as conn:
            conn.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, '更新的笔记', '2026-03-01T10:00:00')", (uid,))
            conn.commit()
        db_merge.register_current_install(v2_db, v2_home, v2_home, v2_home / "settings.json", registry_path=self.registry_path)

        v3_home = self.tmp / "drive_f" / "fresh_v3"
        v3_db = v3_home / "data" / "cet6.db"
        create_mini_seed_db(v3_db)
        self._activate_target(v3_home, v3_db)
        os.environ["CET_AUTO_MERGE"] = "1"

        notice = db_merge.run_startup_auto_merge(v3_db)
        self.assertIsNotNone(notice)
        self.assertEqual(len(notice["sources"]), 2)
        with closing(db_merge._connect_target(v3_db)) as conn:
            self.assertEqual(conn.execute("SELECT text FROM notes WHERE uid=?", (uid,)).fetchone()[0], "更新的笔记")

    def test_with_audio_target_does_not_overwrite_own_resources(self):
        old_home = self.tmp / "apps" / "CET-Old"
        old_db = old_home / "data" / "cet6.db"
        create_mini_seed_db(old_db)
        (old_home / "resources" / "a.m4a").parent.mkdir(parents=True, exist_ok=True)
        (old_home / "resources" / "a.m4a").write_bytes(b"old")

        new_home = self.tmp / "apps" / "CET-New"
        new_db = new_home / "data" / "cet6.db"
        create_mini_seed_db(new_db)
        (new_home / "resources" / "b.m4a").parent.mkdir(parents=True, exist_ok=True)
        (new_home / "resources" / "b.m4a").write_bytes(b"new")
        self._activate_target(new_home, new_db)
        common.set_runtime_paths(root=new_home / "resources", audio_edition="WithAudio")

        migrated = db_merge.carry_over_settings(old_home, old_home / "settings.json", new_home, new_home / "settings.json")
        self.assertEqual(migrated, [])
        self.assertEqual(common.get_root().resolve(), (new_home / "resources").resolve())

    def test_http_import_db_and_discover_merge_routes(self):
        target_home = self.tmp / "http_new"
        target_db = target_home / "data" / "cet6.db"
        pid, _pk, uid = create_mini_seed_db(target_db)
        self._activate_target(target_home, target_db)

        # Put a local session and manual_fix on target to test merge=false state_revision bump & retained_manual_fixes.
        with closing(db_merge._connect_target(target_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, state_revision, session_key) "
                "VALUES(1, ?, 'full', '2026-01-01T08:00:00', '2026-01-01T08:00:00', '{}', 4, ?)",
                (pid, str(uuid.uuid4())),
            )
            conn.execute(
                "INSERT INTO manual_fixes(uid, field, value, created_at) VALUES(?, 'answer', '\"D\"', '2026-05-01T00:00:00')",
                (uid,),
            )
            conn.commit()

        # Bad extension rejected.
        bad_body, bad_headers = build_multipart("file", "notes.txt", b"hello")
        st, _ = request("POST", "/api/backup/import-db?merge=true", raw_body=bad_body, headers=bad_headers)
        self.assertEqual(st, 400)

        # Create uploadable SQLite DB.
        upload_db = self.tmp / "upload_src" / "data" / "cet6.db"
        u_pid, _u_pk, _u_uid = create_mini_seed_db(upload_db)
        with closing(db_merge._connect_target(upload_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, state_revision, session_key) "
                "VALUES(1, ?, 'full', '2026-02-01T08:00:00', '2026-02-01T08:00:00', ?, 1, ?)",
                (u_pid, json.dumps({uid: "C"}), str(uuid.uuid4())),
            )
            conn.execute("INSERT INTO favorites(uid, created_at) VALUES(?, '2026-02-01T08:00:00')", (uid,))
            conn.commit()

        # Upload in merge mode.
        mp_body, mp_headers = build_multipart("file", "cet6.db", upload_db.read_bytes())
        st, body = request("POST", "/api/backup/import-db?merge=true", raw_body=mp_body, headers=mp_headers)
        self.assertEqual(st, 200)
        self.assertEqual(body["imported"]["sessions"], 1)
        self.assertEqual(body["imported"]["favorites"], 1)
        self.assertTrue(body["backup_file"].startswith("before-db-import-"))
        self.assertTrue((target_db.parent / "backups" / body["backup_file"]).is_file())

        # Upload in replace mode: session id=1 state_revision must bump past previous (4 -> 5), and local manual_fix retained.
        st, body = request("POST", "/api/backup/import-db?merge=false", raw_body=mp_body, headers=mp_headers)
        self.assertEqual(st, 200)
        self.assertEqual(body["retained_manual_fixes"], 1)
        with closing(db_merge._connect_target(target_db)) as conn:
            self.assertEqual(conn.execute("SELECT state_revision FROM sessions WHERE id=1").fetchone()[0], 5)

        # Register upload_src so /api/backup/discover finds it, and verify allowlist rejects arbitrary paths.
        db_merge.register_current_install(
            upload_db, upload_db.parent.parent, upload_db.parent.parent, upload_db.parent.parent / "settings.json",
            registry_path=self.registry_path,
        )
        st, disc = request("GET", "/api/backup/discover")
        self.assertEqual(st, 200)
        self.assertEqual(len(disc["installs"]), 1)
        self.assertEqual(Path(disc["installs"][0]["db_path"]).resolve(), upload_db.resolve())

        st, _ = request("POST", "/api/backup/discover/merge", json_body={"db_path": str(self.tmp / "not-discovered.db")})
        self.assertEqual(st, 404)

        st, merged = request("POST", "/api/backup/discover/merge?merge=true", json_body={"db_path": str(upload_db)})
        self.assertEqual(st, 200)
        self.assertTrue(merged["ok"])

        # CSRF / Origin / custom-header guard checks.
        st, _ = request("POST", "/api/backup/import-db?merge=true", raw_body=mp_body, headers=mp_headers, include_custom_header=False)
        self.assertEqual(st, 403)
        st, _ = request("POST", "/api/backup/discover/merge?merge=true", json_body={"db_path": str(upload_db)}, headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, _ = request("POST", "/api/backup/auto-merge/dismiss", include_custom_header=False)
        self.assertEqual(st, 403)

    def test_same_session_key_newer_and_submitted_wins_and_is_idempotent(self):
        v15_home = self.tmp / "chain" / "CET-Practice-v1.5"
        v15_db = v15_home / "data" / "cet6.db"
        pid15, paper_key, uid = create_mini_seed_db(v15_db)
        (v15_home / "CET-Practice.exe").write_bytes(b"stub")

        v16_home = self.tmp / "chain" / "CET-Practice-v1.6"
        v16_db = v16_home / "data" / "cet6.db"
        pid16, _pk16, _uid16 = create_mini_seed_db(v16_db)
        (v16_home / "CET-Practice.exe").write_bytes(b"stub")

        shared_key = str(uuid.uuid4())
        # Get exact full paper scope so result_json validates cleanly.
        with closing(db_merge._connect_target(v16_db)) as conn:
            scope = [r[0] for r in conn.execute("SELECT uid FROM questions WHERE paper_id=? ORDER BY id", (pid16,)).fetchall()]
            detail = {}
            for q_uid in scope:
                if q_uid == uid:
                    detail[q_uid] = {"kind": "objective", "verdict": "correct"}
                else:
                    detail[q_uid] = {"kind": "objective", "verdict": "unanswered"}
            result_payload = {
                "correct": 1,
                "wrong": 0,
                "unanswered": len(scope) - 1,
                "no_key": 0,
                "accuracy": 1.0,
                "detail": detail,
                "per_section": {"listening": {"correct": 1, "wrong": 0, "unanswered": len(scope) - 1, "no_key": 0, "revealed": 0}},
            }

        # v1.5 has stale unsubmitted progress for shared_key.
        with closing(db_merge._connect_target(v15_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, elapsed_sec, revealed_uids, session_key) "
                "VALUES(1, ?, 'full', '2026-01-01T10:00:00', '2026-01-01T10:05:00', ?, 60, ?, ?)",
                (pid15, json.dumps({uid: "B"}), json.dumps([uid]), shared_key),
            )
            conn.commit()

        # v1.6 has newer submitted progress for the SAME shared_key.
        with closing(db_merge._connect_target(v16_db)) as conn:
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, submitted_at, answers_json, elapsed_sec, revealed_uids, result_json, session_key) "
                "VALUES(1, ?, 'full', '2026-01-01T10:00:00', '2026-03-01T10:20:00', '2026-03-01T10:25:00', ?, 900, '[]', ?, ?)",
                (pid16, json.dumps({uid: "A"}), json.dumps(result_payload), shared_key),
            )
            conn.commit()

        v17_home = self.tmp / "chain" / "CET-Practice-v1.7"
        v17_db = v17_home / "data" / "cet6.db"
        create_mini_seed_db(v17_db)
        self._activate_target(v17_home, v17_db)
        os.environ["CET_AUTO_MERGE"] = "1"

        notice = db_merge.run_startup_auto_merge(v17_db)
        self.assertIsNotNone(notice)
        with closing(db_merge._connect_target(v17_db)) as conn:
            rows = conn.execute("SELECT * FROM sessions WHERE session_key=?", (shared_key,)).fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["submitted_at"], "2026-03-01T10:25:00", "Newer submitted session must win over older in-progress")
            self.assertEqual(json.loads(row["answers_json"]), {uid: "A"})
            self.assertIn(uid, json.loads(row["revealed_uids"]), "revealed_uids from older copy should be unioned")

        # Re-merging stale v1.5 must NOT regress submitted session, and re-merging identical v1.6 must be idempotent.
        res_old = db_merge.merge_sqlite_db(v15_db, v17_db, merge=True, create_backup=False)
        self.assertEqual(res_old["imported"]["sessions"], 0)
        res_same = db_merge.merge_sqlite_db(v16_db, v17_db, merge=True, create_backup=False)
        self.assertEqual(res_same["imported"]["sessions"], 0)

    def test_byo_media_does_not_poison_noaudio_settings_carryover_and_sanitizes_svg(self):
        old_home = self.tmp / "apps2" / "CET-Practice-v1.6"
        old_db = old_home / "data" / "cet6.db"
        create_mini_seed_db(old_db)
        (old_home / "CET-Practice.exe").write_bytes(b"stub")
        # Old install has real CET audio AND a BYO pack with media + unsafe SVG.
        cet_audio = old_home / "resources" / "2025-06" / "audio.m4a"
        cet_audio.parent.mkdir(parents=True, exist_ok=True)
        cet_audio.write_bytes(b"cet-audio")
        byo_key = "ielts-svg-guard"
        byo_media = old_home / "resources" / "packs" / byo_key / "clip.mp3"
        byo_media.parent.mkdir(parents=True, exist_ok=True)
        byo_media.write_bytes(b"byo-audio")
        with closing(db_merge._connect_target(old_db)) as conn:
            conn.execute(
                "INSERT INTO papers(paper_key, year, month, set_no, exam_type, title, audio_path) VALUES(?, 2026, 1, 1, 'ielts', 'IELTS Guard', ?)",
                (byo_key, f"packs/{byo_key}/clip.mp3"),
            )
            pid = conn.execute("SELECT id FROM papers WHERE paper_key=?", (byo_key,)).fetchone()[0]
            conn.execute(
                "INSERT INTO section_materials(paper_id, section, group_key, content_json) VALUES(?, 'listening', 'g1', ?)",
                (pid, json.dumps({"diagram_svg": "<svg><script>alert(1)</script></svg>", "diagram_url": "https://evil.example/x.png"})),
            )
            conn.execute(
                "INSERT INTO questions(uid, paper_id, paper_key, section, q_no, q_index, qtype, stem, options_json, answer) "
                "VALUES(?, ?, ?, 'listening', 1, 0, 'mcq', 'Q1', '[\"A\",\"B\"]', 'A')",
                (f"{byo_key}:listening:1", pid, byo_key),
            )
            conn.commit()

        new_home = self.tmp / "apps2" / "CET-Practice-v1.7-NoAudio"
        new_db = new_home / "data" / "cet6.db"
        create_mini_seed_db(new_db)
        self._activate_target(new_home, new_db)
        os.environ["CET_AUTO_MERGE"] = "1"

        notice = db_merge.run_startup_auto_merge(new_db)
        self.assertIsNotNone(notice)
        self.assertIn("resource_directory", notice["settings_migrated"], "BYO media must not poison bundled-audio detection")
        self.assertEqual(common.get_audio_edition(), "WithAudio")
        self.assertEqual(common.get_root().resolve(), (old_home / "resources").resolve())

        with closing(db_merge._connect_target(new_db)) as conn:
            mat_json = json.loads(
                conn.execute(
                    "SELECT sm.content_json FROM section_materials sm JOIN papers p ON p.id=sm.paper_id WHERE p.paper_key=?",
                    (byo_key,),
                ).fetchone()[0]
            )
            self.assertNotIn("diagram_svg", mat_json, "Unsafe SVG script payload must be stripped")
            self.assertNotIn("diagram_url", mat_json, "External diagram_url must be stripped")

    def test_security_guards_unc_settings_and_virtual_table_rejected(self):
        target_home = self.tmp / "sec_new"
        target_db = target_home / "data" / "cet6.db"
        create_mini_seed_db(target_db)
        self._activate_target(target_home, target_db)

        # UNC path in source settings.json must be rejected.
        old_home = self.tmp / "sec_old"
        old_home.mkdir(parents=True, exist_ok=True)
        (old_home / "settings.json").write_text(
            json.dumps({"resource_directory": r"\\evil-host\share\audio", "pdf_resource_directory": r"\\evil-host\share\pdf"}),
            encoding="utf-8",
        )
        migrated = db_merge.carry_over_settings(old_home, old_home / "settings.json", target_home, target_home / "settings.json")
        self.assertEqual(migrated, [])

        # SQLite DB with a VIRTUAL TABLE masquerading as sessions must be rejected.
        vtab_db = self.tmp / "vtab.db"
        with closing(sqlite3.connect(vtab_db)) as conn:
            conn.execute("CREATE TABLE papers (id INTEGER PRIMARY KEY, paper_key TEXT)")
            conn.execute("CREATE VIRTUAL TABLE sessions USING fts5(paper_id)")
            conn.commit()
        with self.assertRaises(ValueError):
            db_merge.merge_sqlite_db(vtab_db, target_db)

    def test_already_merged_tracks_content_hash_and_legacy_audio_pos_idempotent(self):
        old_home = self.tmp / "hash_track" / "CET-Practice-v1.6"
        old_db = old_home / "data" / "cet6.db"
        pid, _pk, uid = create_mini_seed_db(old_db)
        (old_home / "CET-Practice.exe").write_bytes(b"stub")
        with closing(db_merge._connect_target(old_db)) as conn:
            # Legacy session with NULL session_key and integer audio_pos=0.
            conn.execute(
                "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, answers_json, audio_pos, session_key) "
                "VALUES(1, ?, 'full', '2026-01-01T10:00:00', '2026-01-01T10:05:00', ?, 0, NULL)",
                (pid, json.dumps({uid: "A"})),
            )
            conn.commit()

        new_home = self.tmp / "hash_track" / "CET-Practice-v1.7"
        new_db = new_home / "data" / "cet6.db"
        create_mini_seed_db(new_db)
        self._activate_target(new_home, new_db)
        os.environ["CET_AUTO_MERGE"] = "1"

        db_merge.run_startup_auto_merge(new_db)
        # Re-importing the exact same legacy session (audio_pos 0 vs 0.0) must be idempotent.
        again = db_merge.merge_sqlite_db(old_db, new_db, merge=True, create_backup=False)
        self.assertEqual(again["imported"]["sessions"], 0)

        # Immediately after merge, already_merged is True.
        cands = db_merge.discover_candidate_dbs(new_db, new_home, new_home, registry_path=self.registry_path)
        self.assertEqual(len(cands), 1)
        self.assertTrue(cands[0]["already_merged"])

        # After user adds a new note in old_db, content_hash changes so already_merged becomes False.
        with closing(db_merge._connect_target(old_db)) as conn:
            conn.execute("INSERT INTO notes(uid, text, updated_at) VALUES(?, '后来新增的笔记', '2026-04-01T10:00:00')", (uid,))
            conn.commit()
        cands2 = db_merge.discover_candidate_dbs(new_db, new_home, new_home, registry_path=self.registry_path)
        self.assertEqual(len(cands2), 1)
        self.assertFalse(cands2[0]["already_merged"])


if __name__ == "__main__":
    unittest.main()
