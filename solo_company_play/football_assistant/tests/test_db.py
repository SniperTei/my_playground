"""T1/F3 数据层测试：建表、录入一场完整比赛、重启持久性、胜负口径。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.db import AppearanceIn, MatchIn


def _match() -> MatchIn:
    return MatchIn(
        match_date="2026-11-29", opponent="闪电队", score_for=3, score_against=1,
        appearances=[
            AppearanceIn(player="张三", goals=2, assists=1),
            AppearanceIn(player="李四", goals=1, assists=0),
            AppearanceIn(player="王五", goals=0, assists=2),
        ])


def test_init_creates_tables(tmp_path):
    conn = db.connect(tmp_path / "fb.db")
    db.init_db(conn)
    names = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"matches", "players", "appearances"} <= names
    conn.close()


def test_record_and_read_back(tmp_path):
    conn = db.connect(tmp_path / "fb.db")
    db.init_db(conn)
    mid = db.record_match(conn, _match())
    m = db.get_match(conn, mid)
    assert m["match_date"] == "2026-11-29"
    assert m["opponent"] == "闪电队" and m["score_for"] == 3 and m["score_against"] == 1
    assert [a["player"] for a in m["appearances"]] == ["张三", "李四", "王五"]
    assert m["appearances"][0] == {"player": "张三", "goals": 2, "assists": 1}
    # 球员表去重：同一名球员第二次出场不新建行
    db.record_match(conn, MatchIn("2026-11-30", "雷霆队", 2, 2,
                                  [AppearanceIn("张三", 1, 0)]))
    assert conn.execute("SELECT COUNT(*) c FROM players").fetchone()["c"] == 3
    conn.close()


def test_persistence_across_restart(tmp_path):
    """模拟 Agent 重启：连接关掉重开，数据与统计口径不变。"""
    p = tmp_path / "fb.db"
    conn = db.connect(p)
    db.init_db(conn)
    db.record_match(conn, _match())
    conn.close()

    conn2 = db.connect(p)  # 重开 = 重启
    m = db.get_match(conn2, 1)
    assert m is not None and m["opponent"] == "闪电队"
    row = conn2.execute(
        "SELECT COUNT(*) c FROM appearances WHERE goals > 0").fetchone()
    assert row["c"] == 2  # 张三2球+李四1球
    conn2.close()


def test_cascade_delete(tmp_path):
    conn = db.connect(tmp_path / "fb.db")
    db.init_db(conn)
    mid = db.record_match(conn, _match())
    with conn:
        conn.execute("DELETE FROM matches WHERE id = ?", (mid,))
    assert conn.execute("SELECT COUNT(*) c FROM appearances").fetchone()["c"] == 0
    conn.close()
