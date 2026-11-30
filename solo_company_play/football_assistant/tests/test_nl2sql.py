"""T6/F8 NL2SQL 测试（mock LLM）：只读安检、黑名单、多语句、注释剥除、执行结果。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db, nl2sql
from app.db import AppearanceIn, MatchIn
from app.nl2sql import SQLRejected


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "fb.db")
    db.init_db(c)
    db.record_match(c, MatchIn("2026-11-01", "闪电队", 3, 1,
                               [AppearanceIn("张三", 2, 1), AppearanceIn("李四", 1, 0)]))
    db.record_match(c, MatchIn("2026-11-15", "雷霆队", 2, 2, [AppearanceIn("王五", 1, 1)]))
    yield c
    c.close()


def _llm_returning(out):
    return type("L", (), {"chat_json": staticmethod(lambda s, u: out)})()


GOOD_SQL = "SELECT match_date, opponent, score_for, score_against FROM matches ORDER BY match_date"


def test_good_query_executes(conn):
    res = nl2sql.run_query(conn, "所有比赛", _llm_returning(
        {"sql": GOOD_SQL, "explain": "全部比赛", "error": None}))
    assert res["columns"] == ["match_date", "opponent", "score_for", "score_against"]
    assert len(res["rows"]) == 2
    assert res["rows"][0][1] == "闪电队"
    assert res["explain"] == "全部比赛"


def test_code_fence_stripped(conn):
    res = nl2sql.run_query(conn, "x", _llm_returning(
        {"sql": f"```sql\n{GOOD_SQL}\n```", "explain": "", "error": None}))
    assert len(res["rows"]) == 2


# ---------- 安检 ----------

def test_rejects_insert():
    with pytest.raises(SQLRejected, match="只允许"):
        nl2sql.check_readonly("INSERT INTO players(name) VALUES ('x')")


def test_rejects_update_delete_drop_alter():
    for kw in ("UPDATE matches SET score_for = 0",
               "DELETE FROM matches",
               "DROP TABLE players",
               "ALTER TABLE matches ADD COLUMN x"):
        with pytest.raises(SQLRejected):
            nl2sql.check_readonly(kw)


def test_rejects_multi_statement():
    with pytest.raises(SQLRejected, match="单条"):
        nl2sql.check_readonly(f"{GOOD_SQL}; DROP TABLE players")


def test_rejects_pragma_and_attach():
    for kw in ("PRAGMA database_list", "ATTACH DATABASE 'x' AS y"):
        with pytest.raises(SQLRejected):
            nl2sql.check_readonly(kw)


def test_comment_does_not_trigger_blacklist():
    """注释里的写操作关键词应被剥除而不是误杀。"""
    sql = nl2sql.check_readonly(f"SELECT COUNT(*) FROM matches -- 后续可 drop 旧表")
    assert sql.startswith("SELECT")


def test_leading_with_cte_allowed():
    sql = nl2sql.check_readonly("WITH t AS (SELECT 1) SELECT * FROM t")
    assert sql.upper().startswith("WITH")


def test_lowercase_select_passes():
    assert nl2sql.check_readonly("select 1").lower().startswith("select")


# ---------- 引擎层兜底 ----------

def test_write_blocked_even_if_somehow_passed(conn, monkeypatch):
    """极端假设：安检被绕过，只读连接也必须拒绝写。"""
    monkeypatch.setattr(nl2sql, "check_readonly", lambda s: "DELETE FROM matches")
    with pytest.raises(SQLRejected, match="只读|attempt to write|readonly|执行失败"):
        nl2sql.run_query(conn, "x", _llm_returning({"sql": "DELETE FROM matches",
                                                    "explain": "", "error": None}))


def test_llm_says_unconvertible(conn):
    with pytest.raises(SQLRejected, match="这不是数据查询"):
        nl2sql.run_query(conn, "今天天气怎么样", _llm_returning(
            {"sql": None, "explain": None, "error": "这不是数据查询"}))
    # error 缺失时用兜底话术
    with pytest.raises(SQLRejected, match="换个问法"):
        nl2sql.run_query(conn, "x", _llm_returning({"sql": None, "explain": None, "error": None}))


def test_sql_execution_error_is_friendly(conn):
    with pytest.raises(SQLRejected, match="查询执行失败"):
        nl2sql.run_query(conn, "x", _llm_returning(
            {"sql": "SELECT nope FROM matches", "explain": "", "error": None}))
