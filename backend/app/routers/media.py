"""媒体路由：听力音频流与原 PDF 文件托管。"""
from __future__ import annotations

import mimetypes

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse

from .. import db
from ..common import _paper_or_404, _safe_source_path, get_audio_edition, get_pdf_root, get_root

router = APIRouter()


@router.get("/api/audio/{paper_key}")
def audio_file(paper_key: str, request: Request):
    conn = db.connect()
    try:
        p = _paper_or_404(conn, paper_key)
        relp = p["audio_path"]
    finally:
        conn.close()
    if get_audio_edition() == "NoAudio":
        raise HTTPException(404, "当前为无听力音频版，题目、录音原文和解析仍可使用")
    if not relp:
        raise HTTPException(404, "该套次无听力音频")
    path = _safe_source_path(relp)
    if not path.is_file():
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
