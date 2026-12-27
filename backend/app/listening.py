"""Shared CET audio. Only read legacy directories; writes stay next to the user's DB."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import ssl
import sys
import tempfile
import threading
from http.client import HTTPException as NetworkError
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, Request, build_opener

from fastapi import HTTPException

from . import db
from .common import _safe_source_path, get_project, get_root

# v1.1.0 is already public. Its 76 M4As are ZIP_STORED, so a single exact
# byte range is the original file. Never fall back to retrieving the entire ZIP.
ARCHIVE = ("https://github.com/o-Sakurajimamai-o/cet-practice/releases/download/"
           "v1.1.0/CET-Practice-v1.1.0-Windows-x64.zip")
ARCHIVE_SIZE = 907625224
CATALOG = json.loads((Path(__file__).parent / "data/listening.json").read_text(encoding="utf-8"))
BY_ID = {item["sha256"]: rel for rel, item in CATALOG.items()}


def managed(rel: str) -> Path:
    return db.DB_PATH.parent / "listening" / (CATALOG[rel]["sha256"] + ".m4a")


def partial_size(rel: str) -> int:
    try:
        return managed(rel).with_suffix(".part").stat().st_size
    except OSError:
        return 0


def locate(rel: str | None) -> Path | None:
    if not rel:
        return None
    # Respect explicitly mounted media (also covers users' own IELTS/TOEFL packs).
    roots = [get_root()]
    if rel in CATALOG:
        default = get_project() / "resources"
        if default != roots[0]:
            roots.append(default)
    for root in roots:
        try:
            path = _safe_source_path(rel, root)
            if path.is_file() and path.stat().st_size > 0:
                return path
        except OSError:
            continue
    if rel in CATALOG:
        path = managed(rel)
        if path.is_file() and not path.is_symlink() and path.stat().st_size == CATALOG[rel]["size"]:
            return path
        # An existing download directory can also be mounted read-only in settings.
        if get_root().name == "listening":
            mounted = _safe_source_path(path.name)
            if mounted.is_file() and mounted.stat().st_size == CATALOG[rel]["size"]:
                return mounted
    return None


def reuse_staged_audio(parent: Path, current: Path, *, mac: bool) -> None:
    """Deduplicate only the v1.6 updater's verified public media, never arbitrary files.

    Windows leaves a second incoming resources tree. macOS keeps a signed rollback
    copy. Preserve both names and never change the active package or user media.
    """
    tail = "previous.app/Contents/Resources/resources" if mac else "CET-Practice/resources"
    for staged in parent.glob(".cet-update-*/" + tail):
        try:
            if staged.resolve() != staged.absolute() or current.resolve() != current.absolute():
                continue
            marker = db.DB_PATH.parent / "listening" / (staged.relative_to(parent).parts[0] + ".linked")
            if marker.exists():
                continue
            complete = True
            for rel, meta in CATALOG.items():
                old, live = staged / rel, current / rel
                if (not old.is_file() or not live.is_file() or old.samefile(live)
                        or old.resolve() != old.absolute() or live.resolve() != live.absolute()):
                    continue
                if old.stat().st_size != meta["size"] or live.stat().st_size != meta["size"]:
                    continue
                with old.open("rb") as a, live.open("rb") as b:
                    if not all(hashlib.file_digest(f, "sha256").hexdigest() == meta["sha256"] for f in (a, b)):
                        continue
                # Only replace an inactive copy after both full hashes match.
                try:
                    with tempfile.TemporaryDirectory(dir=old.parent) as work:
                        link = Path(work) / "same.m4a"
                        os.link(live, link)
                        link.replace(old)
                except OSError:
                    complete = False
            if complete:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.touch()
        except OSError:
            continue  # Read-only or cross-volume installs retain both copies.


def recover_mac_audio(app_parent: Path) -> None:
    """A v1.6 updater moves the previous signed .app aside before the first launch."""
    missing = {rel for rel in CATALOG if not locate(rel)}
    if not missing:
        return
    for bundle in app_parent.glob(".cet-update-*/previous.app/Contents/Resources/resources"):
        if not missing:
            break
        # Respect subsequent user removals even if the rollback bundle is retained.
        marker = db.DB_PATH.parent / "listening" / (bundle.parents[3].name + ".migrated")
        if marker.exists():
            continue
        complete = True
        for rel in list(missing):
            try:
                source = _safe_source_path(rel, bundle)
                if not source.is_file() or source.stat().st_size != CATALOG[rel]["size"]:
                    continue
                with source.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != CATALOG[rel]["sha256"]:
                        continue
                dest = managed(rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    continue
                # Hard links preserve the rollback copy without duplicating the media.
                try:
                    os.link(source, dest)
                except OSError:
                    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                        temp_path = Path(tmp.name)
                    try:
                        shutil.copyfile(source, temp_path)
                        temp_path.replace(dest)
                    finally:
                        temp_path.unlink(missing_ok=True)
                missing.remove(rel)
            except (OSError, HTTPException):
                complete = False
        if complete:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()


def _request(start: int, end: int):
    context = ssl.create_default_context()
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        import certifi
        context.load_verify_locations(certifi.where())
    opener = build_opener(HTTPSHandler(context=context))
    return opener.open(Request(ARCHIVE, headers={
        "Range": f"bytes={start}-{end}", "Accept-Encoding": "identity",
        "User-Agent": "CET-Practice-Listening",
    }), timeout=20)


class DownloadError(Exception):
    pass


def fetch(rel: str, progress, stopped) -> None:
    if locate(rel):
        return
    item = CATALOG[rel]
    dest = managed(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    if part.is_symlink():
        raise DownloadError("临时文件路径无效")
    size = item["size"]
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(dest.parent).free < size - have + 1024**2:
        raise DownloadError("磁盘可用空间不足")
    progress(have)
    if have < size:
        start, end = item["offset"] + have, item["offset"] + size - 1
        with _request(start, end) as response:
            if (response.status != 206 or not response.url.startswith("https://")
                    or response.headers.get("Content-Range") != f"bytes {start}-{end}/{ARCHIVE_SIZE}"
                    or response.headers.get("Content-Length") != str(size - have)):
                raise DownloadError("未获得指定的音频片段，已阻止整包下载")
            with part.open("ab") as output:
                while have < size:
                    if stopped():
                        return
                    chunk = response.read(min(128 * 1024, size - have))
                    if not chunk:
                        raise DownloadError("传输中断，可重试续传")
                    output.write(chunk)
                    have += len(chunk)
                    progress(have)
    with part.open("rb") as f:
        valid = hashlib.file_digest(f, "sha256").hexdigest() == item["sha256"]
    if not valid:
        part.unlink()
        raise DownloadError("音频校验未通过，请重试")
    if not stopped():
        if locate(rel):
            part.unlink()
        else:
            part.replace(dest)


class Downloads:
    """One bounded queue per local service, shared across pages and windows."""
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}
        self.running = False

    def enqueue(self, ids):
        if not ids or any(key not in BY_ID for key in ids):
            raise HTTPException(400, "请选择已收录的听力")
        with self.lock:
            for key in dict.fromkeys(ids):
                if key not in self.jobs or self.jobs[key]["state"] == "error":
                    if not locate(BY_ID[key]):
                        self.jobs[key] = {"state": "queued", "received": 0}
            if self.jobs and not self.running:
                self.running = True
                threading.Thread(target=self._run, daemon=True).start()

    def control(self, ids, action):
        if not ids or any(key not in BY_ID for key in ids):
            raise HTTPException(400, "音频编号无效")
        with self.lock:
            if action == "remove" and any(key in self.jobs for key in ids):
                raise HTTPException(409, "请先取消下载")
            for key in ids:
                if action == "remove":
                    # No caller-supplied paths; never delete bundled or mounted audio.
                    dest = managed(BY_ID[key])
                    dest.unlink(missing_ok=True)
                    dest.with_suffix(".part").unlink(missing_ok=True)
                elif key in self.jobs:
                    if self.jobs[key]["state"] == "downloading":
                        self.jobs[key]["state"] = "stopping"
                    elif self.jobs[key]["state"] != "stopping":
                        self.jobs.pop(key)

    def _progress(self, key, amount):
        with self.lock:
            self.jobs[key]["received"] = amount

    def _run(self):
        while True:
            with self.lock:
                key = next((k for k, j in self.jobs.items() if j["state"] == "queued"), None)
                if key is None:
                    self.running = False
                    return
                job = self.jobs[key]
                job["state"] = "downloading"
            error = None
            try:
                fetch(BY_ID[key], lambda amount: self._progress(key, amount),
                      lambda: job["state"] == "stopping")
            except HTTPError as exc:
                error = ("下载源暂时限制访问，请稍后再试" if exc.code in (403, 429)
                         else "下载失败，请稍后再试")
                exc.close()
            except DownloadError as exc:
                error = str(exc)
            except (OSError, NetworkError, ValueError):
                error = "下载中断，请检查网络和磁盘后重试"
            with self.lock:
                if error:
                    # Don't walk the rest of a batch after a network or storage failure.
                    self.jobs = {k: j for k, j in self.jobs.items() if j["state"] != "queued"}
                if error and job["state"] != "stopping":
                    job.update(state="error", error=error, received=partial_size(BY_ID[key]))
                else:
                    self.jobs.pop(key, None)

    def status(self):
        with self.lock:
            return {key: dict(value) for key, value in self.jobs.items()}


downloads = Downloads()
