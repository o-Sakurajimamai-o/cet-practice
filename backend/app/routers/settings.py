"""本地应用设置路由：查看与即时更新听力/PDF 资源目录及存储状态。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db
from ..common import (
    _audio_available,
    _safe_source_path,
    get_audio_edition,
    get_pdf_root,
    get_project,
    get_root,
    get_settings_path,
    set_runtime_paths,
)
from ..version import APP_VERSION, BANK_VERSION, BRAND_NAME

router = APIRouter()


class UpdateSettings(BaseModel):
    ai_grading: Optional[bool] = None
    resource_directory: Optional[str] = None
    pdf_resource_directory: Optional[str] = None


def _read_settings_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings_file(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _resolve_dir(raw: str, project: Path) -> Path:
    if "\x00" in raw:
        raise HTTPException(400, "目录路径包含非法字符")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = project / p
    return p.resolve()


def _detect_media_counts(root: Path, pdf_root: Path | None) -> tuple[int, int, int, int]:
    """Fast exact-path check against papers/questions without scanning whole disks."""
    conn = db.connect()
    try:
        audio_rows = [
            r["audio_path"]
            for r in conn.execute("SELECT audio_path FROM papers WHERE audio_path IS NOT NULL AND audio_path != ''").fetchall()
        ]
        pdf_rows = [
            r["source_file"]
            for r in conn.execute(
                "SELECT DISTINCT source_file FROM questions "
                "WHERE source_file IS NOT NULL AND source_file LIKE '%.pdf' AND paper_key NOT LIKE '%kaoyan%' LIMIT 20"
            ).fetchall()
        ]
    finally:
        conn.close()

    audio_total = len(audio_rows)
    ready = {path for path in set(audio_rows) if _audio_available(path)}
    audio_found = sum(path in ready for path in audio_rows)

    pdf_base = pdf_root if pdf_root is not None else root
    pdf_sample_total = len(pdf_rows)
    pdf_sample_found = 0
    if pdf_base.is_dir():
        for rel in pdf_rows:
            try:
                if _safe_source_path(rel, pdf_base).is_file():
                    pdf_sample_found += 1
            except (HTTPException, OSError):
                pass

    return audio_found, audio_total, pdf_sample_found, pdf_sample_total


def _settings_payload() -> dict:
    project = get_project()
    settings_path = get_settings_path()
    saved = _read_settings_file(settings_path)
    root = get_root()
    pdf_root = get_pdf_root()
    audio_found, audio_total, pdf_found, pdf_total = _detect_media_counts(root, pdf_root)
    db_path = db.DB_PATH.resolve()
    db_size = db_path.stat().st_size if db_path.is_file() else 0
    return {
        "brand_name": BRAND_NAME,
        "ai_grading": saved.get("ai_grading") is True,
        "app_version": APP_VERSION,
        "bank_version": BANK_VERSION,
        "project_dir": str(project.resolve()),
        "data_dir": str(db_path.parent),
        "db_path": str(db_path),
        "db_size_bytes": db_size,
        "settings_path": str(settings_path),
        "resource_directory": saved.get("resource_directory", "resources"),
        "resolved_resource_dir": str(root.resolve()) if root else "",
        "resource_exists": root.is_dir(),
        "audio_edition": get_audio_edition(),
        "audio_available_count": audio_found,
        "audio_total_count": audio_total,
        "pdf_resource_directory": saved.get("pdf_resource_directory", ""),
        "resolved_pdf_dir": str(pdf_root.resolve()) if pdf_root else "",
        "pdf_exists": (pdf_root or root).is_dir(),
        "pdf_available": pdf_found > 0,
        "pdf_sample_found": pdf_found,
        "pdf_sample_total": pdf_total,
    }


@router.get("/api/settings")
def get_settings():
    return _settings_payload()


@router.put("/api/settings")
def update_settings(body: UpdateSettings):
    project = get_project()
    settings_path = get_settings_path()
    saved = _read_settings_file(settings_path)

    new_root: Path | None = None
    new_audio_edition: str | None = None
    new_pdf_root: Path | None = ...  # type: ignore[assignment]

    if body.ai_grading is not None:
        saved["ai_grading"] = body.ai_grading

    if body.resource_directory is not None:
        raw = body.resource_directory.strip() or "resources"
        resolved = _resolve_dir(raw, project)
        # If user selected a parent bundle folder containing `resources/`, auto-descend when sensible.
        if raw != "resources" and (resolved / "resources").is_dir() and not (resolved / "2023-06").is_dir():
            resolved = (resolved / "resources").resolve()
            raw = str(resolved)
        if raw != "resources" and not resolved.is_dir():
            raise HTTPException(400, f"听力/资源目录不存在：{resolved}")
        saved["resource_directory"] = raw
        new_root = resolved
        new_audio_edition = "WithAudio" if resolved.is_dir() else "NoAudio"

    if body.pdf_resource_directory is not None:
        raw_pdf = body.pdf_resource_directory.strip()
        if not raw_pdf:
            saved.pop("pdf_resource_directory", None)
            new_pdf_root = None
        else:
            resolved_pdf = _resolve_dir(raw_pdf, project)
            if (resolved_pdf / "resources").is_dir() and not (resolved_pdf / "2023-06").is_dir():
                resolved_pdf = (resolved_pdf / "resources").resolve()
                raw_pdf = str(resolved_pdf)
            if not resolved_pdf.is_dir():
                raise HTTPException(400, f"PDF 目录不存在：{resolved_pdf}")
            saved["pdf_resource_directory"] = raw_pdf
            new_pdf_root = resolved_pdf

    _write_settings_file(settings_path, saved)
    set_runtime_paths(root=new_root, pdf_root=new_pdf_root, audio_edition=new_audio_edition)
    return _settings_payload()
