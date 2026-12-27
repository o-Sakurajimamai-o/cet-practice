"""SQLite 数据库 schema 与连接管理（个人刷题网站后端）。"""
from __future__ import annotations

import sqlite3
import os
import uuid
from pathlib import Path

DB_PATH = Path(os.environ.get("CET6_DB_PATH", Path(__file__).resolve().parents[2] / "data" / "cet6.db"))

REVIEW_DELAYS = (600, 86400, 3*86400, 7*86400, 14*86400, 30*86400)

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS coach_words (
    exam TEXT NOT NULL,
    word TEXT NOT NULL,
    stage INTEGER NOT NULL CHECK(stage BETWEEN 0 AND 5),
    due INTEGER NOT NULL,
    PRIMARY KEY(exam, word)
);
CREATE TABLE IF NOT EXISTS text_marks (
    id TEXT PRIMARY KEY,
    paper_key TEXT NOT NULL,
    section TEXT NOT NULL,
    passage_index INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY,
    paper_key TEXT UNIQUE NOT NULL,      -- 例: 2023-06-1
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    set_no INTEGER NOT NULL,
    has_listening INTEGER NOT NULL DEFAULT 0,
    has_cloze INTEGER NOT NULL DEFAULT 0,
    has_matching INTEGER NOT NULL DEFAULT 0,
    has_reading1 INTEGER NOT NULL DEFAULT 0,
    has_reading2 INTEGER NOT NULL DEFAULT 0,
    has_writing INTEGER NOT NULL DEFAULT 0,
    has_translation INTEGER NOT NULL DEFAULT 0,
    audio_path TEXT,                     -- 相对题库根目录
    import_version TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id),
    section TEXT NOT NULL,               -- listening/cloze/matching/reading1/reading2/writing/translation/full
    kind TEXT NOT NULL,                  -- question=真题 analysis=解析
    file_path TEXT NOT NULL,             -- 相对题库根目录
    pages INTEGER,
    checksum TEXT,
    file_mtime REAL,
    imported_at TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE(paper_id, section, kind, file_path)
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    uid TEXT UNIQUE NOT NULL,            -- paper_key:section:q_no 稳定 ID
    paper_id INTEGER NOT NULL REFERENCES papers(id),
    paper_key TEXT NOT NULL,
    section TEXT NOT NULL,               -- listening/cloze/matching/reading1/reading2/writing/translation
    section_order INTEGER NOT NULL DEFAULT 0,
    q_no INTEGER,                        -- 原卷题号；作文/翻译为 1
    q_index INTEGER NOT NULL,            -- 该题型内序号（0 起）
    qtype TEXT NOT NULL,                 -- mcq / blank / match / essay / translation
    group_key TEXT,                      -- 共享材料分组（同 passage / 词库 / 段落组 / 听力篇目）
    stem TEXT,                           -- 题干（听力无书面题干时为 NULL）
    options_json TEXT,                   -- [{key:'A', text:'...'}, ...]
    answer TEXT,                         -- 'A'/'N'/'C' 段 等
    answer_source TEXT,                  -- 来源描述（哪个解析文件第几页）
    analysis_json TEXT,                  -- 结构化解析 {定位,信号,解析,翻译,...}
    analysis_text TEXT,                  -- 解析全文（fallback 展示）
    source_file TEXT,
    source_page INTEGER,
    status TEXT NOT NULL DEFAULT 'ok',   -- ok / needs_review / missing
    flags_json TEXT,                     -- 异常标记列表
    import_version TEXT,
    manual_locked INTEGER NOT NULL DEFAULT 0  -- 人工校正后锁定，不再被导入覆盖
);
CREATE TABLE IF NOT EXISTS section_materials (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id),
    section TEXT NOT NULL,
    group_key TEXT NOT NULL DEFAULT '',
    directions TEXT,
    content_json TEXT,                   -- 结构化共享材料: passage/word_bank/paragraphs/transcript 等
    translation_json TEXT,               -- 材料中文翻译（如有）
    analysis_text TEXT,                  -- 该题型整体解析（写作范文/翻译参考译文等）
    source_file TEXT,
    source_page INTEGER,
    status TEXT NOT NULL DEFAULT 'ok',
    manual_locked INTEGER NOT NULL DEFAULT 0,
    UNIQUE(paper_id, section, group_key)
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id),
    mode TEXT NOT NULL DEFAULT 'full',   -- full / redo / wrong_redo
    started_at TEXT DEFAULT (datetime('now','localtime')),
    updated_at TEXT,
    submitted_at TEXT,
    answers_json TEXT NOT NULL DEFAULT '{}',   -- uid -> {'choice':'A', ...} 或作文文本
    current_uid TEXT,
    elapsed_sec INTEGER NOT NULL DEFAULT 0,
    audio_pos REAL NOT NULL DEFAULT 0,
    revealed_uids TEXT NOT NULL DEFAULT '[]',  -- 主动查看过答案的题
    result_json TEXT                     -- 交卷后判分结果
);
CREATE TABLE IF NOT EXISTS wrong_book (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL,
    session_id INTEGER,
    wrong_count INTEGER NOT NULL DEFAULT 1,
    first_wrong_at TEXT DEFAULT (datetime('now','localtime')),
    last_wrong_at TEXT DEFAULT (datetime('now','localtime')),
    resolved INTEGER NOT NULL DEFAULT 0, -- 重做答对后标记
    UNIQUE(uid)
);
CREATE TABLE IF NOT EXISTS favorites (
    uid TEXT NOT NULL PRIMARY KEY,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS notes (
    uid TEXT NOT NULL PRIMARY KEY,
    text TEXT NOT NULL DEFAULT '',
    updated_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS import_issues (
    id INTEGER PRIMARY KEY,
    paper_key TEXT NOT NULL,
    section TEXT,
    uid TEXT,
    level TEXT NOT NULL,                 -- warn / error
    message TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_q_paper ON questions(paper_id);
CREATE INDEX IF NOT EXISTS idx_q_section ON questions(paper_id, section);
CREATE TABLE IF NOT EXISTS manual_fixes (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE(uid, field)
);
-- 答案核验（题库元数据，不进备份）：由 scripts/kaoyan_answer_checks.py 写入，接口只读。
CREATE TABLE IF NOT EXISTS answer_checks (
    uid TEXT PRIMARY KEY,            -- questions.uid（目前只有考研客观题）
    status TEXT NOT NULL,            -- external_agree / disputed_resolved / disputed_unresolved / source_only
    basis TEXT,                      -- external_agree 时最强的比对方式：text / printed_options / letter
    answer TEXT,                     -- 核对时题库中的答案字母；与当前 answer 不同即视为过期
    summary TEXT NOT NULL,           -- 一句中文结论，界面直接显示
    detail_json TEXT NOT NULL DEFAULT '{}',
    source_version TEXT NOT NULL     -- 合并脚本版本 + 证据登记表 sha256
);
-- 与 scripts/import_kaoyan_canonical.py 的建表语句完全相同：后端读取其 source_url，全新安装也需要这张表。
CREATE TABLE IF NOT EXISTS kaoyan_canonical (paper_id INTEGER PRIMARY KEY REFERENCES papers(id), source_slug TEXT UNIQUE NOT NULL, category TEXT NOT NULL, source_url TEXT NOT NULL, sha256 TEXT NOT NULL, document_json TEXT NOT NULL DEFAULT '{}');
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-16000")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        # Inspect columns explicitly: an unrelated migration failure must not be hidden.
        conn.execute("BEGIN IMMEDIATE")
        migrations = {
            "papers": {
                "exam_type": "TEXT NOT NULL DEFAULT 'cet6'",
                "shared_sources_json": "TEXT NOT NULL DEFAULT '{}'",
                "title": "TEXT",
            },
            "sessions": {
                "scope_json": "TEXT NOT NULL DEFAULT '[]'",
                "state_revision": "INTEGER NOT NULL DEFAULT 0",
                "state_client_id": "TEXT",
                "state_client_revision": "INTEGER NOT NULL DEFAULT 0",
                "audio_paper_key": "TEXT",
                "session_key": "TEXT",
            },
            "wrong_book": {"updated_at": "TEXT"},
        }
        for table, columns in migrations.items():
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for column, declaration in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        for row in conn.execute("SELECT id FROM sessions WHERE session_key IS NULL OR session_key=''").fetchall():
            conn.execute("UPDATE sessions SET session_key=? WHERE id=?", (str(uuid.uuid4()), row["id"]))
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_session_key ON sessions(session_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_paper_mode ON sessions(paper_id, mode, id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_submitted ON sessions(submitted_at DESC, id DESC) WHERE submitted_at IS NOT NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_papers_exam_order ON papers(exam_type, year DESC, month DESC, set_no)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_q_paper_section_cover ON questions(paper_id, section, qtype, uid, answer, manual_locked)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_text_marks_paper_section ON text_marks(paper_key, section, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_text_marks_created ON text_marks(created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wrong_book_order ON wrong_book(resolved ASC, last_wrong_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_import_issues_paper ON import_issues(paper_key, section)")
        conn.commit()
    finally:
        conn.close()


def get_meta(key: str, default: str | None = None) -> str | None:
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_meta(key: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print("数据库初始化完成:", DB_PATH)
