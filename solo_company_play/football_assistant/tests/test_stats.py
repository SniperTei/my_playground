"""T3/F2 统计查询测试：四类查询与手工聚合一致、并列全列、边界（无数据/无球员）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db, stats
from app.db import AppearanceIn, MatchIn


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "fb.db")
    db.init_db(c)
    # 三场比赛：
    # 11-01 胜 闪电 3:1（张三2球1助、李四1球）
    # 11-15 平 雷霆 2:2（张三1球、王五2助）
    # 11-20 负 闪电 0:2（王五1球）
    db.record_match(c, MatchIn("2026-11-01", "闪电队", 3, 1,
                               [AppearanceIn("张三", 2, 1), AppearanceIn("李四", 1, 0)]))
    db.record_match(c, MatchIn("2026-11-15", "雷霆队", 2, 2,
                               [AppearanceIn("张三", 1, 0), AppearanceIn("王五", 0, 2)]))
    db.record_match(c, MatchIn("2026-11-20", "闪电队", 0, 2,
                               [AppearanceIn("王五", 1, 0)]))
    yield c
    c.close()


# ---------- 球员统计 ----------

def test_player_totals_all_time(conn):
    r = stats.player_totals(conn, "张三")
    assert r.rows == [["张三", 3, 1, 2]]
    assert "3" in r.sentence and "1" in r.sentence


def test_player_totals_range(conn):
    r = stats.player_totals(conn, "王五", "2026-11-10", "2026-11-19")
    # 该区间只含 11-15 平雷霆：0球2助1场
    assert r.rows == [["王五", 0, 2, 1]]


def test_player_not_found_and_no_appearance(conn):
    assert "没有找到" in stats.player_totals(conn, "赵六").sentence
    assert "没有出场" in stats.player_totals(conn, "李四", "2026-11-20").sentence


# ---------- 最佳球员 ----------

def test_top_scorer_single(conn):
    r = stats.top_scorers(conn)
    assert r.rows == [["张三", 3]]


def test_top_assister_tie_lists_all(conn):
    # 张三 1 助 vs 王五 2 助 → 王五独赢；再造并列：
    db.record_match(conn, MatchIn("2026-11-25", "猛虎队", 1, 0,
                                  [AppearanceIn("张三", 0, 1)]))
    r = stats.top_assisters(conn)
    assert r.rows == [["张三", 2], ["王五", 2]]  # 并列全列，按名字排序
    assert "张三" in r.sentence and "王五" in r.sentence


def test_top_in_range(conn):
    r = stats.top_scorers(conn, "2026-11-10", None)
    # 11-10 之后：张三1球、王五1球 → 并列
    assert [row[0] for row in r.rows] == ["张三", "王五"]
    assert all(row[1] == 1 for row in r.rows)


def test_top_empty_range(conn):
    assert "没有比赛记录" in stats.top_scorers(conn, "2026-12-01").sentence


# ---------- 胜率 ----------

def test_win_rate_all(conn):
    r = stats.win_rate(conn)
    assert r.rows == [["全部", 1, 1, 1, "1/3（33%）"]]
    assert "1 胜 1 平 1 负" in r.sentence


def test_win_rate_range(conn):
    r = stats.win_rate(conn, "2026-11-10")
    assert r.rows[0][4] == "0/2（0%）"


def test_win_rate_vs_opponent(conn):
    r = stats.win_rate_vs(conn, "闪电队")
    assert r.rows == [["闪电队", 1, 0, 1, "1/2（50%）"]]


def test_win_rate_vs_unknown_opponent(conn):
    assert "没有比赛记录" in stats.win_rate_vs(conn, "外星队").sentence


# ---------- 表格渲染 ----------

def test_to_table_md(conn):
    md = stats.win_rate(conn).to_table_md()
    assert md.startswith("| 对手 | 胜 | 平 | 负 | 胜率 |")
    assert "| 全部 | 1 | 1 | 1 |" in md
