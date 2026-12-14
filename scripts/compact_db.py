"""Safely compact a SQLite question bank or user database by stripping unused kaoyan_canonical.document_json.

Checks PRAGMA integrity_check and foreign_key_check before and after compaction,
verifies identical row counts for all private tables and kaoyan_canonical, and
preserves journal_mode (e.g. DELETE for seed DBs, WAL checkpoint TRUNCATE for WAL DBs).
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

PRIVATE_TABLES = ("sessions", "wrong_book", "favorites", "notes", "text_marks", "manual_fixes")
CHECKED_TABLES = (*PRIVATE_TABLES, "kaoyan_canonical", "papers", "questions", "section_materials", "materials")


def _existing_tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _row_counts(conn: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def _check_integrity(conn: sqlite3.Connection, phase: str) -> None:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"[{phase}] PRAGMA integrity_check failed: {integrity}")
    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_errors:
        raise RuntimeError(f"[{phase}] PRAGMA foreign_key_check failed: {len(fk_errors)} violation(s)")


def _db_total_bytes(db_path: Path) -> int:
    total = db_path.stat().st_size
    for suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(db_path.name + suffix)
        if sidecar.is_file():
            total += sidecar.stat().st_size
    return total


def compact_database(db_path: Path, backup_dir: Path | None = None) -> tuple[int, int, int]:
    """Strip kaoyan_canonical.document_json to '{}' and VACUUM safely.

    Returns (before_bytes, after_bytes, updated_canonical_rows).
    """
    if not db_path.is_file():
        raise FileNotFoundError(f"数据库不存在: {db_path}")

    before_bytes = _db_total_bytes(db_path)

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        _check_integrity(conn, "pre-check")

        present = _existing_tables(conn)
        tables_to_verify = [t for t in CHECKED_TABLES if t in present]
        before_counts = _row_counts(conn, tables_to_verify)

        if backup_dir is not None:
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_path = backup_dir / f"{db_path.stem}-before-compact-{stamp}{db_path.suffix}"
            with closing(sqlite3.connect(backup_path)) as backup_conn:
                conn.backup(backup_conn)
            print(f"已备份至: {backup_path}")

        updated = 0
        if "kaoyan_canonical" in present:
            cur = conn.execute("UPDATE kaoyan_canonical SET document_json='{}' WHERE document_json != '{}'")
            updated = cur.rowcount
            conn.commit()

        conn.execute("VACUUM")
        if str(journal_mode).lower() == "wal":
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        _check_integrity(conn, "post-check")
        after_counts = _row_counts(conn, tables_to_verify)
        if before_counts != after_counts:
            raise RuntimeError(f"Row counts changed during compaction: before={before_counts}, after={after_counts}")

        after_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        if str(journal_mode).lower() == "delete" and str(after_mode).lower() != "delete":
            raise RuntimeError(f"journal_mode changed unexpectedly: {journal_mode} -> {after_mode}")

    after_bytes = _db_total_bytes(db_path)
    return before_bytes, after_bytes, updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="SQLite 数据库文件路径")
    parser.add_argument("--backup-dir", type=Path, default=None, help="压缩前在线备份输出目录（可选）")
    args = parser.parse_args(argv)

    before_bytes, after_bytes, updated = compact_database(args.db, backup_dir=args.backup_dir)
    before_mib = before_bytes / (1024 * 1024)
    after_mib = after_bytes / (1024 * 1024)
    saved_mib = (before_bytes - after_bytes) / (1024 * 1024)
    print(
        f"压缩完成: {args.db} | kaoyan_canonical 更新 {updated} 行 | "
        f"{before_mib:.2f} MiB -> {after_mib:.2f} MiB (减少 {saved_mib:.2f} MiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
