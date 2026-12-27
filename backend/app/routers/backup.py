"""个人学习记录备份、原子恢复、SQLite 旧库导入与更新后自动合并状态路由。"""
from __future__ import annotations

import re
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .. import db, db_merge

router = APIRouter()

_ALLOWED_DB_EXT = frozenset({".db", ".sqlite", ".sqlite3"})
_LOOPBACK_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost)(:[0-9]+)?$", re.IGNORECASE)


def _guard_local(request: Request, *, require_custom_header: bool = False) -> None:
    """Enforce loopback Host + same-origin Origin/Sec-Fetch-Site (and optional custom header) against CSRF & DNS rebinding."""
    host = (request.headers.get("host") or "").strip()
    if not _LOOPBACK_HOST_RE.match(host):
        raise HTTPException(403, "仅允许本机回环地址访问")
    origin = (request.headers.get("origin") or "").strip()
    if origin and origin.lower() != f"http://{host}".lower():
        raise HTTPException(403, "禁止跨站访问本地学习记录接口")
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        raise HTTPException(403, "禁止跨站访问本地学习记录接口")
    if require_custom_header and request.headers.get("x-cet-request") != "1":
        raise HTTPException(403, "缺少同源请求标识")


class BackupImport(BaseModel):
    data: dict


class DiscoverMergeRequest(BaseModel):
    db_path: str


def _prepare_backup(conn, data):
    prepared, _ = db_merge.prepare_records(conn, data, strict=True)
    return prepared


_session_backup_identity = db_merge._session_backup_identity


@router.get("/api/backup/export")
def backup_export(request: Request):
    """导出个人数据：作答会话、错题本、收藏、笔记、人工校正。不含题库本体。"""
    _guard_local(request)
    conn = db.connect()
    try:
        conn.execute("BEGIN")
        data = {
            "format": "cet6-backup",
            "version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "sessions": [
                dict(r)
                for r in conn.execute(
                    "SELECT s.*, p.paper_key FROM sessions s JOIN papers p ON p.id=s.paper_id ORDER BY s.id"
                ).fetchall()
            ],
            "wrong_book": [dict(r) for r in conn.execute("SELECT * FROM wrong_book").fetchall()],
            "favorites": [dict(r) for r in conn.execute("SELECT * FROM favorites").fetchall()],
            "notes": [dict(r) for r in conn.execute("SELECT * FROM notes").fetchall()],
            "coach_words": [dict(r) for r in conn.execute("SELECT * FROM coach_words")],
            "text_marks": [dict(r) for r in conn.execute("SELECT * FROM text_marks").fetchall()],
            "manual_fixes": [dict(r) for r in conn.execute("SELECT * FROM manual_fixes").fetchall()],
        }
        fname = f"cet6-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        return JSONResponse(
            content=data,
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    finally:
        conn.close()


@router.post("/api/backup/import")
def backup_import(request: Request, body: BackupImport, merge: bool = Query(True)):
    """原子恢复学习记录；保留较新的题目校正，避免丢失无法还原的校正台账。"""
    _guard_local(request)
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        prepared, _ = db_merge.prepare_records(conn, body.data, strict=True)
        counts, retained_fixes = db_merge.apply_records(conn, prepared, merge=merge, strict=True)
        conn.commit()
        return {"ok": True, "imported": counts, "retained_manual_fixes": retained_fixes}
    except HTTPException:
        conn.rollback()
        raise
    except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError) as exc:
        conn.rollback()
        raise HTTPException(400, "备份记录无效，已回滚本次导入") from exc
    finally:
        conn.close()


@router.post("/api/backup/import-db")
async def backup_import_db(request: Request, file: UploadFile = File(...), merge: bool = Query(True)):
    """直接上传旧版本的 SQLite 数据库（如 data/cet6.db）并原子合并或替换学习记录。"""
    _guard_local(request, require_custom_header=True)
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > db_merge.MAX_DB_UPLOAD_BYTES + 2 * 1024 * 1024:
                raise HTTPException(413, "数据库文件超过 256 MB 限制，未修改任何数据")
        except ValueError:
            pass

    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_DB_EXT:
        raise HTTPException(400, "仅支持上传 .db / .sqlite / .sqlite3 数据库文件")

    with tempfile.TemporaryDirectory(prefix="cet-upload-db-") as tmp_dir:
        tmp_path = Path(tmp_dir) / "uploaded.db"
        total = 0
        try:
            with tmp_path.open("wb") as out:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > db_merge.MAX_DB_UPLOAD_BYTES:
                        raise HTTPException(413, "数据库文件超过 256 MB 限制，未修改任何数据")
                    await run_in_threadpool(out.write, chunk)
        finally:
            await file.close()

        if total < len(db_merge.SQLITE_HEADER):
            raise HTTPException(400, "文件不是有效的 SQLite 数据库，未修改任何数据")

        try:
            result = await run_in_threadpool(
                db_merge.merge_sqlite_db,
                tmp_path,
                db.DB_PATH,
                merge=merge,
                create_backup=True,
                backup_prefix="db-import",
                reject_source_symlink=False,
            )
            return {
                "ok": True,
                "source_type": "sqlite",
                "imported": result["imported"],
                "skipped": result["skipped"],
                "retained_manual_fixes": result["retained_manual_fixes"],
                "backup_file": Path(result["backup_file"]).name if result.get("backup_file") else None,
            }
        except HTTPException:
            raise
        except (ValueError, RuntimeError, sqlite3.Error) as exc:
            raise HTTPException(400, str(exc)) from exc


@router.get("/api/backup/auto-merge/status")
def auto_merge_status(request: Request):
    """查询本次更新后自动合并旧记录的未读通知。"""
    _guard_local(request)
    return {"notice": db_merge.get_auto_merge_notice(db.DB_PATH)}


@router.post("/api/backup/auto-merge/dismiss")
def auto_merge_dismiss(request: Request):
    """关闭自动合并旧记录的提示通知。"""
    _guard_local(request, require_custom_header=True)
    db_merge.dismiss_auto_merge_notice(db.DB_PATH)
    return {"ok": True}


@router.get("/api/backup/discover")
def backup_discover(request: Request):
    """扫描本机已记录或相邻目录中的其他版本数据库（只读检测，不修改任何文件）。"""
    _guard_local(request, require_custom_header=True)
    candidates = db_merge.discover_candidate_dbs(db.DB_PATH)
    return {
        "installs": [
            {
                "db_path": str(c["db_path"]),
                "home": str(c["home"]),
                "app_version": c.get("app_version"),
                "source_type": c["source_type"],
                "counts": c["counts"],
                "personal_count": c["personal_count"],
                "byo_count": c["byo_count"],
                "latest_timestamp": c["latest_timestamp"],
                "already_merged": c["already_merged"],
            }
            for c in reversed(candidates)  # Display newest first in UI.
        ]
    }


@router.post("/api/backup/discover/merge")
def backup_discover_merge(request: Request, body: DiscoverMergeRequest, merge: bool = Query(True)):
    """合并本机发现列表中的指定旧版本数据库（服务端二次校验路径，仅允许合并发现列表内路径）。"""
    _guard_local(request, require_custom_header=True)
    try:
        result = db_merge.merge_discovered_source(body.db_path, merge=merge, db_path=db.DB_PATH)
        return {
            "ok": True,
            "source_type": "sqlite",
            "source_home": result.get("source_home"),
            "imported": result["imported"],
            "skipped": result["skipped"],
            "retained_manual_fixes": result["retained_manual_fixes"],
            "settings_migrated": result.get("settings_migrated", []),
            "backup_file": Path(result["backup_file"]).name if result.get("backup_file") else None,
        }
    except HTTPException:
        raise
    except (ValueError, RuntimeError, sqlite3.Error) as exc:
        raise HTTPException(400, str(exc)) from exc
