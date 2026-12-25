"""SQLite through the standard library only (no SQLAlchemy, which needs compiled extensions)."""
import os
import sqlite3
from contextlib import contextmanager

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    ticker TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER REFERENCES sessions(id),
    company_id INTEGER REFERENCES companies(id),
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    fiscal_year TEXT,
    status TEXT NOT NULL DEFAULT 'uploaded',
    error TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    page_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    is_seed INTEGER NOT NULL DEFAULT 0,
    search_mode TEXT,
    detail TEXT,
    analysis_status TEXT,
    analysis_detail TEXT,
    timings_json TEXT,
    word_count INTEGER NOT NULL DEFAULT 0,
    table_lines INTEGER NOT NULL DEFAULT 0,
    empty_pages INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    section TEXT,
    text TEXT NOT NULL,
    embedding TEXT
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id, page);
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    metric TEXT NOT NULL, period TEXT NOT NULL, value REAL, unit TEXT, page INTEGER, quote TEXT,
    confidence TEXT, basis TEXT, warning TEXT
);
CREATE TABLE IF NOT EXISTS ratios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    name TEXT NOT NULL, period TEXT NOT NULL, value REAL NOT NULL, formula TEXT, inputs_json TEXT
);
CREATE TABLE IF NOT EXISTS red_flags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    category TEXT NOT NULL, severity TEXT NOT NULL, description TEXT NOT NULL, page INTEGER, quote TEXT,
    detected_by TEXT NOT NULL DEFAULT 'rule'
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    agent TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT, finished_at TEXT, duration_s REAL,
    summary_json TEXT, error TEXT, attempts INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS trends (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    metric TEXT NOT NULL, label TEXT NOT NULL, ord INTEGER NOT NULL, value REAL, unit TEXT, page INTEGER, quote TEXT,
    kind TEXT NOT NULL DEFAULT 'table'
);
CREATE TABLE IF NOT EXISTS research_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, payload_json TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    title TEXT NOT NULL, doc_ids_json TEXT NOT NULL, report_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS comparisons (
    session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    doc_ids_json TEXT NOT NULL, result_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_research_session ON research_messages(session_id);
CREATE INDEX IF NOT EXISTS idx_trends_doc ON trends(document_id);
CREATE INDEX IF NOT EXISTS idx_metrics_doc ON metrics(document_id);
CREATE INDEX IF NOT EXISTS idx_runs_doc ON agent_runs(document_id);
"""


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(settings.db_path), exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


DOC_COLUMNS = {   # added after the first release; older databases are upgraded automatically
    "detail": "TEXT", "timings_json": "TEXT", "word_count": "INTEGER NOT NULL DEFAULT 0",
    "table_lines": "INTEGER NOT NULL DEFAULT 0", "empty_pages": "INTEGER NOT NULL DEFAULT 0",
    "started_at": "TEXT", "finished_at": "TEXT", "analysis_status": "TEXT", "analysis_detail": "TEXT",
}


def init_db() -> None:
    with tx() as c:
        c.executescript(SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(documents)").fetchall()}
        for name, ddl in DOC_COLUMNS.items():
            if name not in have:
                c.execute(f"ALTER TABLE documents ADD COLUMN {name} {ddl}")
        run_cols = {r["name"] for r in c.execute("PRAGMA table_info(agent_runs)").fetchall()}
        if "attempts" not in run_cols:
            c.execute("ALTER TABLE agent_runs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 1")


def rows(sql: str, args=()) -> list[dict]:
    with tx() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args=()) -> int:
    with tx() as c:
        return c.execute(sql, args).lastrowid
