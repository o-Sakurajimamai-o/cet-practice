"""Offline regression coverage for both legacy and on-demand audio installs."""
import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from test_auto_merge import app_main, db, request
from app import listening
from app.routers.updates import _release


class Listening(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()  # Match production roots even when /var aliases /private/var.
        self.external = self.root / "custom"
        for obj, attr, value in [
            (db, "DB_PATH", self.root / "data" / "test.db"),
            (app_main, "PROJECT", self.root),
            (app_main, "ROOT", self.external),
            (app_main, "AUDIO_EDITION", "NoAudio"),
            (listening, "downloads", listening.Downloads()),
        ]:
            self.enterContext(patch.object(obj, attr, value))
        db.init_db()
        self.data = b"this represents audio"
        self.key = hashlib.sha256(self.data).hexdigest()
        self.rel = "cet4/example.m4a"
        self.enterContext(patch.dict(listening.CATALOG, {self.rel: dict(
            offset=23, size=len(self.data), sha256=self.key)}, clear=True))
        self.enterContext(patch.dict(listening.BY_ID, {self.key: self.rel}, clear=True))
        conn = db.connect()
        try:
            for n in (1, 3):
                conn.execute("INSERT INTO papers(paper_key,exam_type,year,month,set_no,has_listening,audio_path)"
                             " VALUES(?, 'cet4', 2026,6,?,1,?)", (f"cet4-2026-06-{n}", n, self.rel))
            conn.commit()
        finally:
            conn.close()

    def status(self):
        status, items = request("GET", "/api/listening")
        self.assertEqual(status, 200)
        self.assertEqual(len(items), 1)
        return items[0]

    def action(self, action):
        result = request("POST", "/api/listening", json_body=dict(ids=[self.key]*2, action=action))
        self.assertEqual(result[0], 200, result)
        for _ in range(300):
            if not listening.downloads.running:
                return
            time.sleep(.01)
        self.fail("worker stuck")

    def reply(self, start, end):
        body = self.data[start-23:]
        stream = BytesIO(body)
        stream.status = 206
        stream.url = "https://github.com/test"
        stream.headers = {"Content-Range": f"bytes {start}-{end}/{listening.ARCHIVE_SIZE}",
                          "Content-Length": str(len(body))}
        return stream

    def test_shared_range_and_resume(self):
        self.assertFalse(self.status()["ready"])
        dest = listening.managed(self.rel)
        dest.parent.mkdir()
        dest.with_suffix(".part").write_bytes(self.data[:5])
        with patch.object(listening, "_request", side_effect=self.reply) as remote:
            self.action("download")
            self.action("download")
            remote.assert_called_once_with(28, 22 + len(self.data))
        self.assertTrue(self.status()["managed"])
        self.assertEqual(len(self.status()["papers"]), 2)
        for n in (1, 3):
            status, data = request("GET", "/api/audio/cet4-2026-06-" + str(n), headers={"Range": "bytes=0-3"})
            self.assertEqual((status, data), (206, "this"))
        self.action("remove")
        self.assertFalse(dest.exists())
        self.assertFalse(self.status()["ready"])

    def test_legacy_files_never_downloaded_or_removed(self):
        for root in (self.external, self.root / "resources"):
            file = root / self.rel
            file.parent.mkdir(parents=True)
            file.write_bytes(self.data)
            with patch.object(listening, "_request") as remote:
                self.action("download")
                remote.assert_not_called()
                self.assertTrue(self.status()["ready"])
                self.assertFalse(self.status()["managed"])
                self.action("remove")
            self.assertEqual(file.read_bytes(), self.data)
            file.unlink()

    def test_ignore_empty_and_refuse_wrong_range_or_digest(self):
        bad = self.reply(23, 22 + len(self.data))
        bad.status = 200
        with patch.object(listening, "_request", return_value=bad):
            self.action("download")
        self.assertEqual(self.status()["job"]["state"], "error")
        self.assertFalse(listening.managed(self.rel).exists())
        self.data = b"x" * len(self.data)
        with patch.object(listening, "_request", side_effect=self.reply):
            self.action("download")
        self.assertIn("校验", self.status()["job"]["error"])
        self.assertFalse(self.status()["ready"])
        self.assertEqual(self.status()["partial"], 0)

    def test_rate_limit_stops_batch(self):
        from urllib.error import HTTPError
        extra = "a" * 64
        listening.BY_ID[extra] = self.rel
        with patch.object(listening, "_request", side_effect=HTTPError(
                "https://github.com", 429, "slow down", {}, None)) as req:
            listening.downloads.enqueue([self.key, extra])
            for _ in range(100):
                if not listening.downloads.running:
                    break
                time.sleep(.01)
            self.assertEqual(req.call_count, 1)
            self.assertNotIn(extra, listening.downloads.status())
            self.assertIn("限制", listening.downloads.status()[self.key]["error"])

    def test_abort_and_retry(self):
        received = []
        with patch.object(listening, "_request", side_effect=self.reply):
            listening.fetch(self.rel, received.append, lambda: True)
            self.assertFalse(self.status()["ready"])
            self.action("download")
            self.assertTrue(self.status()["ready"])

    def test_guard_and_id_allowlist(self):
        for key, header, code in [(self.key, False, 403), ("../bad", True, 400)]:
            status, _ = request("POST", "/api/listening", json_body={"ids":[key], "action":"download"},
                                include_custom_header=header)
            self.assertEqual(status, code)
        self.assertEqual(request("POST", "/api/listening", headers={"Origin":"https://external.invalid"},
                                 json_body=dict(ids=[self.key], action="remove"))[0], 403)

    def test_recover_previous_mac_app_without_removing_original(self):
        path = self.root / ".cet-update-test/previous.app/Contents/Resources/resources" / self.rel
        path.parent.mkdir(parents=True)
        path.write_bytes(self.data)
        listening.recover_mac_audio(self.root)
        self.assertTrue(self.status()["ready"])
        self.assertEqual(path.read_bytes(), self.data)
        path.unlink()
        self.assertEqual(listening.locate(self.rel).read_bytes(), self.data)

    def test_mac_user_removal_survives_restart(self):
        path = self.root / ".cet-update-test/previous.app/Contents/Resources/resources" / self.rel
        path.parent.mkdir(parents=True)
        path.write_bytes(self.data)
        listening.recover_mac_audio(self.root)
        self.assertTrue(self.status()["ready"])
        self.action("remove")
        listening.recover_mac_audio(self.root)
        self.assertFalse(self.status()["ready"])
        self.assertEqual(path.read_bytes(), self.data)

    def test_v160_staging_only_relinks_identical_official_files(self):
        current = self.root / "resources"
        live = current / self.rel
        live.parent.mkdir(parents=True)
        live.write_bytes(self.data)
        for i, tail in enumerate(("CET-Practice/resources", "previous.app/Contents/Resources/resources")):
            for n, content in enumerate((self.data, b"x" * len(self.data))):
                staged = self.root / f".cet-update-{i}-{n}" / tail / self.rel
                staged.parent.mkdir(parents=True)
                staged.write_bytes(content)
                listening.reuse_staged_audio(self.root, current, mac=bool(i))
                self.assertEqual(staged.samefile(live), n == 0)
                self.assertEqual(staged.read_bytes(), content)
                self.assertEqual(live.read_bytes(), self.data)

    def test_mount_older_download_directory(self):
        old = self.external / "data/listening"
        old.mkdir(parents=True)
        file = old / listening.managed(self.rel).name
        file.write_bytes(self.data)
        with patch.object(app_main, "ROOT", old), patch.object(listening, "_request") as remote:
            self.assertTrue(self.status()["ready"])
            self.action("download")
            remote.assert_not_called()
            self.action("remove")
            self.assertEqual(file.read_bytes(), self.data)

    def test_light_update_preferred_for_both_editions(self):
        for platform in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
            assets = [dict(name=f"CET-Practice-v99.0.0-{platform}-{e}.zip", state="uploaded",
                           digest="sha256:" + "a"*64, size=123) for e in ["WithAudio", "NoAudio"]]
            for old in ("WithAudio", "NoAudio"):
                offer = _release(dict(tag_name="v99.0.0", assets=assets), (self.root, platform), old)
                self.assertEqual(offer["name"], assets[1]["name"])


if __name__ == "__main__":
    unittest.main()
