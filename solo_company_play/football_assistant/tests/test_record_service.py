"""T2/F1 录入服务测试（mock LLM）：完整落库、缺失追问、歧义确认、进球对账。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db, record_service


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "fb.db")
    db.init_db(c)
    yield c
    c.close()


def _llm_returning(out):
    return type("L", (), {"chat_json": staticmethod(lambda s, u: out)})()


FULL = {"match_date": "2026-11-29", "date_inferred": False,
        "opponent": "闪电队", "score_for": 3, "score_against": 1,
        "appearances": [{"player": "张三", "goals": 2, "assists": 1},
                        {"player": "李四", "goals": 1, "assists": 0}],
        "ambiguities": []}


def test_complete_message_records_directly(conn):
    res = record_service.parse_message(conn, "11月29号对闪电3比1，张三进2球助攻1次，李四1球", _llm_returning(FULL))
    assert res["status"] == "ok"
    m = db.get_match(conn, res["match_id"])
    assert m["opponent"] == "闪电队" and m["score_for"] == 3
    assert "已记录" in res["summary"] and "张三" in res["summary"]


def test_missing_required_asks_and_not_writes(conn):
    res = record_service.parse_message(conn, "上周对闪电队赢了",
                                       _llm_returning({"match_date": None, "date_inferred": False,
                                                       "opponent": "闪电队", "score_for": None,
                                                       "score_against": None, "appearances": [],
                                                       "ambiguities": []}))
    assert res["status"] == "missing"
    assert any("比分" in q for q in res["questions"])
    assert any("日期" in q for q in res["questions"])
    assert conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 0


def test_inferred_year_and_goal_mismatch_require_confirm(conn):
    out = {**FULL, "match_date": "2026-03-05", "date_inferred": True,
           "score_for": 4,  # 出场进球合计 3 < 4
           "ambiguities": ["「小王」是谁？"]}
    res = record_service.parse_message(conn, "3月5号对闪电4比1…", _llm_returning(out))
    assert res["status"] == "confirm" and res["pending_id"]
    qs = res["questions"]
    assert any("年份" in q for q in qs)
    assert any("只对上 3 个进球" in q for q in qs)
    assert any("小王" in q for q in qs)
    assert conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 0

    # 确认后落库
    ok = record_service.confirm_pending(conn, res["pending_id"], yes=True)
    assert ok["status"] == "ok"
    assert conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 1


def test_confirm_no_discards(conn):
    res = record_service.parse_message(conn, "x", _llm_returning(
        {**FULL, "ambiguities": ["重名？"]}))
    assert res["status"] == "confirm"
    r = record_service.confirm_pending(conn, res["pending_id"], yes=False)
    assert r["status"] == "discarded"
    assert conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 0


def test_confirm_expired(conn):
    assert record_service.confirm_pending(conn, "nope", yes=True)["status"] == "expired"


def test_goals_more_than_score_is_ambiguity(conn):
    out = {**FULL, "score_for": 1}  # 进球 3 > 总比分 1
    res = record_service.parse_message(conn, "x", _llm_returning(out))
    assert res["status"] == "confirm"
    assert any("还多" in q for q in res["questions"])


def test_bad_date_format_asks(conn):
    out = {**FULL, "match_date": "上周五", "date_inferred": False}
    res = record_service.parse_message(conn, "x", _llm_returning(out))
    assert res["status"] == "missing"
    assert any("日期" in q for q in res["questions"])
