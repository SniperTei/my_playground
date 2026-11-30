"""SQLite 数据层（F3/T1）：WAL 模式、三表结构、聚合友好的查询。

表结构：
- matches: 一场比赛一行（日期、对手、比分）
- players: 球员（姓名唯一）
- appearances: 出场明细（比赛×球员，进球/助攻数）

胜率口径（假设，已确认）：score_for > score_against 才算胜，平局不计胜；
总场次 = 胜+平+负。
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from . import paths

# FastAPI 端点跑在线程池：连接跨线程共用，写操作串行化（WAL 下读不阻塞）
_write_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    match_date     TEXT NOT NULL,           -- YYYY-MM-DD
    opponent       TEXT NOT NULL,
    score_for      INTEGER NOT NULL,
    score_against  INTEGER NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS players (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS appearances (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id   INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    player_id  INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    goals      INTEGER NOT NULL DEFAULT 0,
    assists    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (match_id, player_id)
);

CREATE INDEX IF NOT EXISTS idx_matches_date ON matches(match_date);
CREATE INDEX IF NOT EXISTS idx_matches_opponent ON matches(opponent);
CREATE INDEX IF NOT EXISTS idx_appearances_player ON appearances(player_id);
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """打开连接：WAL + 外键开启；调用方负责 close（或用 context manager）。"""
    p = db_path or paths.db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    conn.commit()


# ---------- 录入 ----------

@dataclass
class AppearanceIn:
    player: str
    goals: int = 0
    assists: int = 0


@dataclass
class MatchIn:
    match_date: str      # YYYY-MM-DD
    opponent: str
    score_for: int
    score_against: int
    appearances: list[AppearanceIn]


def _player_id(conn: sqlite3.Connection, name: str) -> int:
    """按姓名取球员 id，不存在则创建。"""
    row = conn.execute("SELECT id FROM players WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO players(name) VALUES (?)", (name,))
    return cur.lastrowid


def record_match(conn: sqlite3.Connection, m: MatchIn) -> int:
    """写入一场比赛 + 出场明细（单事务，原子落库）。返回 match_id。"""
    with _write_lock, conn:
        cur = conn.execute(
            "INSERT INTO matches(match_date, opponent, score_for, score_against) "
            "VALUES (?, ?, ?, ?)",
            (m.match_date, m.opponent, m.score_for, m.score_against))
        match_id = cur.lastrowid
        for a in m.appearances:
            pid = _player_id(conn, a.player)
            conn.execute(
                "INSERT INTO appearances(match_id, player_id, goals, assists) "
                "VALUES (?, ?, ?, ?)",
                (match_id, pid, a.goals, a.assists))
    return match_id


def get_match(conn: sqlite3.Connection, match_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["appearances"] = [
        {"player": r["name"], "goals": r["goals"], "assists": r["assists"]}
        for r in conn.execute(
            "SELECT p.name, a.goals, a.assists FROM appearances a "
            "JOIN players p ON p.id = a.player_id WHERE a.match_id = ? "
            "ORDER BY a.goals DESC, a.assists DESC, p.name", (match_id,))
    ]
    return out
