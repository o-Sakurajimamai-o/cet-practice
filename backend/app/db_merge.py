"""更新后自动发现、迁移与合并旧版做题记录，以及 SQLite 数据库直连导入核心。"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from fastapi import HTTPException

from . import db
from .db import REVIEW_DELAYS
from .common import (
    SECTION_ORDER,
    _normalize_answer,
    _normalize_fix,
    _scope_uids,
    _validate_mark,
    get_audio_edition,
    get_project,
    get_root,
    get_settings_path,
    set_runtime_paths,
)
from .version import APP_VERSION

logger = logging.getLogger(__name__)

PRIVATE_TABLES = ("sessions", "wrong_book", "favorites", "notes", "text_marks", "manual_fixes", "coach_words")
SQLITE_HEADER = b"SQLite format 3\x00"
MAX_DB_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_REGISTRY_ENTRIES = 20
MAX_ENTRIES_PER_DIR = 200
MAX_DISCOVERY_SEC = 0.5
MAX_TOTAL_DISCOVERY_SEC = 3.0
MAX_BACKUPS_PER_PREFIX = 8
_BYO_EXAM_TYPES = ("ielts", "toefl")
_BYO_PAPER_KEY_RE = re.compile(r"^(?:ielts|toefl)-[a-z0-9][a-z0-9_-]{1,62}$")
_VALID_SECTIONS = frozenset(SECTION_ORDER)
_VALID_BYO_QTYPES = frozenset({"mcq", "blank", "match", "tfng", "ynng", "fill", "map_match", "essay", "translation"})
_PRIORITY_DIR_RE = re.compile(r"(cet|practice|研习|四级|六级)", re.IGNORECASE)
_ALLOWED_AUDIO_EXT = frozenset({".mp3", ".m4a", ".wav", ".ogg", ".aac"})
_ALLOWED_MEDIA_EXT = frozenset({
    ".mp3", ".m4a", ".wav", ".ogg", ".aac",
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif",
})
_SKIP_DIR_NAMES = frozenset({
    "$recycle.bin",
    "system volume information",
    "windows",
    "program files",
    "program files (x86)",
    "appdata",
    "node_modules",
    "backups",
    "_internal",
    "seed",
    "__pycache__",
    ".git",
    "venv",
    "dist",
    "build",
    "resources",
})
_APP_MARKERS = ("CET-Practice.exe", "英语研习室.exe", "Start.bat", "Start-App.bat")
_ALLOWED_PRAGMAS = frozenset({"query_only", "integrity_check", "quick_check", "table_info", "table_xinfo", "cell_size_check", "trusted_schema"})
_BLOCKED_SQL_FUNCS = frozenset({"zeroblob", "randomblob", "load_extension"})
_SVG_UNSAFE_RE = re.compile(r"(<script\b|javascript:|on[a-z]+\s*=|<foreignobject\b|<iframe\b)", re.IGNORECASE)

_ALLOWED_EXTRACT_COLS: dict[str, tuple[str, ...]] = {
    "papers": (
        "id", "paper_key", "year", "month", "set_no", "exam_type", "title",
        "audio_path", "has_listening", "has_cloze", "has_matching",
        "has_reading", "has_writing", "has_translation", "shared_sources_json",
    ),
    "section_materials": (
        "id", "paper_id", "section", "group_key", "directions", "content_json",
        "translation_json", "analysis_text", "source_file", "source_page", "status", "manual_locked",
    ),
    "questions": (
        "id", "uid", "paper_id", "paper_key", "section", "section_order", "q_no", "q_index",
        "qtype", "group_key", "stem", "options_json", "answer", "answer_source",
        "analysis_json", "analysis_text", "source_file", "source_page", "status",
        "flags_json", "import_version", "manual_locked",
    ),
    "sessions": (
        "id", "paper_id", "mode", "started_at", "updated_at", "submitted_at",
        "answers_json", "current_uid", "elapsed_sec", "audio_pos", "revealed_uids",
        "result_json", "scope_json", "audio_paper_key", "state_revision", "session_key",
    ),
    "wrong_book": ("uid", "session_id", "wrong_count", "first_wrong_at", "last_wrong_at", "resolved", "updated_at"),
    "favorites": ("uid", "created_at"),
    "notes": ("uid", "text", "updated_at"),
    "text_marks": ("id", "paper_key", "section", "passage_index", "start_offset", "end_offset", "text", "created_at"),
    "coach_words": ("exam", "word", "stage", "due"),
    "manual_fixes": ("uid", "field", "value", "created_at"),
}


def _is_unsafe_raw_path(raw: str) -> bool:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return True
    s = raw.strip()
    if s.startswith(("\\\\", "//")):
        return True
    try:
        drive = PureWindowsPath(s).drive
        if drive.startswith("\\\\"):
            return True
    except Exception:
        return True
    return False


def _is_symlink_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if isjunction is not None and isjunction(path):
            return True
    except OSError:
        return True
    return False


def _norm_path_key(path: Path | str) -> str:
    try:
        resolved = str(Path(path).expanduser().resolve())
    except OSError:
        resolved = str(Path(path))
    return os.path.normcase(resolved)


def _is_same_path(a: Path | None, b: Path | None) -> bool:
    if a is None or b is None:
        return False
    try:
        if a.exists() and b.exists() and os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return _norm_path_key(a) == _norm_path_key(b)


def _backup_json(value, expected, label):
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"{label} 不是有效的 JSON，未修改任何数据") from exc
    if not isinstance(parsed, expected):
        raise HTTPException(400, f"{label} 类型不正确，未修改任何数据")
    return parsed


def _backup_int(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 9223372036854775806:
        raise HTTPException(400, f"{label} 必须是有效的整数，未修改任何数据")
    return value


def _backup_time(value, label):
    if value is None:
        return None
    try:
        if not isinstance(value, str):
            raise ValueError(label)
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(400, f"{label} 时间无效，未修改任何数据") from exc
    return value


def _time_number(value) -> float:
    if not value:
        return float("-inf")
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OSError, OverflowError):
        return float("-inf")


def _norm_audio_pos(value: Any) -> float:
    if value is None:
        return 0.0
    f = float(value)
    return 0.0 if f == 0.0 else f


def _backup_result(value, scope):
    result = _backup_json(value, dict, "交卷结果")
    detail = result.get("detail")
    if not isinstance(detail, dict) or set(detail) != set(scope):
        raise HTTPException(400, "交卷结果的题目范围无效，未修改任何数据")
    counts = dict.fromkeys(("correct", "wrong", "unanswered", "no_key"), 0)
    for item in detail.values():
        if not isinstance(item, dict) or item.get("kind") not in ("objective", "subjective"):
            raise HTTPException(400, "交卷结果的题目判定无效，未修改任何数据")
        if item["kind"] == "objective":
            if item.get("verdict") not in counts:
                raise HTTPException(400, "交卷结果的题目判定无效，未修改任何数据")
            counts[item["verdict"]] += 1
    for key, count in counts.items():
        if _backup_int(result.get(key), f"交卷结果 {key}") != count:
            raise HTTPException(400, "交卷结果统计与明细不一致，未修改任何数据")
    accuracy = result.get("accuracy")
    graded = counts["correct"] + counts["wrong"]
    expected = round(counts["correct"] / graded, 4) if graded else None
    if accuracy != expected or isinstance(accuracy, bool):
        raise HTTPException(400, "交卷结果正确率无效，未修改任何数据")
    sections = result.get("per_section")
    if not isinstance(sections, dict):
        raise HTTPException(400, "交卷结果分题型统计无效，未修改任何数据")
    for section in sections.values():
        if not isinstance(section, dict):
            raise HTTPException(400, "交卷结果分题型统计无效，未修改任何数据")
        for key in (*counts, "revealed"):
            _backup_int(section.get(key, 0), f"分题型统计 {key}")
    return result


def _session_backup_identity(session: dict) -> str:
    """Content identity for v1 backups produced before stable session keys existed."""
    fields = (
        "paper_id", "mode", "started_at", "updated_at", "submitted_at", "current_uid",
        "elapsed_sec", "audio_pos", "audio_paper_key",
    )
    values = []
    for field in fields:
        val = session.get(field)
        if field == "audio_pos":
            val = _norm_audio_pos(val)
        values.append(val)
    for field, default in (
        ("answers_json", "{}"),
        ("scope_json", "[]"),
        ("revealed_uids", "[]"),
        ("result_json", "null"),
    ):
        values.append(json.loads(session.get(field) or default))
    return json.dumps(values, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    if row is None:
        return False
    sql = str(row[0] or "").lstrip()
    if re.match(r"^CREATE\s+VIRTUAL\s+TABLE\b", sql, re.IGNORECASE):
        return False
    return True


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    if not _has_table(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def _safe_select_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Return whitelisted real (non-generated, non-hidden) columns for an untrusted source table."""
    if not _has_table(conn, table):
        return []
    allowed = set(_ALLOWED_EXTRACT_COLS.get(table, ()))
    cols: list[str] = []
    # PRAGMA table_xinfo exposes hidden/generated columns (col[6] != 0).
    for row in conn.execute(f'PRAGMA table_xinfo("{table}")').fetchall():
        name = row[1]
        hidden = row[6] if len(row) > 6 else 0
        if hidden != 0:
            raise ValueError(f"数据库表 {table} 包含不受支持的计算列或隐藏列")
        if name in allowed:
            cols.append(name)
    return cols


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    if not _has_table(conn, "meta"):
        return None
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row is not None else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _meta_json_get(conn: sqlite3.Connection, key: str, default: Any) -> Any:
    raw = _meta_get(conn, key)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _has_personal_data(conn: sqlite3.Connection) -> bool:
    for table in PRIVATE_TABLES:
        if _has_table(conn, table) and conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
            return True
    if _has_table(conn, "papers") and "exam_type" in _table_columns(conn, "papers"):
        if conn.execute("SELECT 1 FROM papers WHERE exam_type IN ('ielts', 'toefl') LIMIT 1").fetchone():
            return True
    return False


def _connect_target(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-16000")
    return conn


def _rotate_backups(backup_dir: Path, prefix: str) -> None:
    try:
        files = sorted(
            backup_dir.glob(f"before-{prefix}-*.db"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[MAX_BACKUPS_PER_PREFIX:]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _create_db_backup(conn: sqlite3.Connection, db_path: Path, prefix: str) -> Path:
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"before-{prefix}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.db"
    with closing(sqlite3.connect(backup)) as backup_conn:
        conn.backup(backup_conn)
    _rotate_backups(backup_dir, prefix)
    return backup


def _harden_readonly_conn(conn: sqlite3.Connection, timeout_sec: float) -> None:
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "setconfig") and hasattr(sqlite3, "SQLITE_DBCONFIG_DEFENSIVE"):
        try:
            conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        except sqlite3.Error:
            pass
    if hasattr(conn, "setlimit") and hasattr(sqlite3, "SQLITE_LIMIT_LENGTH"):
        try:
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16 * 1024 * 1024)
        except sqlite3.Error:
            pass
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA cell_size_check = ON")

    deadline = time.monotonic() + timeout_sec
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)

    def _authorizer(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            if dbname and dbname != "main":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            if isinstance(arg1, str):
                pname = arg1.lower()
                if pname in ("integrity_check", "quick_check") and arg2 is None:
                    return sqlite3.SQLITE_OK
                if pname in ("table_info", "table_xinfo") and isinstance(arg2, str) and arg2 in _ALLOWED_EXTRACT_COLS:
                    return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            if isinstance(arg2, str) and arg2.lower() in _BLOCKED_SQL_FUNCS:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(_authorizer)


@contextmanager
def open_readonly_snapshot(
    source_path: Path,
    target_path: Path | None = None,
    *,
    reject_source_symlink: bool = True,
    fast_ro_when_no_sidecar: bool = False,
    timeout_sec: float = 15.0,
):
    """Safely inspect a SQLite DB without mutating it.

    Copies DB + companion -wal / -journal into a temp dir when journal sidecars exist or full
    snapshot verification is requested; allows direct ?mode=ro opening when fast_ro_when_no_sidecar=True
    and no sidecars are present (for lightweight discovery without copying 57 MB files).
    """
    src = Path(source_path)
    if _is_unsafe_raw_path(str(src)):
        raise ValueError("数据库路径无效")
    if reject_source_symlink and _is_symlink_or_junction(src):
        raise ValueError("拒绝读取符号链接数据库文件")
    if not src.is_file():
        raise ValueError(f"数据库文件不存在：{src}")
    if target_path is not None and _is_same_path(src, target_path):
        raise ValueError("不能导入当前正在使用的数据库文件")
    try:
        src_size = src.stat().st_size
    except OSError as exc:
        raise ValueError(f"无法读取数据库文件信息：{exc}") from exc
    if src_size < len(SQLITE_HEADER) or src_size > MAX_DB_UPLOAD_BYTES:
        raise ValueError("数据库文件大小超出允许范围")

    try:
        with src.open("rb") as f:
            header = f.read(len(SQLITE_HEADER))
    except OSError as exc:
        raise ValueError(f"无法读取数据库文件：{exc}") from exc
    if header != SQLITE_HEADER:
        raise ValueError("文件不是有效的 SQLite 数据库")

    sidecars: list[tuple[str, Path]] = []
    for suffix in ("-wal", "-journal"):
        sc = Path(f"{src}{suffix}")
        if sc.exists():
            if _is_symlink_or_junction(sc):
                raise ValueError(f"拒绝读取符号链接日志文件：{sc.name}")
            if sc.is_file():
                try:
                    sc_size = sc.stat().st_size
                except OSError as exc:
                    raise ValueError(f"无法读取数据库日志文件：{exc}") from exc
                if sc_size > MAX_DB_UPLOAD_BYTES:
                    raise ValueError("数据库日志文件过大")
                sidecars.append((suffix, sc))

    if fast_ro_when_no_sidecar and not sidecars:
        conn: sqlite3.Connection | None = None
        try:
            uri = src.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
            _harden_readonly_conn(conn, timeout_sec=timeout_sec)
            check = conn.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                raise ValueError("数据库完整性校验失败，可能已损坏或正被写入")
            yield conn
            return
        except sqlite3.Error as exc:
            raise ValueError(f"无法打开或校验 SQLite 数据库：{exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    with tempfile.TemporaryDirectory(prefix="cet-db-snap-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        tmp_db = tmp_root / "source.db"
        try:
            shutil.copyfile(src, tmp_db)
            for suffix, sc in sidecars:
                shutil.copyfile(sc, tmp_root / f"source.db{suffix}")
        except OSError as exc:
            raise ValueError(f"无法完整复制数据库及其日志文件（可能正被其他进程占用）：{exc}") from exc

        conn = None
        try:
            # First open replays any copied -wal / -journal frames into our disposable copy.
            conn = sqlite3.connect(tmp_db)
            _harden_readonly_conn(conn, timeout_sec=timeout_sec)
            check = conn.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise ValueError("数据库完整性校验失败，可能已损坏或正被写入")
            yield conn
        except sqlite3.Error as exc:
            raise ValueError(f"无法打开或校验 SQLite 数据库：{exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass


def compute_personal_fingerprint(data: dict, byo_paper_keys: list[str] | None = None) -> str:
    canonical = {
        table: data.get(table, [])
        for table in PRIVATE_TABLES
    }
    if not canonical["coach_words"]:
        canonical.pop("coach_words")  # Preserve pre-coach fingerprints.
    canonical["byo_paper_keys"] = sorted(byo_paper_keys or [])
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _select_rows(conn: sqlite3.Connection, table: str, cols: list[str], order_by: str = "", where: str = "", params=()) -> list[dict[str, Any]]:
    if not cols:
        return []
    col_sql = ",".join(f'"{c}"' for c in cols)
    sql = f'SELECT {col_sql} FROM "{table}"'
    if where:
        sql += f" WHERE {where}"
    if order_by:
        sql += f" ORDER BY {order_by}"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def extract_sqlite_payload(src_conn: sqlite3.Connection) -> dict[str, Any]:
    """Extract personal records and BYO packs from any historical schema (v1.0–v1.6+)."""
    if not _has_table(src_conn, "papers") or not _has_table(src_conn, "sessions"):
        raise ValueError("不是有效的英语研习室数据库（缺少 papers 或 sessions 表）")

    paper_cols = _safe_select_columns(src_conn, "papers")
    if "id" not in paper_cols or "paper_key" not in paper_cols:
        raise ValueError("数据库 papers 表结构无效")

    src_paper_key_by_id = {
        row["id"]: row["paper_key"]
        for row in _select_rows(src_conn, "papers", ["id", "paper_key"])
    }

    # Extract BYO IELTS/TOEFL packs when present.
    byo_packs: list[dict[str, Any]] = []
    if "exam_type" in paper_cols:
        byo_paper_rows = _select_rows(
            src_conn, "papers", paper_cols,
            where="exam_type IN ('ielts', 'toefl')", order_by="id",
        )
        mat_cols = _safe_select_columns(src_conn, "section_materials") if _has_table(src_conn, "section_materials") else []
        q_cols = _safe_select_columns(src_conn, "questions") if _has_table(src_conn, "questions") else []
        for paper_dict in byo_paper_rows:
            pkey = str(paper_dict.get("paper_key") or "")
            if not _BYO_PAPER_KEY_RE.match(pkey):
                continue
            pid = paper_dict["id"]
            mats = (
                _select_rows(src_conn, "section_materials", mat_cols, where="paper_id=?", order_by="id", params=(pid,))
                if ("paper_id" in mat_cols)
                else []
            )
            qs = (
                _select_rows(src_conn, "questions", q_cols, where="paper_id=?", order_by="id", params=(pid,))
                if ("paper_id" in q_cols)
                else []
            )
            if qs:
                byo_packs.append({"paper": paper_dict, "section_materials": mats, "questions": qs})

    # Extract sessions with safe defaults for legacy columns.
    session_cols = _safe_select_columns(src_conn, "sessions")
    sessions: list[dict[str, Any]] = []
    if "id" in session_cols and "paper_id" in session_cols:
        for r in _select_rows(src_conn, "sessions", session_cols, order_by="id"):
            raw_audio = r.get("audio_pos")
            audio_val = 0.0 if raw_audio is None else raw_audio
            sessions.append({
                "id": r["id"],
                "paper_id": r["paper_id"],
                "paper_key": src_paper_key_by_id.get(r["paper_id"]),
                "mode": r.get("mode") or "full",
                "started_at": r.get("started_at"),
                "updated_at": r.get("updated_at"),
                "submitted_at": r.get("submitted_at"),
                "answers_json": r.get("answers_json") if r.get("answers_json") is not None else "{}",
                "current_uid": r.get("current_uid"),
                "elapsed_sec": r.get("elapsed_sec") if r.get("elapsed_sec") is not None else 0,
                "audio_pos": audio_val,
                "revealed_uids": r.get("revealed_uids") if r.get("revealed_uids") is not None else "[]",
                "result_json": r.get("result_json"),
                "scope_json": r.get("scope_json") if r.get("scope_json") is not None else "[]",
                "audio_paper_key": r.get("audio_paper_key"),
                "state_revision": r.get("state_revision") if r.get("state_revision") is not None else 0,
                "session_key": r.get("session_key"),
            })

    wrong_book: list[dict[str, Any]] = []
    if _has_table(src_conn, "wrong_book"):
        wb_cols = _safe_select_columns(src_conn, "wrong_book")
        if "uid" in wb_cols:
            for r in _select_rows(src_conn, "wrong_book", wb_cols, order_by="uid"):
                wrong_book.append({
                    "uid": r["uid"],
                    "session_id": r.get("session_id"),
                    "wrong_count": r.get("wrong_count") if r.get("wrong_count") is not None else 1,
                    "first_wrong_at": r.get("first_wrong_at"),
                    "last_wrong_at": r.get("last_wrong_at"),
                    "resolved": r.get("resolved") if r.get("resolved") is not None else 0,
                    "updated_at": r.get("updated_at") or r.get("last_wrong_at"),
                })

    favorites: list[dict[str, Any]] = []
    if _has_table(src_conn, "favorites"):
        fav_cols = _safe_select_columns(src_conn, "favorites")
        if "uid" in fav_cols:
            for r in _select_rows(src_conn, "favorites", fav_cols, order_by="uid"):
                favorites.append({"uid": r["uid"], "created_at": r.get("created_at")})

    notes: list[dict[str, Any]] = []
    if _has_table(src_conn, "notes"):
        note_cols = _safe_select_columns(src_conn, "notes")
        if "uid" in note_cols:
            for r in _select_rows(src_conn, "notes", note_cols, order_by="uid"):
                notes.append({"uid": r["uid"], "text": r.get("text", ""), "updated_at": r.get("updated_at")})

    text_marks: list[dict[str, Any]] = []
    if _has_table(src_conn, "text_marks"):
        tm_cols = _safe_select_columns(src_conn, "text_marks")
        if {"id", "paper_key", "section", "passage_index", "start_offset", "end_offset", "text", "created_at"} <= set(tm_cols):
            for r in _select_rows(src_conn, "text_marks", tm_cols, order_by="id"):
                text_marks.append({
                    "id": r["id"],
                    "paper_key": r["paper_key"],
                    "section": r["section"],
                    "passage_index": r["passage_index"],
                    "start_offset": r["start_offset"],
                    "end_offset": r["end_offset"],
                    "text": r["text"],
                    "created_at": r["created_at"],
                })

    cards = []
    if _has_table(src_conn, "coach_words"):
        cols = _safe_select_columns(src_conn, "coach_words")
        if set(_ALLOWED_EXTRACT_COLS["coach_words"]) <= set(cols):
            cards = _select_rows(src_conn, "coach_words", cols, order_by="exam,word")

    manual_fixes: list[dict[str, Any]] = []
    if _has_table(src_conn, "manual_fixes"):
        mf_cols = _safe_select_columns(src_conn, "manual_fixes")
        if {"uid", "field", "value"} <= set(mf_cols):
            for r in _select_rows(src_conn, "manual_fixes", mf_cols, order_by="uid, field"):
                manual_fixes.append({
                    "uid": r["uid"],
                    "field": r["field"],
                    "value": r["value"],
                    "created_at": r.get("created_at"),
                })

    data = {
        "format": "cet6-backup",
        "version": 1,
        "sessions": sessions,
        "wrong_book": wrong_book,
        "favorites": favorites,
        "notes": notes,
        "text_marks": text_marks,
        "coach_words": cards,
        "manual_fixes": manual_fixes,
    }

    timestamps: list[str] = []
    for s in sessions:
        for k in ("updated_at", "submitted_at", "started_at"):
            if s.get(k):
                timestamps.append(s[k])
    for r in wrong_book:
        for k in ("updated_at", "last_wrong_at", "first_wrong_at"):
            if r.get(k):
                timestamps.append(r[k])
    for r in favorites:
        if r.get("created_at"):
            timestamps.append(r["created_at"])
    for r in notes:
        if r.get("updated_at"):
            timestamps.append(r["updated_at"])
    for r in text_marks:
        if r.get("created_at"):
            timestamps.append(r["created_at"])
    for r in manual_fixes:
        if r.get("created_at"):
            timestamps.append(r["created_at"])

    latest_ts = max(timestamps, key=_time_number) if timestamps else None
    byo_keys = [p["paper"]["paper_key"] for p in byo_packs]
    counts = {t: len(data[t]) for t in PRIVATE_TABLES}
    counts["byo_packs"] = len(byo_packs)

    return {
        "data": data,
        "byo_packs": byo_packs,
        "counts": counts,
        "personal_count": sum(len(data[t]) for t in PRIVATE_TABLES),
        "byo_count": len(byo_packs),
        "content_hash": compute_personal_fingerprint(data, byo_keys),
        "latest_timestamp": latest_ts,
    }


def _insert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> sqlite3.Cursor:
    columns = list(row)
    names = ",".join(f'"{name}"' for name in columns)
    placeholders = ",".join("?" for _ in columns)
    return conn.execute(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', list(row.values()))


def _safe_byo_audio_path(raw: Any, pkey: str) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    norm = raw.replace("\\", "/").lstrip("/")
    parts = [p for p in norm.split("/") if p]
    if ".." in parts or not norm.startswith(f"packs/{pkey}/"):
        return None
    if Path(norm).suffix.lower() not in _ALLOWED_AUDIO_EXT:
        return None
    return norm


def _sanitize_byo_content_json(raw: Any, pkey: str) -> str:
    if raw is None:
        return "{}"
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return "{}"
    if not isinstance(parsed, dict):
        return "{}"
    cleaned = dict(parsed)
    diagram_url = cleaned.get("diagram_url")
    if diagram_url is not None:
        if not isinstance(diagram_url, str) or not diagram_url.startswith(f"/api/pack-media/{pkey}/") or ".." in diagram_url:
            cleaned.pop("diagram_url", None)
    diagram_svg = cleaned.get("diagram_svg")
    if diagram_svg is not None:
        if not isinstance(diagram_svg, str) or _SVG_UNSAFE_RE.search(diagram_svg):
            cleaned.pop("diagram_svg", None)
    return json.dumps(cleaned, ensure_ascii=False)


def _valid_json_str(raw: Any, expected_type: type, default: str | None) -> str | None:
    if raw is None:
        return default
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return default
    if not isinstance(parsed, expected_type):
        return default
    return json.dumps(parsed, ensure_ascii=False)


def _coerce_int_flag(value: Any, default: int = 0) -> int:
    try:
        return 1 if int(value) else 0
    except (TypeError, ValueError):
        return default


def migrate_byo_packs(conn: sqlite3.Connection, byo_packs: list[dict[str, Any]]) -> tuple[int, list[str]]:
    """Validate and migrate IELTS/TOEFL BYO packs without overwriting built-in or existing packs."""
    if not byo_packs:
        return 0, []
    paper_cols = _table_columns(conn, "papers") - {"id"}
    mat_cols = _table_columns(conn, "section_materials") - {"id"}
    q_cols = _table_columns(conn, "questions") - {"id"}
    existing_uids = {row[0] for row in conn.execute("SELECT uid FROM questions").fetchall()}

    imported = 0
    migrated_keys: list[str] = []
    for idx, pack in enumerate(byo_packs):
        paper = pack.get("paper") or {}
        pkey = str(paper.get("paper_key") or "").strip().lower()
        exam_type = str(paper.get("exam_type") or "").strip().lower()
        if exam_type not in _BYO_EXAM_TYPES or not _BYO_PAPER_KEY_RE.match(pkey):
            continue
        existing = conn.execute("SELECT id, exam_type FROM papers WHERE paper_key=?", (pkey,)).fetchone()
        if existing is not None:
            continue

        try:
            year = int(paper.get("year") or 2026)
            month = int(paper.get("month") or 1)
            set_no = int(paper.get("set_no") or 1)
        except (TypeError, ValueError):
            continue

        # Validate questions and deduplicate UIDs both globally and within the pack.
        pack_uids: set[str] = set()
        valid_qs: list[dict[str, Any]] = []
        for q_idx_fallback, q in enumerate(pack.get("questions", [])):
            if not isinstance(q, dict):
                continue
            uid = q.get("uid")
            section = q.get("section")
            qtype = q.get("qtype")
            if (
                not isinstance(uid, str)
                or not uid
                or uid in existing_uids
                or uid in pack_uids
                or section not in _VALID_SECTIONS
                or qtype not in _VALID_BYO_QTYPES
            ):
                continue
            try:
                q_index = int(q.get("q_index") if q.get("q_index") is not None else q_idx_fallback)
                section_order = int(q.get("section_order") or 0)
                q_no = int(q["q_no"]) if q.get("q_no") is not None else None
            except (TypeError, ValueError):
                continue
            status = q.get("status") if q.get("status") in ("ok", "needs_review", "missing") else "ok"
            q_row = {
                "uid": uid,
                "paper_key": pkey,
                "section": section,
                "section_order": section_order,
                "q_no": q_no,
                "q_index": q_index,
                "qtype": qtype,
                "group_key": str(q.get("group_key") or ""),
                "stem": q.get("stem") if isinstance(q.get("stem"), str) else None,
                "options_json": _valid_json_str(q.get("options_json"), list, None),
                "answer": q.get("answer") if isinstance(q.get("answer"), str) else None,
                "answer_source": q.get("answer_source") if isinstance(q.get("answer_source"), str) else None,
                "analysis_json": _valid_json_str(q.get("analysis_json"), dict, None),
                "analysis_text": q.get("analysis_text") if isinstance(q.get("analysis_text"), str) else None,
                "source_file": q.get("source_file") if isinstance(q.get("source_file"), str) else None,
                "source_page": int(q["source_page"]) if isinstance(q.get("source_page"), int) and not isinstance(q.get("source_page"), bool) else None,
                "status": status,
                "flags_json": _valid_json_str(q.get("flags_json"), list, None),
                "import_version": q.get("import_version") if isinstance(q.get("import_version"), str) else None,
                "manual_locked": _coerce_int_flag(q.get("manual_locked"), 0),
            }
            pack_uids.add(uid)
            valid_qs.append(q_row)

        if not valid_qs:
            continue

        # Validate & deduplicate section_materials by (section, group_key).
        seen_mats: set[tuple[str, str]] = set()
        valid_mats: list[dict[str, Any]] = []
        for mat in pack.get("section_materials", []):
            if not isinstance(mat, dict):
                continue
            section = mat.get("section")
            if section not in _VALID_SECTIONS:
                continue
            gkey = str(mat.get("group_key") or "")
            if (section, gkey) in seen_mats:
                continue
            seen_mats.add((section, gkey))
            status = mat.get("status") if mat.get("status") in ("ok", "needs_review", "missing") else "ok"
            valid_mats.append({
                "section": section,
                "group_key": gkey,
                "directions": mat.get("directions") if isinstance(mat.get("directions"), str) else None,
                "content_json": _sanitize_byo_content_json(mat.get("content_json"), pkey),
                "translation_json": _valid_json_str(mat.get("translation_json"), dict, None),
                "analysis_text": mat.get("analysis_text") if isinstance(mat.get("analysis_text"), str) else None,
                "source_file": mat.get("source_file") if isinstance(mat.get("source_file"), str) else None,
                "source_page": int(mat["source_page"]) if isinstance(mat.get("source_page"), int) and not isinstance(mat.get("source_page"), bool) else None,
                "status": status,
                "manual_locked": _coerce_int_flag(mat.get("manual_locked"), 0),
            })

        sp_name = f"byo_pack_{idx}"
        conn.execute(f"SAVEPOINT {sp_name}")
        try:
            p_row = {
                "paper_key": pkey,
                "year": year,
                "month": month,
                "set_no": set_no,
                "exam_type": exam_type,
                "title": str(paper.get("title") or pkey).strip()[:120],
                "audio_path": _safe_byo_audio_path(paper.get("audio_path"), pkey),
                "has_listening": _coerce_int_flag(paper.get("has_listening"), 0),
                "has_cloze": _coerce_int_flag(paper.get("has_cloze"), 0),
                "has_matching": _coerce_int_flag(paper.get("has_matching"), 0),
                "has_reading": _coerce_int_flag(paper.get("has_reading"), 0),
                "has_writing": _coerce_int_flag(paper.get("has_writing"), 0),
                "has_translation": _coerce_int_flag(paper.get("has_translation"), 0),
                "shared_sources_json": _valid_json_str(paper.get("shared_sources_json"), dict, "{}") or "{}",
            }
            p_filtered = {k: v for k, v in p_row.items() if k in paper_cols}
            local_pid = _insert_row(conn, "papers", p_filtered).lastrowid
            for mat in valid_mats:
                m_filtered = {k: v for k, v in mat.items() if k in mat_cols}
                m_filtered["paper_id"] = local_pid
                _insert_row(conn, "section_materials", m_filtered)
            for q in valid_qs:
                q_filtered = {k: v for k, v in q.items() if k in q_cols}
                q_filtered["paper_id"] = local_pid
                _insert_row(conn, "questions", q_filtered)
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            existing_uids.update(pack_uids)
            imported += 1
            migrated_keys.append(pkey)
        except sqlite3.Error as exc:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            logger.warning("Skipping malformed BYO pack %s during migration: %s", pkey, exc)

    return imported, migrated_keys


def copy_byo_media(migrated_keys: list[str], source_resource_root: Path | None, target_resource_root: Path | None) -> int:
    """Non-destructively copy allowed BYO pack media files from an old installation after commit."""
    if not migrated_keys or source_resource_root is None or target_resource_root is None:
        return 0
    if _is_same_path(source_resource_root, target_resource_root):
        return 0
    copied = 0
    src_packs_root = source_resource_root / "packs"
    dst_packs_root = target_resource_root / "packs"
    if not src_packs_root.is_dir() or _is_symlink_or_junction(src_packs_root):
        return 0
    for pkey in migrated_keys:
        if not _BYO_PAPER_KEY_RE.match(pkey):
            continue
        src_dir = src_packs_root / pkey
        if not src_dir.is_dir() or _is_symlink_or_junction(src_dir):
            continue
        dst_dir = dst_packs_root / pkey
        try:
            for root_str, dirs, files in os.walk(src_dir, followlinks=False):
                dirs[:] = [d for d in dirs if not _is_symlink_or_junction(Path(root_str) / d)]
                rel_dir = Path(root_str).relative_to(src_dir)
                for fname in files:
                    src_file = Path(root_str) / fname
                    if _is_symlink_or_junction(src_file) or src_file.suffix.lower() not in _ALLOWED_MEDIA_EXT:
                        continue
                    dst_file = dst_dir / rel_dir / fname
                    if dst_file.exists():
                        continue
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, dst_file)
                    copied += 1
        except OSError as exc:
            logger.warning("Failed to copy BYO pack media for %s: %s", pkey, exc)
    return copied


def prepare_records(conn: sqlite3.Connection, data: dict, *, strict: bool = True) -> tuple[dict[str, list[dict]], dict[str, int]]:
    """Validate and normalize personal records before applying.

    In strict=True mode (JSON backup import), any invalid/missing record raises HTTPException(400).
    In strict=False mode (SQLite DB merge), individual unresolvable/orphan rows are skipped cleanly.
    """
    if data.get("format") != "cet6-backup" or type(data.get("version")) is not int or data["version"] != 1:
        raise HTTPException(400, "文件格式或备份版本不正确")

    skipped = dict.fromkeys(PRIVATE_TABLES, 0)
    required = {
        "sessions": ("id", "paper_id"),
        "wrong_book": ("uid",),
        "favorites": ("uid",),
        "notes": ("uid",),
        "manual_fixes": ("uid", "field"),
    }
    raw_tables: dict[str, list[dict]] = {}
    for table, fields in required.items():
        if not isinstance(data.get(table), list):
            if strict:
                raise HTTPException(400, f"文件缺少 {table} 列表，未修改任何数据")
            raw_tables[table] = []
            continue
        raw_tables[table] = []
        seen = set()
        for row in data[table]:
            if not isinstance(row, dict) or any(row.get(field) is None for field in fields):
                if strict:
                    raise HTTPException(400, f"{table} 记录格式无效，未修改任何数据")
                skipped[table] += 1
                continue
            key = (row.get("uid"), row.get("field")) if table == "manual_fixes" else row.get("id" if table == "sessions" else "uid")
            if isinstance(key, (list, dict)) or (isinstance(key, tuple) and any(not isinstance(v, str) for v in key)):
                if strict:
                    raise HTTPException(400, f"{table} 记录标识无效，未修改任何数据")
                skipped[table] += 1
                continue
            if key in seen:
                if strict:
                    raise HTTPException(400, f"{table} 含重复记录，未修改任何数据")
                skipped[table] += 1
                continue
            seen.add(key)
            raw_tables[table].append(dict(row))

    marks = data.get("text_marks", [])
    if not isinstance(marks, list):
        if strict:
            raise HTTPException(400, "标记列表无效，未修改任何数据")
        marks = []

    prepared: dict[str, list[dict]] = {t: [] for t in PRIVATE_TABLES}
    cards = data.get("coach_words", [])
    if not isinstance(cards, list):
        raise HTTPException(400, "单词复习记录格式无效")
    for card in cards:
        if (not isinstance(card, dict) or card.get("exam") not in ("cet4","cet6","kaoyan","ielts","toefl")
                or not isinstance(card.get("word"), str)
                or not re.fullmatch("[a-z][a-z'-]{0,59}", card["word"])
                or type(card.get("stage")) is not int or not 0 <= card["stage"] <= 5
                or type(card.get("due")) is not int or not 0 < card["due"] < 253402300800):
            if strict:
                raise HTTPException(400, "单词复习记录无效")
            skipped["coach_words"] += 1
            continue
        prepared["coach_words"].append(card)
    mark_ids = set()
    for row in marks:
        if not isinstance(row, dict):
            if strict:
                raise HTTPException(400, "标记记录无效，未修改任何数据")
            skipped["text_marks"] += 1
            continue
        try:
            mark = _validate_mark(conn, row)
        except HTTPException:
            if strict:
                raise
            skipped["text_marks"] += 1
            continue
        if mark["id"] in mark_ids:
            if strict:
                raise HTTPException(400, "标记记录重复，未修改任何数据")
            skipped["text_marks"] += 1
            continue
        mark_ids.add(mark["id"])
        prepared["text_marks"].append(mark)

    papers = {row["paper_key"]: row["id"] for row in conn.execute("SELECT id, paper_key FROM papers")}
    paper_ids = {pid: key for key, pid in papers.items()}
    questions = {
        row["uid"]: row
        for row in conn.execute("SELECT uid, paper_id, paper_key, section, qtype, options_json, group_key FROM questions")
    }

    def require_uids(uids, label):
        if any(not isinstance(uid, str) or uid not in questions for uid in uids):
            raise HTTPException(400, f"{label} 包含题库中不存在的题目，未修改任何数据")

    seen_session_keys: set[str] = set()
    for session in raw_tables["sessions"]:
        try:
            _backup_int(session["id"], "会话编号", 1)
            _backup_int(session["paper_id"], "试卷编号", 1)
            session_key = session.get("session_key")
            if session_key is not None:
                try:
                    if not isinstance(session_key, str):
                        raise ValueError("session_key")
                    session["session_key"] = str(uuid.UUID(session_key))
                except (ValueError, AttributeError) as exc:
                    raise HTTPException(400, "练习记录标识无效，未修改任何数据") from exc
                if session["session_key"] in seen_session_keys:
                    raise HTTPException(400, "备份含重复的练习记录标识，未修改任何数据")
            mode = session.get("mode", "full")
            if mode not in ("full", "redo", "wrong_redo"):
                raise HTTPException(400, "会话模式无效，未修改任何数据")
            session["mode"] = mode
            scope = _backup_json(session.get("scope_json", "[]"), list, "练习范围")
            answers = _backup_json(session.get("answers_json", "{}"), dict, "作答内容")
            revealed = _backup_json(session.get("revealed_uids", "[]"), list, "查看解析记录")
            require_uids(scope, "练习范围")
            require_uids(answers, "作答内容")
            require_uids(revealed, "查看解析记录")
            scope = list(dict.fromkeys(scope))
            # v1 backups from older builds can often recover their stable key from question UIDs.
            key = session.get("paper_key")
            if key is None:
                candidate_uids = scope or list(answers) or ([session["current_uid"]] if session.get("current_uid") else [])
                require_uids(candidate_uids, "当前题目")
                candidate_keys = {questions[uid]["paper_key"] for uid in candidate_uids}
                key = (
                    (questions[scope[0]]["paper_key"] if scope else next(iter(candidate_keys)))
                    if candidate_keys
                    else paper_ids.get(session["paper_id"])
                )
                if not scope and len(candidate_keys) > 1:
                    raise HTTPException(400, "旧备份无法确定试卷归属，未修改任何数据")
            if not isinstance(key, str) or key not in papers:
                raise HTTPException(400, "备份所需的试卷尚未导入，未修改任何数据")
            session["paper_id"] = papers[key]
            effective_scope = scope or [uid for uid, q in questions.items() if q["paper_key"] == key]
            allowed = set(effective_scope)
            if not set(answers).issubset(allowed) or not set(revealed).issubset(allowed):
                raise HTTPException(400, "作答或查看解析记录超出练习范围，未修改任何数据")
            current = session.get("current_uid")
            if current is not None and (not isinstance(current, str) or current not in allowed):
                raise HTTPException(400, "当前题目不在练习范围内，未修改任何数据")
            cleaned = {}
            for uid, answer in answers.items():
                normalized = _normalize_answer(conn, questions[uid], answer)
                if normalized is not None and normalized != "":
                    cleaned[uid] = normalized
            session["answers_json"] = json.dumps(cleaned, ensure_ascii=False)
            session["scope_json"] = json.dumps(scope)
            session["revealed_uids"] = json.dumps(list(dict.fromkeys(revealed)))
            session["elapsed_sec"] = _backup_int(session.get("elapsed_sec", 0), "练习用时")
            audio = session.get("audio_pos", 0.0)
            if isinstance(audio, bool) or not isinstance(audio, (int, float)) or not math.isfinite(audio) or audio < 0:
                raise HTTPException(400, "音频播放位置无效，未修改任何数据")
            session["audio_pos"] = _norm_audio_pos(audio)
            audio_key = session.get("audio_paper_key")
            if audio_key is not None and (
                not isinstance(audio_key, str) or audio_key not in {questions[uid]["paper_key"] for uid in allowed}
            ):
                if strict:
                    raise HTTPException(400, "音频所属试卷不在练习范围内，未修改任何数据")
                session["audio_paper_key"] = None
            for field in ("started_at", "updated_at", "submitted_at"):
                _backup_time(session.get(field), f"会话 {field}")
            session["state_revision"] = _backup_int(session.get("state_revision", 0), "保存版本")
            result = session.get("result_json")
            if bool(session.get("submitted_at")) != (result is not None):
                raise HTTPException(400, "交卷时间和结果不一致，未修改任何数据")
            if result is not None:
                _backup_result(result, effective_scope)
            session["_scope"] = allowed
            if session.get("session_key"):
                seen_session_keys.add(session["session_key"])
            prepared["sessions"].append(session)
        except HTTPException:
            if strict:
                raise
            skipped["sessions"] += 1

    for row in raw_tables["wrong_book"]:
        try:
            require_uids([row["uid"]], "wrong_book")
            row["wrong_count"] = _backup_int(row.get("wrong_count", 1), "答错次数", 1)
            if type(row.get("resolved", 0)) not in (int, bool) or row.get("resolved", 0) not in (0, 1):
                raise HTTPException(400, "错题掌握状态无效，未修改任何数据")
            if row.get("session_id") is not None:
                _backup_int(row["session_id"], "错题会话编号", 1)
            for field in ("first_wrong_at", "last_wrong_at", "updated_at"):
                _backup_time(row.get(field), f"错题 {field}")
            prepared["wrong_book"].append(row)
        except HTTPException:
            if strict:
                raise
            skipped["wrong_book"] += 1

    for row in raw_tables["favorites"]:
        try:
            require_uids([row["uid"]], "favorites")
            _backup_time(row.get("created_at"), "收藏创建时间")
            prepared["favorites"].append(row)
        except HTTPException:
            if strict:
                raise
            skipped["favorites"] += 1

    for row in raw_tables["notes"]:
        try:
            require_uids([row["uid"]], "notes")
            if not isinstance(row.get("text", ""), str) or len(row.get("text", "")) > 10000:
                raise HTTPException(400, "笔记文本无效或超过 10000 字符，未修改任何数据")
            _backup_time(row.get("updated_at"), "笔记更新时间")
            prepared["notes"].append(row)
        except HTTPException:
            if strict:
                raise
            skipped["notes"] += 1

    for row in raw_tables["manual_fixes"]:
        try:
            require_uids([row["uid"]], "manual_fixes")
            raw = row.get("value")
            value = raw
            if isinstance(raw, str):
                try:
                    value = json.loads(raw)
                except ValueError:
                    pass  # Also accept old hand-edited v1 files with an unquoted string.
            row["_value"] = _normalize_fix(conn, questions[row["uid"]], row["field"], value)
            row["value"] = json.dumps(row["_value"], ensure_ascii=False)
            _backup_time(row.get("created_at"), "人工校正更新时间")
            prepared["manual_fixes"].append(row)
        except HTTPException:
            if strict:
                raise
            skipped["manual_fixes"] += 1

    return prepared, skipped


def _session_compatible(incoming: dict, existing: dict) -> bool:
    if incoming["paper_id"] != existing["paper_id"]:
        return False
    if incoming.get("mode", "full") != (existing.get("mode") or "full"):
        return False
    try:
        inc_scope = json.loads(incoming.get("scope_json") or "[]")
        ex_scope = json.loads(existing.get("scope_json") or "[]")
    except ValueError:
        return False
    return inc_scope == ex_scope


def _session_is_newer(incoming: dict, existing: dict) -> bool:
    """Compare two sessions with the same session_key; submitted beats unsubmitted, newer timestamp wins."""
    inc_sub = bool(incoming.get("submitted_at"))
    ex_sub = bool(existing.get("submitted_at"))
    if ex_sub and not inc_sub:
        return False
    if inc_sub and not ex_sub:
        return True

    inc_ts = max(_time_number(incoming.get("updated_at")), _time_number(incoming.get("submitted_at")))
    ex_ts = max(_time_number(existing.get("updated_at")), _time_number(existing.get("submitted_at")))
    if inc_ts != ex_ts:
        return inc_ts > ex_ts

    inc_rev = int(incoming.get("state_revision") or 0)
    ex_rev = int(existing.get("state_revision") or 0)
    if inc_rev != ex_rev:
        return inc_rev > ex_rev

    if not inc_sub:
        try:
            inc_ans = len(json.loads(incoming.get("answers_json") or "{}"))
            ex_ans = len(json.loads(existing.get("answers_json") or "{}"))
        except ValueError:
            inc_ans = ex_ans = 0
        inc_prog = (inc_ans, int(incoming.get("elapsed_sec") or 0))
        ex_prog = (ex_ans, int(existing.get("elapsed_sec") or 0))
        if inc_prog != ex_prog:
            return inc_prog > ex_prog

    return False


def _union_revealed_uids(existing_raw: Any, incoming_raw: Any) -> tuple[str, bool]:
    try:
        ex_list = json.loads(existing_raw or "[]")
    except ValueError:
        ex_list = []
    try:
        inc_list = json.loads(incoming_raw or "[]")
    except ValueError:
        inc_list = []
    merged = list(dict.fromkeys([*ex_list, *inc_list]))
    return json.dumps(merged), (len(merged) > len(ex_list))


def apply_records(
    conn: sqlite3.Connection,
    prepared: dict[str, list[dict]],
    *,
    merge: bool = True,
    strict: bool = True,
) -> tuple[dict[str, int], int]:
    """Apply already-validated records inside an active BEGIN IMMEDIATE transaction."""
    counts = dict.fromkeys(PRIVATE_TABLES, 0)
    existing = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM sessions")} if merge else {}
    by_key = {row["session_key"]: row["id"] for row in existing.values() if row["session_key"]}
    legacy_identities = {_session_backup_identity(row): row["id"] for row in existing.values()}
    used_ids = set(existing)
    next_id = max([*used_ids, *(s["id"] for s in prepared["sessions"]), 0]) + 1
    session_ids: dict[int, int] = {}
    imports: list[dict] = []
    updates: list[dict] = []

    for session in prepared["sessions"]:
        old_id = session["id"]
        session_key = session.get("session_key")
        duplicate = by_key.get(session_key) if session_key else legacy_identities.get(_session_backup_identity(session))
        if duplicate is not None:
            session_ids[old_id] = duplicate
            if session_key:
                cur = existing[duplicate]
                if _session_compatible(session, cur):
                    merged_revealed, added_revealed = _union_revealed_uids(cur.get("revealed_uids"), session.get("revealed_uids"))
                    if _session_is_newer(session, cur):
                        bumped_rev = _backup_int(
                            max(int(cur.get("state_revision") or 0), int(session.get("state_revision") or 0)) + 1,
                            "合并后的保存版本",
                        )
                        updated_row = {
                            **cur,
                            "started_at": session.get("started_at") or cur.get("started_at"),
                            "updated_at": session.get("updated_at") or cur.get("updated_at"),
                            "submitted_at": session.get("submitted_at"),
                            "answers_json": session["answers_json"],
                            "current_uid": session.get("current_uid"),
                            "elapsed_sec": session["elapsed_sec"],
                            "audio_pos": session["audio_pos"],
                            "revealed_uids": merged_revealed,
                            "result_json": session.get("result_json"),
                            "audio_paper_key": session.get("audio_paper_key"),
                            "state_revision": bumped_rev,
                        }
                        existing[duplicate] = updated_row
                        updates.append(updated_row)
                    elif added_revealed:
                        bumped_rev = _backup_int(int(cur.get("state_revision") or 0) + 1, "合并后的保存版本")
                        updated_row = {**cur, "revealed_uids": merged_revealed, "state_revision": bumped_rev}
                        existing[duplicate] = updated_row
                        updates.append(updated_row)
            continue
        new_id = old_id
        if new_id in used_ids:
            new_id = next_id
            next_id += 1
        session_ids[old_id] = new_id
        session["id"] = new_id
        session["session_key"] = session_key or str(uuid.uuid4())
        used_ids.add(new_id)
        imports.append(session)

    # References follow the incoming record, even when its numeric ID collided.
    surviving_scopes = {sid: set(_scope_uids(conn, row)) for sid, row in existing.items()}
    surviving_scopes.update({s["id"]: s["_scope"] for s in imports})
    for row in prepared["wrong_book"]:
        sid = row.get("session_id")
        if sid is not None:
            if strict:
                sid = session_ids.get(sid, sid)
                row["session_id"] = sid
                if row["uid"] not in surviving_scopes.get(sid, set()):
                    raise HTTPException(400, "错题的会话引用无效或与本地编号冲突，未修改任何数据")
            else:
                mapped_sid = session_ids.get(sid)
                if mapped_sid is None or row["uid"] not in surviving_scopes.get(mapped_sid, set()):
                    row["session_id"] = None
                else:
                    row["session_id"] = mapped_sid

    previous_revisions = {row["id"]: row["state_revision"] for row in conn.execute("SELECT id, state_revision FROM sessions")}
    if not merge:
        for session in prepared["sessions"]:
            if session["id"] in previous_revisions:
                # A queued save from a page opened before replacement must conflict.
                session["state_revision"] = _backup_int(
                    max(session["state_revision"], previous_revisions[session["id"]]) + 1,
                    "恢复后的保存版本",
                )
        conn.execute("DELETE FROM wrong_book")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM favorites")
        conn.execute("DELETE FROM notes")
        conn.execute("DELETE FROM text_marks")
        conn.execute("DELETE FROM coach_words")

    for u in updates:
        conn.execute(
            "UPDATE sessions SET started_at=?, updated_at=?, submitted_at=?, answers_json=?, "
            "current_uid=?, elapsed_sec=?, audio_pos=?, revealed_uids=?, result_json=?, "
            "audio_paper_key=?, state_revision=?, state_client_id=NULL, state_client_revision=0 WHERE id=?",
            (
                u.get("started_at"), u.get("updated_at"), u.get("submitted_at"),
                u["answers_json"], u.get("current_uid"), u["elapsed_sec"], u["audio_pos"],
                u["revealed_uids"], u.get("result_json"), u.get("audio_paper_key"),
                u["state_revision"], u["id"],
            ),
        )
        counts["sessions"] += 1

    for s in imports:
        conn.execute(
            "INSERT INTO sessions(id, paper_id, mode, started_at, updated_at, submitted_at, "
            "answers_json, current_uid, elapsed_sec, audio_pos, revealed_uids, result_json, scope_json, "
            "audio_paper_key, state_revision, session_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                s["id"], s["paper_id"], s.get("mode", "full"),
                s.get("started_at"), s.get("updated_at"), s.get("submitted_at"),
                s["answers_json"], s.get("current_uid"), s["elapsed_sec"], s["audio_pos"],
                s["revealed_uids"], s.get("result_json"), s["scope_json"],
                s.get("audio_paper_key"), s["state_revision"], s["session_key"],
            ),
        )
        counts["sessions"] += 1

    for row in prepared["wrong_book"]:
        current = conn.execute("SELECT * FROM wrong_book WHERE uid=?", (row["uid"],)).fetchone()
        incoming_time = row.get("updated_at") or row.get("last_wrong_at")
        if current is None:
            conn.execute(
                "INSERT INTO wrong_book(uid, session_id, wrong_count, first_wrong_at, last_wrong_at, resolved, updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    row["uid"], row.get("session_id"), row["wrong_count"], row.get("first_wrong_at"),
                    row.get("last_wrong_at"), int(row.get("resolved", 0)), incoming_time,
                ),
            )
            counts["wrong_book"] += 1
        else:
            values = dict(current)
            values["wrong_count"] = max(current["wrong_count"], row["wrong_count"])
            if _time_number(row.get("last_wrong_at")) > _time_number(current["last_wrong_at"]):
                values.update(last_wrong_at=row.get("last_wrong_at"), session_id=row.get("session_id"))
            if row.get("first_wrong_at") and (
                not current["first_wrong_at"]
                or _time_number(row["first_wrong_at"]) < _time_number(current["first_wrong_at"])
            ):
                values["first_wrong_at"] = row["first_wrong_at"]
            if _time_number(incoming_time) > _time_number(current["updated_at"] or current["last_wrong_at"]):
                values.update(resolved=int(row.get("resolved", 0)), updated_at=incoming_time)
            if values != dict(current):
                conn.execute(
                    "UPDATE wrong_book SET session_id=:session_id, wrong_count=:wrong_count, first_wrong_at=:first_wrong_at, "
                    "last_wrong_at=:last_wrong_at, resolved=:resolved, updated_at=:updated_at WHERE uid=:uid",
                    values,
                )
                counts["wrong_book"] += 1

    for row in prepared["favorites"]:
        counts["favorites"] += conn.execute(
            "INSERT OR IGNORE INTO favorites(uid, created_at) VALUES(?,?)",
            (row["uid"], row.get("created_at")),
        ).rowcount

    for row in prepared["notes"]:
        current = conn.execute("SELECT updated_at FROM notes WHERE uid=?", (row["uid"],)).fetchone()
        if current is not None and _time_number(row.get("updated_at")) <= _time_number(current["updated_at"]):
            continue
        conn.execute(
            "INSERT INTO notes(uid, text, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(uid) DO UPDATE SET text=excluded.text, updated_at=excluded.updated_at",
            (row["uid"], row.get("text", ""), row.get("updated_at")),
        )
        counts["notes"] += 1

    for card in prepared["coach_words"]:
        current = conn.execute("SELECT stage,due FROM coach_words WHERE exam=? AND word=?",
                               (card["exam"], card["word"])).fetchone()
        # Compare actual rating times rather than next due dates: forgetting shortens the interval.
        if current and current["due"] - REVIEW_DELAYS[current["stage"]] >= card["due"] - REVIEW_DELAYS[card["stage"]]:
            continue
        conn.execute("INSERT OR REPLACE INTO coach_words(exam,word,stage,due) VALUES(:exam,:word,:stage,:due)", card)
        counts["coach_words"] += 1

    for mark in prepared["text_marks"]:
        counts["text_marks"] += conn.execute(
            "INSERT OR IGNORE INTO text_marks(id,paper_key,section,passage_index,start_offset,end_offset,text,created_at) "
            "VALUES(:id,:paper_key,:section,:passage_index,:start_offset,:end_offset,:text,:created_at)",
            mark,
        ).rowcount

    retained_fixes = {(row["uid"], row["field"]) for row in conn.execute("SELECT uid, field FROM manual_fixes")}
    for fx in prepared["manual_fixes"]:
        current = conn.execute(
            "SELECT created_at FROM manual_fixes WHERE uid=? AND field=?",
            (fx["uid"], fx["field"]),
        ).fetchone()
        if current is not None and _time_number(fx.get("created_at")) <= _time_number(current["created_at"]):
            continue
        conn.execute(
            "INSERT INTO manual_fixes(uid, field, value, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(uid, field) DO UPDATE SET value=excluded.value, created_at=excluded.created_at",
            (fx["uid"], fx["field"], fx["value"], fx.get("created_at")),
        )
        conn.execute(f"UPDATE questions SET {fx['field']}=?, manual_locked=1 WHERE uid=?", (fx["_value"], fx["uid"]))
        retained_fixes.discard((fx["uid"], fx["field"]))
        counts["manual_fixes"] += 1

    return counts, len(retained_fixes)


def _record_merged_source(conn: sqlite3.Connection, source_path: Path, content_hash: str) -> None:
    merged_sources = _meta_json_get(conn, "auto_merged_sources", {})
    if not isinstance(merged_sources, dict):
        merged_sources = {}
    key = _norm_path_key(source_path)
    prev = merged_sources.get(key) if isinstance(merged_sources.get(key), dict) else {}
    hashes = list(prev.get("content_hashes") or [])
    if prev.get("content_hash") and prev["content_hash"] not in hashes:
        hashes.append(prev["content_hash"])
    if content_hash not in hashes:
        hashes.append(content_hash)
    merged_sources[key] = {
        "path": str(Path(source_path).resolve()),
        "content_hash": content_hash,
        "content_hashes": hashes[-10:],
        "merged_at": datetime.now().isoformat(timespec="seconds"),
    }
    _meta_set(conn, "auto_merged_sources", json.dumps(merged_sources, ensure_ascii=False))


def merge_sqlite_db(
    source_path: Path,
    target_path: Path | None = None,
    *,
    merge: bool = True,
    create_backup: bool = True,
    backup_prefix: str = "db-import",
    source_resource_root: Path | None = None,
    target_resource_root: Path | None = None,
    record_merged_meta: bool = False,
    copy_media: bool = True,
    preloaded_payload: dict[str, Any] | None = None,
    reject_source_symlink: bool = True,
) -> dict[str, Any]:
    """Read a source SQLite DB safely (read-only snapshot) and atomically merge/replace into target DB."""
    target = (target_path or db.DB_PATH).resolve()
    if preloaded_payload is not None:
        payload = preloaded_payload
    else:
        with open_readonly_snapshot(source_path, target, reject_source_symlink=reject_source_symlink) as src_conn:
            payload = extract_sqlite_payload(src_conn)

    if merge and payload["personal_count"] == 0 and payload["byo_count"] == 0:
        return {
            "ok": True,
            "source_type": "sqlite",
            "imported": {t: 0 for t in (*PRIVATE_TABLES, "byo_packs")},
            "skipped": dict.fromkeys(PRIVATE_TABLES, 0),
            "retained_manual_fixes": 0,
            "backup_file": None,
            "content_hash": payload["content_hash"],
            "personal_count": 0,
            "byo_count": 0,
            "migrated_byo_keys": [],
            "media_copied": 0,
        }

    conn = _connect_target(target)
    backup_path: Path | None = None
    migrated_byo_keys: list[str] = []
    try:
        if create_backup and (_has_personal_data(conn) or backup_prefix == "db-import"):
            backup_path = _create_db_backup(conn, target, backup_prefix)
        conn.execute("BEGIN IMMEDIATE")
        byo_imported, migrated_byo_keys = migrate_byo_packs(conn, payload["byo_packs"])
        prepared, skipped = prepare_records(conn, payload["data"], strict=False)
        counts, retained_manual_fixes = apply_records(conn, prepared, merge=merge, strict=False)
        counts["byo_packs"] = byo_imported
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("合并后外键校验未通过，已回滚")
        if record_merged_meta:
            _record_merged_source(conn, source_path, payload["content_hash"])
        conn.commit()
    except Exception:
        conn.rollback()
        if backup_path is not None:
            try:
                backup_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        conn.close()

    media_copied = 0
    if copy_media and migrated_byo_keys and source_resource_root is not None:
        dst_root = target_resource_root if target_resource_root is not None else get_root()
        media_copied = copy_byo_media(migrated_byo_keys, source_resource_root, dst_root)

    return {
        "ok": True,
        "source_type": "sqlite",
        "imported": counts,
        "skipped": skipped,
        "retained_manual_fixes": retained_manual_fixes,
        "backup_file": str(backup_path) if backup_path is not None else None,
        "content_hash": payload["content_hash"],
        "personal_count": payload["personal_count"],
        "byo_count": payload["byo_count"],
        "migrated_byo_keys": migrated_byo_keys,
        "media_copied": media_copied,
    }


# ---------------------------------------------------------------------------
# User-level installation registry & bounded legacy discovery
# ---------------------------------------------------------------------------

def get_install_registry_path() -> Path:
    override = os.environ.get("CET_INSTALL_REGISTRY_PATH")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "CET-Practice" / "known-installs.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CET-Practice" / "known-installs.json"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    return base / "cet-practice" / "known-installs.json"


def load_registry(registry_path: Path | None = None) -> list[dict[str, Any]]:
    path = registry_path or get_install_registry_path()
    if not path.is_file() or _is_symlink_or_junction(path):
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("installs"), list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw["installs"]:
        if not isinstance(item, dict):
            continue
        db_p = item.get("db_path")
        if not isinstance(db_p, str) or _is_unsafe_raw_path(db_p):
            continue
        entry = {"db_path": db_p.strip()}
        for k in ("home", "user_root", "settings_path"):
            v = item.get(k)
            if isinstance(v, str) and not _is_unsafe_raw_path(v):
                entry[k] = v.strip()
        for k in ("app_version", "audio_edition", "last_seen"):
            v = item.get(k)
            if isinstance(v, str):
                entry[k] = v
        cleaned.append(entry)
    return cleaned


def register_current_install(
    db_path: Path,
    home: Path,
    user_root: Path,
    settings_path: Path,
    *,
    registry_path: Path | None = None,
) -> None:
    path = registry_path or get_install_registry_path()
    try:
        existing = load_registry(path)
        cur_key = _norm_path_key(db_path)
        now = datetime.now().isoformat(timespec="seconds")
        entry = {
            "home": str(home.resolve()),
            "user_root": str(user_root.resolve()),
            "db_path": str(db_path.resolve()),
            "settings_path": str(settings_path.resolve()),
            "app_version": APP_VERSION,
            "audio_edition": get_audio_edition(),
            "last_seen": now,
        }
        deduped: dict[str, dict[str, Any]] = {}
        for item in existing:
            k = _norm_path_key(item["db_path"])
            deduped[k] = item
        deduped[cur_key] = entry
        ordered = sorted(deduped.values(), key=lambda x: _time_number(x.get("last_seen")), reverse=True)[:MAX_REGISTRY_ENTRIES]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps({"version": 1, "installs": ordered}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        logger.debug("Skipping install registry update at %s: %s", path, exc)


def _has_app_marker(folder: Path) -> bool:
    for marker in _APP_MARKERS:
        if (folder / marker).exists():
            return True
    if (folder / "data" / "import-report.json").is_file() or (folder / "data" / "server.json").is_file():
        return True
    return False


def _should_skip_dir(name: str) -> bool:
    low = name.lower()
    return not name or name.startswith(".") or low in _SKIP_DIR_NAMES


def _iter_subdirs_prioritized(directory: Path, deadline: float, max_entries: int = MAX_ENTRIES_PER_DIR) -> list[Path]:
    if time.monotonic() > deadline or not directory.is_dir():
        return []
    priority: list[Path] = []
    regular: list[Path] = []
    seen = 0
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if time.monotonic() > deadline or seen >= max_entries:
                    break
                seen += 1
                if _should_skip_dir(entry.name):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                p = Path(entry.path)
                if _is_symlink_or_junction(p):
                    continue
                if _PRIORITY_DIR_RE.search(entry.name):
                    priority.append(p)
                else:
                    regular.append(p)
    except OSError:
        return []
    return priority + regular


def _collect_sibling_candidates(home: Path, search_roots: list[Path] | None = None) -> list[dict[str, Any]]:
    deadline = time.monotonic() + MAX_DISCOVERY_SEC
    found: list[dict[str, Any]] = []
    seen_dirs: set[str] = set()

    def check_install_dir(candidate_home: Path) -> None:
        if _is_symlink_or_junction(candidate_home):
            return
        k = _norm_path_key(candidate_home)
        if k in seen_dirs:
            return
        seen_dirs.add(k)
        data_dir = candidate_home / "data"
        if _is_symlink_or_junction(data_dir) or not data_dir.is_dir():
            return
        db_file = data_dir / "cet6.db"
        if _is_symlink_or_junction(db_file) or not db_file.is_file():
            return
        if not _has_app_marker(candidate_home):
            if not _PRIORITY_DIR_RE.search(candidate_home.name):
                return
        found.append({
            "db_path": db_file.resolve(),
            "home": candidate_home.resolve(),
            "user_root": candidate_home.resolve(),
            "settings_path": (candidate_home / "settings.json").resolve(),
            "source_type": "sibling",
            "app_version": None,
        })

    if search_roots is not None:
        for root in search_roots:
            if time.monotonic() > deadline:
                break
            check_install_dir(root)
            for sub in _iter_subdirs_prioritized(root, deadline):
                check_install_dir(sub)
                if _PRIORITY_DIR_RE.search(sub.name):
                    for nested in _iter_subdirs_prioritized(sub, deadline, max_entries=20):
                        check_install_dir(nested)
        return found

    parent = home.parent
    if parent != home:
        for sibling in _iter_subdirs_prioritized(parent, deadline):
            if _is_same_path(sibling, home):
                continue
            check_install_dir(sibling)
            if _PRIORITY_DIR_RE.search(sibling.name):
                for nested in _iter_subdirs_prioritized(sibling, deadline, max_entries=20):
                    check_install_dir(nested)

    grandparent = parent.parent
    if grandparent != parent and grandparent.parent != grandparent:
        for wrapper in _iter_subdirs_prioritized(grandparent, deadline):
            if _is_same_path(wrapper, parent):
                continue
            check_install_dir(wrapper)
            if _PRIORITY_DIR_RE.search(wrapper.name):
                for nested in _iter_subdirs_prioritized(wrapper, deadline, max_entries=20):
                    check_install_dir(nested)
            else:
                direct_nested = wrapper / "CET-Practice"
                if direct_nested.is_dir() and not _is_symlink_or_junction(direct_nested):
                    check_install_dir(direct_nested)

    return found


def _validated_resource_dir(raw: Any, source_home: Path) -> Path | None:
    if not isinstance(raw, str) or _is_unsafe_raw_path(raw):
        return None
    try:
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute():
            p = source_home / p
        if _is_symlink_or_junction(p):
            return None
        resolved = p.resolve()
        if not resolved.is_dir() or _is_symlink_or_junction(resolved):
            return None
        # Reject filesystem roots (e.g. C:\ or /) and user profile root.
        if resolved.parent == resolved:
            return None
        try:
            if _is_same_path(resolved, Path.home()):
                return None
        except OSError:
            pass
        return resolved
    except (OSError, ValueError):
        return None


def _source_resource_root(source_home: Path, source_settings_path: Path) -> Path | None:
    saved = _read_settings_json(source_settings_path)
    raw = saved.get("resource_directory")
    if isinstance(raw, str) and raw.strip():
        validated = _validated_resource_dir(raw, source_home)
        if validated is not None:
            return validated
    default_res = source_home / "resources"
    if not _is_symlink_or_junction(default_res) and default_res.is_dir():
        return default_res.resolve()
    return None


def _read_settings_json(path: Path) -> dict[str, Any]:
    if _is_symlink_or_junction(path) or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _dir_has_bundled_audio(directory: Path) -> bool:
    """Check whether resources/ contains real bundled audio/files, ignoring BYO packs/."""
    if not directory.is_dir() or _is_symlink_or_junction(directory):
        return False
    try:
        for root_str, dirs, files in os.walk(directory, followlinks=False):
            if _is_same_path(Path(root_str), directory):
                dirs[:] = [d for d in dirs if d.lower() != "packs" and not _is_symlink_or_junction(Path(root_str) / d)]
            else:
                dirs[:] = [d for d in dirs if not _is_symlink_or_junction(Path(root_str) / d)]
            if files:
                return True
    except OSError:
        return False
    return False


def carry_over_settings(
    source_home: Path,
    source_settings_path: Path,
    target_home: Path,
    target_settings_path: Path,
) -> list[str]:
    """Carry over valid audio/PDF resource paths from an older install when target has none set."""
    src_saved = _read_settings_json(source_settings_path)
    dst_saved = _read_settings_json(target_settings_path)
    migrated: list[str] = []

    new_root: Path | None = None
    new_audio_edition: str | None = None
    new_pdf_root: Path | None = ...  # type: ignore[assignment]

    dst_res_raw = str(dst_saved.get("resource_directory") or "").strip()
    target_has_explicit_res = bool(dst_res_raw and dst_res_raw != "resources")
    target_bundled_res = (target_home / "resources").resolve()
    target_has_bundled_audio = _dir_has_bundled_audio(target_bundled_res)

    if not target_has_explicit_res:
        src_res_raw = str(src_saved.get("resource_directory") or "").strip()
        candidate_res: Path | None = None
        if src_res_raw and src_res_raw != "resources":
            resolved = _validated_resource_dir(src_res_raw, source_home)
            if resolved is not None and not _is_same_path(resolved, target_bundled_res):
                candidate_res = resolved
        elif not target_has_bundled_audio:
            src_default = source_home / "resources"
            if (
                not _is_symlink_or_junction(src_default)
                and _dir_has_bundled_audio(src_default)
                and not _is_same_path(src_default, target_bundled_res)
            ):
                candidate_res = src_default.resolve()

        if candidate_res is not None:
            dst_saved["resource_directory"] = str(candidate_res)
            new_root = candidate_res
            new_audio_edition = "WithAudio"
            migrated.append("resource_directory")

    dst_pdf_raw = str(dst_saved.get("pdf_resource_directory") or "").strip()
    if not dst_pdf_raw:
        src_pdf_raw = str(src_saved.get("pdf_resource_directory") or "").strip()
        if src_pdf_raw:
            resolved_pdf = _validated_resource_dir(src_pdf_raw, source_home)
            if resolved_pdf is not None:
                dst_saved["pdf_resource_directory"] = str(resolved_pdf)
                new_pdf_root = resolved_pdf
                migrated.append("pdf_resource_directory")

    if migrated:
        try:
            _write_settings_json(target_settings_path, dst_saved)
            set_runtime_paths(root=new_root, pdf_root=new_pdf_root, audio_edition=new_audio_edition)
        except OSError as exc:
            logger.warning("Failed to write migrated settings to %s: %s", target_settings_path, exc)
            return []
    return migrated


def _get_merged_hashes(target_db_path: Path) -> set[str]:
    if not target_db_path.is_file():
        return set()
    conn = _connect_target(target_db_path)
    try:
        raw = _meta_json_get(conn, "auto_merged_sources", {})
        if not isinstance(raw, dict):
            return set()
        hashes: set[str] = set()
        for item in raw.values():
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("content_hash"), str):
                hashes.add(item["content_hash"])
            for h in item.get("content_hashes") or []:
                if isinstance(h, str):
                    hashes.add(h)
        return hashes
    finally:
        conn.close()


def _collect_candidate_entries(
    target: Path,
    app_home: Path,
    u_root: Path,
    *,
    search_roots: list[Path] | None = None,
    include_registry: bool = True,
    registry_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Collect deduplicated, symlink/UNC-checked candidate DB paths without opening SQLite yet."""
    raw_candidates: list[dict[str, Any]] = []
    if include_registry:
        for item in load_registry(registry_path):
            try:
                db_file = Path(item["db_path"])
                if _is_symlink_or_junction(db_file) or _is_symlink_or_junction(db_file.parent) or not db_file.is_file():
                    continue
                item_home = Path(item["home"]) if item.get("home") else db_file.parent.parent
                item_user_root = Path(item["user_root"]) if item.get("user_root") else db_file.parent.parent
                item_settings = Path(item["settings_path"]) if item.get("settings_path") else (item_user_root / "settings.json")
                if _is_symlink_or_junction(item_home) or _is_symlink_or_junction(item_settings):
                    continue
                raw_candidates.append({
                    "db_path": db_file.resolve(),
                    "home": item_home.resolve(),
                    "user_root": item_user_root.resolve(),
                    "settings_path": item_settings.resolve(),
                    "source_type": "registry",
                    "app_version": item.get("app_version"),
                })
            except (OSError, TypeError, ValueError):
                continue

    if search_roots is not None or _is_same_path(u_root, app_home):
        raw_candidates.extend(_collect_sibling_candidates(app_home, search_roots=search_roots))

    deduped: dict[str, dict[str, Any]] = {}
    for cand in raw_candidates:
        db_file: Path = cand["db_path"]
        if _is_same_path(db_file, target):
            continue
        norm_key = _norm_path_key(db_file)
        if norm_key in deduped:
            if cand["source_type"] == "registry" and deduped[norm_key]["source_type"] != "registry":
                deduped[norm_key] = cand
            continue
        deduped[norm_key] = cand
    return deduped


def discover_candidate_dbs(
    target_db_path: Path | None = None,
    home: Path | None = None,
    user_root: Path | None = None,
    *,
    search_roots: list[Path] | None = None,
    include_registry: bool = True,
    registry_path: Path | None = None,
    include_payload: bool = False,
    total_timeout_sec: float = MAX_TOTAL_DISCOVERY_SEC,
) -> list[dict[str, Any]]:
    """Discover other CET-Practice databases with non-empty personal records or BYO packs, oldest-to-newest."""
    target = (target_db_path or db.DB_PATH).resolve()
    app_home = (home or Path(os.environ.get("CET6_APP_HOME") or os.environ.get("CET6_PROJECT_DIR") or get_project())).resolve()
    u_root = (user_root or Path(os.environ.get("CET6_USER_ROOT") or target.parent.parent)).resolve()

    deduped = _collect_candidate_entries(
        target,
        app_home,
        u_root,
        search_roots=search_roots,
        include_registry=include_registry,
        registry_path=registry_path,
    )
    merged_hashes = _get_merged_hashes(target)
    deadline = time.monotonic() + total_timeout_sec

    validated: list[dict[str, Any]] = []
    for cand in deduped.values():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            logger.debug("Discovery budget reached; skipping remaining candidates")
            break
        db_file = cand["db_path"]
        try:
            with open_readonly_snapshot(
                db_file,
                target,
                reject_source_symlink=True,
                fast_ro_when_no_sidecar=True,
                timeout_sec=min(remaining, 2.0),
            ) as src_conn:
                payload = extract_sqlite_payload(src_conn)
        except Exception as exc:
            logger.debug("Skipping candidate DB %s: %s", db_file, exc)
            continue
        if payload["personal_count"] == 0 and payload["byo_count"] == 0:
            continue
        try:
            mtime = db_file.stat().st_mtime
        except OSError:
            mtime = 0.0
        already_merged = payload["content_hash"] in merged_hashes
        item = {
            **cand,
            "counts": payload["counts"],
            "personal_count": payload["personal_count"],
            "byo_count": payload["byo_count"],
            "content_hash": payload["content_hash"],
            "latest_timestamp": payload["latest_timestamp"],
            "mtime": mtime,
            "already_merged": already_merged,
        }
        if include_payload:
            item["_payload"] = payload
        validated.append(item)

    # Order oldest-to-newest so newer records/settings naturally win.
    validated.sort(key=lambda c: (_time_number(c["latest_timestamp"]), c["mtime"]))
    return validated


def run_startup_auto_merge(
    db_path: Path | None = None,
    *,
    home: Path | None = None,
    user_root: Path | None = None,
    settings_path: Path | None = None,
    search_roots: list[Path] | None = None,
    registry_path: Path | None = None,
    force_enable: bool = False,
) -> dict[str, Any] | None:
    """Register current install and, on a fresh empty DB, auto-merge prior installations' records."""
    if not force_enable and os.environ.get("CET_AUTO_MERGE") != "1":
        return None

    target = (db_path or db.DB_PATH).resolve()
    app_home = (home or Path(os.environ.get("CET6_APP_HOME") or os.environ.get("CET6_PROJECT_DIR") or get_project())).resolve()
    u_root = (user_root or Path(os.environ.get("CET6_USER_ROOT") or target.parent.parent)).resolve()
    s_path = (settings_path or get_settings_path()).resolve()

    register_current_install(target, app_home, u_root, s_path, registry_path=registry_path)

    conn = _connect_target(target)
    try:
        already_done = _meta_get(conn, "auto_merge_initial_done") == "1"
        has_data = _has_personal_data(conn)
        if already_done or has_data:
            if not already_done:
                _meta_set(conn, "auto_merge_initial_done", "1")
                conn.commit()
            return None
    finally:
        conn.close()

    candidates = discover_candidate_dbs(
        target,
        app_home,
        u_root,
        search_roots=search_roots,
        include_registry=True,
        registry_path=registry_path,
        include_payload=True,
    )
    unmerged = [c for c in candidates if not c["already_merged"]]

    # Collapse duplicate content_hash copies (preferring the newest copy's folder/settings),
    # while keeping oldest-to-newest ordering across distinct content hashes.
    newest_by_hash: dict[str, dict[str, Any]] = {}
    for cand in unmerged:
        newest_by_hash[cand["content_hash"]] = cand
    deduped_unmerged = [cand for cand in unmerged if newest_by_hash.get(cand["content_hash"]) is cand]

    totals = {t: 0 for t in (*PRIVATE_TABLES, "byo_packs")}
    skipped_totals = dict.fromkeys(PRIVATE_TABLES, 0)
    merged_sources_report: list[dict[str, Any]] = []
    merged_candidates_ok: list[tuple[dict[str, Any], dict[str, Any]]] = []
    seen_hashes: set[str] = set()

    for cand in deduped_unmerged:
        if cand["content_hash"] in seen_hashes:
            continue
        try:
            res = merge_sqlite_db(
                cand["db_path"],
                target,
                merge=True,
                create_backup=False,
                backup_prefix="auto-merge",
                record_merged_meta=True,
                copy_media=False,
                preloaded_payload=cand.get("_payload"),
            )
            seen_hashes.add(cand["content_hash"])
            for k in totals:
                totals[k] += int(res["imported"].get(k, 0))
            for k in skipped_totals:
                skipped_totals[k] += int(res["skipped"].get(k, 0))
            merged_sources_report.append({
                "path": str(cand["home"]),
                "db_path": str(cand["db_path"]),
                "source_type": cand["source_type"],
                "imported": res["imported"],
                "skipped": res["skipped"],
            })
            merged_candidates_ok.append((cand, res))
        except Exception as exc:
            logger.warning("Auto-merge skipped %s due to error: %s", cand["db_path"], exc)

    # Carry over settings BEFORE copying BYO media so target get_root() is finalized first
    # and BYO files don't poison target_has_bundled_audio.
    settings_migrated: list[str] = []
    for cand, res in reversed(merged_candidates_ok):
        if cand["source_type"] != "registry" and sum(res["imported"].values()) == 0:
            continue
        migrated = carry_over_settings(cand["home"], cand["settings_path"], app_home, s_path)
        for key in migrated:
            if key not in settings_migrated:
                settings_migrated.append(key)

    final_root = get_root()
    for cand, res in merged_candidates_ok:
        migrated_keys = res.get("migrated_byo_keys") or []
        if migrated_keys:
            copy_byo_media(migrated_keys, _source_resource_root(cand["home"], cand["settings_path"]), final_root)

    total_imported = sum(totals.values())
    notice: dict[str, Any] | None = None
    if total_imported > 0 or settings_migrated:
        notice = {
            "id": str(uuid.uuid4()),
            "merged_at": datetime.now().isoformat(timespec="seconds"),
            "dismissed": False,
            "sources": merged_sources_report,
            "totals": totals,
            "skipped": skipped_totals,
            "skipped_total": sum(skipped_totals.values()),
            "settings_migrated": settings_migrated,
        }

    # If unmerged candidates existed and ALL of them failed transiently, leave auto_merge_initial_done
    # unset so the next launch on an still-empty DB can retry.
    all_failed = bool(deduped_unmerged) and not merged_candidates_ok
    if not all_failed or notice is not None:
        conn = _connect_target(target)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if not all_failed:
                _meta_set(conn, "auto_merge_initial_done", "1")
            if notice is not None:
                _meta_set(conn, "auto_merge_notice", json.dumps(notice, ensure_ascii=False))
            conn.commit()
        finally:
            conn.close()

    register_current_install(target, app_home, u_root, s_path, registry_path=registry_path)
    return notice


def get_auto_merge_notice(db_path: Path | None = None) -> dict[str, Any] | None:
    target = (db_path or db.DB_PATH).resolve()
    conn = _connect_target(target)
    try:
        notice = _meta_json_get(conn, "auto_merge_notice", None)
        if not isinstance(notice, dict) or notice.get("dismissed"):
            return None
        return notice
    finally:
        conn.close()


def dismiss_auto_merge_notice(db_path: Path | None = None) -> bool:
    target = (db_path or db.DB_PATH).resolve()
    conn = _connect_target(target)
    try:
        notice = _meta_json_get(conn, "auto_merge_notice", None)
        if isinstance(notice, dict):
            notice["dismissed"] = True
            _meta_set(conn, "auto_merge_notice", json.dumps(notice, ensure_ascii=False))
            conn.commit()
            return True
        return False
    finally:
        conn.close()


def merge_discovered_source(
    source_db_path: str,
    *,
    merge: bool = True,
    db_path: Path | None = None,
    home: Path | None = None,
    user_root: Path | None = None,
    settings_path: Path | None = None,
    search_roots: list[Path] | None = None,
    registry_path: Path | None = None,
) -> dict[str, Any]:
    """Safely merge a discovered installation verified against the server's own discovery list."""
    target = (db_path or db.DB_PATH).resolve()
    app_home = (home or Path(os.environ.get("CET6_APP_HOME") or os.environ.get("CET6_PROJECT_DIR") or get_project())).resolve()
    u_root = (user_root or Path(os.environ.get("CET6_USER_ROOT") or target.parent.parent)).resolve()
    s_path = (settings_path or get_settings_path()).resolve()

    if _is_unsafe_raw_path(source_db_path):
        raise HTTPException(404, "未在可合并的本机旧版本列表中找到该数据库，请改用手动上传 .db 文件")

    # Authorize against collected candidate paths without opening every other DB on disk.
    deduped = _collect_candidate_entries(
        target,
        app_home,
        u_root,
        search_roots=search_roots,
        include_registry=True,
        registry_path=registry_path,
    )
    want_key = _norm_path_key(source_db_path)
    matched = deduped.get(want_key)
    if matched is None:
        raise HTTPException(404, "未在可合并的本机旧版本列表中找到该数据库，请改用手动上传 .db 文件")

    res = merge_sqlite_db(
        matched["db_path"],
        target,
        merge=merge,
        create_backup=True,
        backup_prefix="db-import",
        record_merged_meta=True,
        copy_media=False,
    )
    settings_migrated: list[str] = []
    if matched["source_type"] == "registry" or sum(res["imported"].values()) > 0:
        settings_migrated = carry_over_settings(matched["home"], matched["settings_path"], app_home, s_path)
    migrated_keys = res.get("migrated_byo_keys") or []
    if migrated_keys:
        res["media_copied"] = copy_byo_media(
            migrated_keys,
            _source_resource_root(matched["home"], matched["settings_path"]),
            get_root(),
        )
    res["settings_migrated"] = settings_migrated
    res["source_home"] = str(matched["home"])
    return res
