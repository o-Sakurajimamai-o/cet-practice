"""Check public releases. Installation is available only to the bundled loopback app."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import plistlib
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request as URLRequest, urlopen
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Request

from ..version import APP_VERSION

router = APIRouter(prefix="/api/updates")
REPO = "o-Sakurajimamai-o/cet-practice"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
LIMIT = 2 * 1024**3
_lock = threading.Lock()
_state = {"phase": "idle"}
_offer = None
_stage = None
_checked = 0.0


def _open(url, timeout):
    context = ssl.create_default_context()
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        import certifi
        context.load_verify_locations(certifi.where())
    req = URLRequest(url, headers={"User-Agent": "CET-Practice-Updater"})
    response = urlopen(req, timeout=timeout, context=context)
    if not response.url.startswith("https://"):
        response.close()
        raise ValueError("HTTPS required")
    return response


def _target():
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    if sys.platform == "win32" and exe.name == "CET-Practice.exe":
        home = exe.parent
        if (home / ".git").exists() or (home / "backend").exists():
            return None
        return home, "Windows-x64"
    if sys.platform == "darwin" and exe.parents[2].suffix == ".app":
        return exe.parents[2], "macOS-" + platform.machine()
    return None


def _release(info, target, edition):
    tag = info.get("tag_name", "")
    if info.get("draft") or info.get("prerelease") or not re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag):
        return None
    if tuple(map(int, tag[1:].split("."))) <= tuple(map(int, APP_VERSION.split("."))):
        return None
    offer = {"tag": tag, "size": 0}
    if target and edition in ("NoAudio", "WithAudio"):
        # The launcher now resolves installed media separately from the app edition.
        light = f"CET-Practice-{tag}-{target[1]}-NoAudio.zip"
        name = f"CET-Practice-{tag}-{target[1]}-{edition}.zip"
        for asset in sorted(info.get("assets", []), key=lambda a: a.get("name") != light):
            digest = asset.get("digest") or ""
            if (asset.get("name") in (light, name) and asset.get("state") == "uploaded"
                    and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                    and 0 < asset["size"] < LIMIT):
                offer.update(name=asset["name"], size=asset["size"], sha256=digest[7:], nonce=secrets.token_hex(24))
                break
    return offer


def _guard(request):
    host = request.headers.get("host", "")
    if (not re.fullmatch(r"(127\.0\.0\.1|localhost):[0-9]+", host)
            or request.headers.get("origin") != "http://" + host
            or request.headers.get("x-cet-update") != "1"):
        raise HTTPException(403, "请从本机应用操作")


@router.post("/check")
def check(request: Request, manual: bool = False):
    global _offer, _checked, _state
    _guard(request)
    with _lock:
        if _state["phase"] in ("downloading", "verifying", "ready", "installing"):
            return _state
        if _checked and time.monotonic() - _checked < (5 if manual else 6 * 3600):
            return _state
        try:
            with _open(LATEST, 6) as response:
                info = json.loads(response.read(1024 * 1024))
            _offer = _release(info, _target(), getattr(request.app.state, "package_edition", None))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            raise HTTPException(503, "暂时无法连接 GitHub，请稍后重试。")
        _checked = time.monotonic()
        _state = {"phase": "current"} if not _offer else {
            "phase": "available", "tag": _offer["tag"], "size": _offer["size"], "nonce": _offer.get("nonce"),
        }
        return _state


def _extract(path, stage, windows, tag):
    prefix = "CET-Practice/" if windows else "CET-Practice-macOS/"
    with ZipFile(path) as z:
        if sum(f.file_size for f in z.infolist()) > 4 * LIMIT:
            raise ValueError("Archive too large")
        for member in z.infolist():
            name = member.filename
            if (not name.startswith(prefix) and not (not windows and name.startswith("__MACOSX/"))
                    or "\\" in name or ":" in name or ".." in PureWindowsPath(name).parts):
                raise ValueError("Invalid archive path")
        if windows:
            z.extractall(stage)
            root = stage / "CET-Practice"
            for name in ("CET-Practice.exe", "英语研习室.exe", "desktop/CET-Practice-App.exe", "_internal/seed/cet6.db"):
                if not (root / name).is_file():
                    raise ValueError("Missing Windows files")
            return
    subprocess.run(["/usr/bin/ditto", "-x", "-k", str(path), str(stage)], check=True)
    app = stage / prefix / "CET-Practice.app"
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if (info["CFBundleIdentifier"] != "io.github.o-sakurajimamai-o.cetpractice"
            or info["CFBundleShortVersionString"] != tag[1:]):
        raise ValueError("Unexpected macOS application")


def _download(offer, target):
    global _stage
    home, system = target
    windows = system == "Windows-x64"
    stage = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=".cet-update-", dir=home if windows else home.parent))
        if shutil.disk_usage(stage).free < 3 * offer["size"] + 512 * 1024**2:
            raise OSError("Insufficient space")
        archive = stage / "release.zip"
        url = f"https://github.com/{REPO}/releases/download/{offer['tag']}/{offer['name']}"
        digest = hashlib.sha256()
        with _open(url, 45) as src, archive.open("xb") as dst:
            while chunk := src.read(512 * 1024):
                if dst.tell() + len(chunk) > offer["size"]:
                    raise ValueError("Unexpected download size")
                dst.write(chunk)
                digest.update(chunk)
                _state["received"] = dst.tell()
        _state["phase"] = "verifying"
        if archive.stat().st_size != offer["size"] or not hmac.compare_digest(digest.hexdigest(), offer["sha256"]):
            raise ValueError("Invalid SHA-256")
        _extract(archive, stage, windows, offer["tag"])
        archive.unlink()
        if windows:
            shutil.copyfile(home / "_internal/CET-Updater.exe", stage / "CET-Updater.exe")
        _stage = stage
        _state["phase"] = "ready"
    except Exception:
        if stage:
            shutil.rmtree(stage, ignore_errors=True)
        _state["phase"] = "error"


@router.post("/status")
def status(request: Request):
    _guard(request)
    return _state.copy()


@router.post("/download")
def download(request: Request, nonce: str):
    _guard(request)
    with _lock:
        target = _target()
        if not target or not _offer or not _offer.get("nonce") or nonce != _offer["nonce"]:
            raise HTTPException(409, "请重新检查版本")
        if _state["phase"] in ("available", "error"):
            _state.update(phase="downloading", received=0)
            threading.Thread(target=_download, args=(_offer, target), daemon=True).start()
        return _state.copy()


@router.post("/install")
def install(request: Request, nonce: str, desktop: bool = False):
    _guard(request)
    with _lock:
        if not _stage or _state["phase"] != "ready" or nonce != _state["nonce"]:
            raise HTTPException(409, "更新尚未就绪")
        home, system = _target()
        if system == "Windows-x64":
            # Run outside the files being replaced. Never accept a command, path or URL from the client.
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
            subprocess.Popen([str(_stage / "CET-Updater.exe"), "desktop" if desktop else "web"],
                             cwd=_stage, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            request.app.state.mac_update = (home, _stage)
        _state["phase"] = "installing"
        request.app.state.local_server.should_exit = True
        return {"phase": "installing"}


def finish_mac_update(home, stage):
    previous = stage / "previous.app"
    new = stage / "CET-Practice-macOS/CET-Practice.app"
    home.rename(previous)
    try:
        new.rename(home)
        subprocess.run(["/usr/bin/open", "-n", str(home)], check=True)
    except Exception:
        if home.exists():
            home.rename(new)
        previous.rename(home)
        raise
