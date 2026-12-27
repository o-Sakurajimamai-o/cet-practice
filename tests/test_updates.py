"""Offline update tests. All filesystem changes are confined to disposable fixtures."""
import hashlib
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "packaging"))
from app.routers import updates as u
from windows_update import PROGRAM, swap


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.target = (self.home, "Windows-x64")
        u._state = {"phase": "idle"}
        u._stage = None

    def test_version_and_package_selection(self):
        for tag in ["v1.5.0", "v" + u.APP_VERSION, "v99.0.0-beta", "../v99.0.0"]:
            self.assertIsNone(u._release({"tag_name": tag}, self.target, "WithAudio"))
        for key in ["prerelease", "draft"]:
            self.assertIsNone(u._release({"tag_name": "v99.0.0", key: True}, self.target, "WithAudio"))
        for system in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
            for edition in ("WithAudio", "NoAudio"):
                name = f"CET-Practice-v1.10.0-{system}-{edition}.zip"
                asset = {"name": name, "state": "uploaded", "digest": "sha256:" + "1" * 64, "size": 100}
                info = {"tag_name": "v1.10.0", "assets": [asset]}
                with patch.object(u, "APP_VERSION", "1.9.9"):
                    self.assertEqual(u._release(info, (self.home, system), edition)["name"], name)
                    self.assertNotIn("nonce", u._release(info, None, edition))
                    asset["digest"] = None
                    self.assertNotIn("nonce", u._release(info, (self.home, system), edition))

    def test_origin_restricted(self):
        req = SimpleNamespace(headers={"origin": "https://other.example", "host": "127.0.0.1:8765", "x-cet-update": "1"})
        with self.assertRaises(u.HTTPException):
            u._guard(req)
        req.headers["origin"] = "http://127.0.0.1:8765"
        u._guard(req)

    def test_download_verify_and_swap(self):
        archive = BytesIO()
        with ZipFile(archive, "w") as z:
            for name in PROGRAM:
                if name == "_internal":
                    name += "/seed/cet6.db"
                elif name == "desktop":
                    name += "/CET-Practice-App.exe"
                z.writestr("CET-Practice/" + name, "new")
            z.writestr("CET-Practice/settings.json", "default")
            z.writestr("CET-Practice/data/README.txt", "public")
        payload = archive.getvalue()
        offer = dict(tag="v9.0.0", name="test.zip", size=len(payload), sha256="0"*64)
        (self.home/"_internal").mkdir()
        (self.home/"_internal/CET-Updater.exe").write_text("worker")
        (self.home/"CET-Practice.exe").write_text("old")
        (self.home/"settings.json").write_text("custom")
        (self.home/"resources").mkdir()
        (self.home/"resources/custom.m4a").write_bytes(b"custom")
        (self.home/"data/listening").mkdir(parents=True)
        (self.home/"data/listening/old.m4a").write_bytes(b"downloaded")
        (self.home/"data/cet6.db").write_text("personal")
        with patch.object(u, "_open", side_effect=lambda *args: BytesIO(payload)):
            u._download(offer, self.target)
            self.assertEqual(u._state["phase"], "error")
            self.assertIsNone(u._stage)
            offer["sha256"] = hashlib.sha256(payload).hexdigest()
            u._download(offer, self.target)
        self.assertEqual(u._state["phase"], "ready")
        swap(self.home, u._stage)
        self.assertEqual((self.home/"CET-Practice.exe").read_text(), "new")
        self.assertEqual((u._stage/"previous/CET-Practice.exe").read_text(), "old")
        self.assertEqual((self.home/"data/cet6.db").read_text(), "personal")
        self.assertEqual((self.home/"settings.json").read_text(), "custom")
        self.assertEqual((self.home/"resources/custom.m4a").read_bytes(), b"custom")
        self.assertEqual((self.home/"data/listening/old.m4a").read_bytes(), b"downloaded")

    def test_prevent_path_escape(self):
        archive = self.home/"test.zip"
        with ZipFile(archive, "w") as z:
            z.writestr("CET-Practice/../outside.txt", "bad")
        with self.assertRaises(ValueError):
            u._extract(archive, self.home, True, "v9.0.0")
        self.assertFalse((self.home/"outside.txt").exists())

    def test_mac_rollback_if_relaunch_fails(self):
        app = self.home/"CET-Practice.app"
        app.mkdir()
        (app/"current").touch()
        stage = self.home/".cet-update-unit"
        (stage/"CET-Practice-macOS/CET-Practice.app").mkdir(parents=True)
        with patch.object(u.subprocess, "run", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                u.finish_mac_update(app, stage)
        self.assertTrue((app/"current").is_file())


if __name__ == "__main__":
    unittest.main()
