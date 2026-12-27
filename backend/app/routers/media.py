"""媒体路由：听力音频流与原 PDF 文件托管。"""
from __future__ import annotations

import mimetypes
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse

from pydantic import BaseModel, Field

from .. import db, listening
from ..common import _paper_or_404, _safe_source_path, get_pdf_root, get_root
from .backup import _guard_local

router = APIRouter()


class AudioChanges(BaseModel):
    action: Literal["download", "cancel", "remove"]
    ids: list[str] = Field(min_length=1, max_length=100)


@router.get("/api/listening")
def listening_catalog():
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT paper_key, exam_type, year, month, set_no, audio_path FROM papers "
            "WHERE exam_type IN ('cet4','cet6') AND audio_path IS NOT NULL "
            "ORDER BY year DESC, month DESC, set_no"
        ).fetchall()
    jobs = listening.downloads.status()
    files = {}
    for row in rows:
        rel = row["audio_path"]
        item = listening.CATALOG.get(rel)
        if not item:
            continue
        key = item["sha256"]
        if key not in files:
            path = listening.locate(rel)
            dest = listening.managed(rel)
            files[key] = dict(id=key, size=item["size"], exam=row["exam_type"],
                              year=row["year"], month=row["month"], papers=[],
                              ready=path is not None, managed=dest.is_file(),
                              partial=listening.partial_size(rel),
                              job=jobs.get(key))
        files[key]["papers"].append(dict(key=row["paper_key"], number=row["set_no"]))
    return list(files.values())


@router.post("/api/listening")
def change_listening(request: Request, body: AudioChanges):
    _guard_local(request, require_custom_header=True)
    if body.action == "download":
        listening.downloads.enqueue(body.ids)
    else:
        try:
            listening.downloads.control(body.ids, body.action)
        except OSError:
            raise HTTPException(409, "文件正在使用或不可写，请关闭播放器再试")
    return {"ok": True}


@router.get("/api/audio/{paper_key}")
def audio_file(paper_key: str, request: Request):
    conn = db.connect()
    try:
        p = _paper_or_404(conn, paper_key)
        relp = p["audio_path"]
    finally:
        conn.close()
    if not relp:
        raise HTTPException(404, "该套次无听力音频")
    path = listening.locate(relp)
    if path is None:
        raise HTTPException(404, "音频文件不存在")
    media_type = mimetypes.guess_type(path.name)[0] or "audio/mp4"
    # Starlette handles suffix/open ranges, If-Range, and 416 responses consistently.
    return FileResponse(path, media_type=media_type, headers={"Accept-Ranges": "bytes"})


@router.get("/api/pdf")
def pdf_file(path: str = Query(...)):
    p = _safe_source_path(path, get_pdf_root())
    if p.suffix.lower() != ".pdf" or not p.is_file():
        return HTMLResponse(
            '<meta charset="utf-8"><h1>尚未安装这份原 PDF</h1>'
            '<p>刷题和解析不受影响。四六级原 PDF 可从项目 Releases 下载 Optional-PDF；考研 PDF 请使用练习页的在线下载入口。</p>',
            status_code=404,
        )
    return FileResponse(p, media_type="application/pdf", filename=p.name)


@router.get("/api/pack-media/{paper_key}/{filename:path}")
def pack_media_file(paper_key: str, filename: str):
    """托管本地导入题包中的地图/图表图片。"""
    base = (get_root() / "packs" / paper_key).resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(404, "题包媒体文件不存在")
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=media_type)
