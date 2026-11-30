"""业务表 SCHEMA + init_db（账本三表在 ledger.py，由 Ledger 初始化）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# 营业日 8 态
DAY_STATUSES = (
    "idle",
    "agenda_ready",
    "discussing",
    "extracting",
    "awaiting_confirm",
    "closable",
    "reported",
    "stalled",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS business_days (
    day INTEGER PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN
        ('idle','agenda_ready','discussing','extracting',
         'awaiting_confirm','closable','reported','stalled')),
    agenda TEXT NOT NULL,
    round INTEGER NOT NULL DEFAULT 1,
    report_md TEXT,
    day_tokens_prompt INTEGER NOT NULL DEFAULT 0,
    day_tokens_completion INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    closed_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL REFERENCES business_days(day),
    round INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('user','agent','system')),
    speaker TEXT NOT NULL,
    content TEXT NOT NULL,
    tokens_prompt INTEGER NOT NULL DEFAULT 0,
    tokens_completion INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL REFERENCES business_days(day),
    action TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    rationale TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending','confirmed','rejected','executed')),
    edited INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS company_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS day_background (
    day INTEGER PRIMARY KEY REFERENCES business_days(day),
    company_goal TEXT NOT NULL DEFAULT '',
    founder_profile TEXT NOT NULL DEFAULT '',
    products_material TEXT NOT NULL DEFAULT '',
    snapshotted_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection, initial_capital: float = 2000.0) -> None:
    """建业务表 + 种子 company_meta。账本表由 Ledger 负责。"""
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO company_meta(key, value) VALUES('initial_capital', ?) "
        "ON CONFLICT(key) DO NOTHING",
        (str(initial_capital),),
    )
    conn.execute(
        "INSERT INTO company_meta(key, value) VALUES('total_tokens_prompt', '0') "
        "ON CONFLICT(key) DO NOTHING"
    )
    conn.execute(
        "INSERT INTO company_meta(key, value) VALUES('total_tokens_completion', '0') "
        "ON CONFLICT(key) DO NOTHING"
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM company_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO company_meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()
