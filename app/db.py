import hashlib
import sqlite3

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    password_hash TEXT,
    google_sub TEXT UNIQUE,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    length INTEGER NOT NULL,
    model TEXT NOT NULL,
    grading_mode TEXT NOT NULL,
    avg_score REAL,
    questions_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS interviews (
    id TEXT PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    question_ids_json TEXT NOT NULL,
    attempt_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_interviews_created ON interviews(created_at);

CREATE TABLE IF NOT EXISTS interview_grades (
    interview_id TEXT NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    answer TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (interview_id, position)
);

-- Answers accepted while the grading model was unreachable, waiting to be
-- graded when it returns.
CREATE TABLE IF NOT EXISTS pending_grades (
    interview_id TEXT NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    answer TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (interview_id, position)
);

-- One live password-reset link per user at most. The link's token is
-- stored only as its SHA-256.
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grader_checks (
    checked_at TEXT NOT NULL DEFAULT (datetime('now')),
    ok INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_grader_checks_time ON grader_checks(checked_at);
"""


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Wait for a lock instead of failing at once: the backup replicator
    # briefly holds one when it checkpoints the write-ahead log.
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _hash_legacy_session_tokens(conn: sqlite3.Connection) -> None:
    """Sessions used to be stored as the raw cookie value. Replace each
    with its SHA-256 (64 hex characters; a raw token is 43), so people
    stay signed in across the upgrade and the raw values are gone."""
    rows = conn.execute("SELECT token FROM sessions WHERE length(token) != 64").fetchall()
    for row in rows:
        hashed = hashlib.sha256(row["token"].encode()).hexdigest()
        conn.execute("UPDATE sessions SET token = ? WHERE token = ?", (hashed, row["token"]))


def init_db() -> None:
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection()
    try:
        # Write-ahead logging is what lets Litestream replicate the file
        # continuously while the app keeps writing to it. The setting is
        # stored in the database, so it only has to be made once.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _hash_legacy_session_tokens(conn)
        conn.commit()
    finally:
        conn.close()
