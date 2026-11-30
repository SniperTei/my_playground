"""T7/T11/API 测试：意图路由（mock LLM）、CSV 导出、FastAPI 端点。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from functools import lru_cache

from app import csv_export, db, router
from app.main import app
from app.record_service import _PENDINGS


def _llm_scripts(script: dict):
    """根据 system 关键词返回不同预设响应的 mock LLM。"""
    def chat_json(system, user):
        if "意图路由器" in system:
            return script["intent"]
        if "录入助手" in system:
            return script.get("parse", {})
        return script.get("other", {})
    return type("L", (), {"chat_json": staticmethod(chat_json)})()


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "fb.db")
    db.init_db(c)
    db.record_match(c, db.MatchIn("2026-11-01", "闪电队", 3, 1,
                                  [db.AppearanceIn("张三", 2, 1)]))
    db.record_match(c, db.MatchIn("2026-11-15", "雷霆队", 0, 1,
                                  [db.AppearanceIn("李四", 0, 0)]))
    yield c
    c.close()


# ---------- 路由：查询 ----------

def test_route_win_rate(conn):
    llm = _llm_scripts({"intent": {"type": "win_rate", "start": None, "end": None}})
    r = router.reply_for(conn, "球队胜率多少", llm)
    assert r["action"] == "win_rate"
    assert "1 胜" in r["text"] and "| 全部 |" in r["table_md"]


def test_route_player_totals(conn):
    llm = _llm_scripts({"intent": {"type": "player_totals", "player": "张三",
                                   "start": None, "end": None}})
    r = router.reply_for(conn, "张三进了几个球", llm)
    assert r["action"] == "player_totals"
    assert "张三" in r["text"] and "2" in r["text"]
    assert "| 球员 | 进球 | 助攻 | 出场 |" in r["table_md"]


def test_route_export(conn, tmp_path, monkeypatch):
    monkeypatch.setattr("app.paths.export_dir", lambda: tmp_path / "exp")
    llm = _llm_scripts({"intent": {"type": "export_csv"}})
    r = router.reply_for(conn, "导出CSV", llm)
    assert r["action"] == "export_csv"
    assert (tmp_path / "exp").exists()


# ---------- 路由：录入（含确认） ----------

def test_route_record_flow_with_confirm(conn):
    llm = _llm_scripts({
        "intent": {"type": "record"},
        "parse": {"match_date": "2026-03-05", "date_inferred": True,
                  "opponent": "闪电队", "score_for": 2, "score_against": 1,
                  "appearances": [{"player": "张三", "goals": 2, "assists": 0}],
                  "ambiguities": []},
    })
    r = router.reply_for(conn, "3月5号对闪电2比1张三进2球", llm)
    assert r["action"] == "record_confirm"
    assert r["pending_id"]
    assert "请确认" in r["text"]

    r2 = router.confirm(conn, r["pending_id"], yes=True)
    assert "已记录" in r2["text"]
    assert conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 3


# ---------- CSV 导出 ----------

def test_export_csv_content(conn, tmp_path):
    out = csv_export.export_csv(conn, tmp_path / "exp")
    content = Path(out["path"]).read_text(encoding="utf-8-sig")
    lines = content.strip().split("\n")
    assert lines[0] == "比赛日期,对手,我方比分,对方比分,球员,进球,助攻"
    assert "2026-11-01,闪电队,3,1,张三,2,1" in content
    assert out["rows"] == 2  # 两场比赛各一次出场行
    assert "闪电队" in content


# ---------- FastAPI ----------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main._conn", lru_cache(maxsize=1)(
        lambda: _mkconn(tmp_path)))
    monkeypatch.setattr("app.paths.export_dir", lambda: tmp_path / "exp")
    _PENDINGS.clear()
    return TestClient(app)


def _mkconn(tmp_path):
    c = db.connect(tmp_path / "api.db")
    db.init_db(c)
    return c


def test_api_create_and_get_match(client):
    r = client.post("/api/matches", json={
        "match_date": "2026-11-20", "opponent": "猛虎队", "score_for": 2,
        "score_against": 0,
        "appearances": [{"player": "张三", "goals": 2, "assists": 0}]})
    assert r.status_code == 200
    mid = r.json()["match_id"]
    m = client.get(f"/api/matches/{mid}").json()
    assert m["opponent"] == "猛虎队" and m["appearances"][0]["player"] == "张三"


def test_api_create_match_validation(client):
    assert client.post("/api/matches", json={
        "match_date": "11月20日", "opponent": "x", "score_for": 1,
        "score_against": 0}).status_code == 422
    assert client.post("/api/matches", json={
        "match_date": "2026-11-20", "opponent": "", "score_for": 1,
        "score_against": 0}).status_code == 422
    assert client.get("/api/matches/999").status_code == 404


def test_api_stats(client):
    client.post("/api/matches", json={
        "match_date": "2026-11-20", "opponent": "猛虎队", "score_for": 3,
        "score_against": 1,
        "appearances": [{"player": "张三", "goals": 2, "assists": 1}]})
    p = client.get("/api/stats/player", params={"player": "张三"}).json()
    assert p["rows"][0][1] == 2
    w = client.get("/api/stats/win_rate").json()
    assert "（100%）" in w.rows[0][4] if hasattr(w, "rows") else "（100%）" in w["rows"][0][4]
    assert client.get("/api/stats/top", params={"kind": "bad"}).status_code == 422


def test_api_backup_and_export(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.paths.backup_dir", lambda: tmp_path / "bk")
    r = client.post("/api/backup")
    assert r.status_code == 200
    assert Path(r.json()["backup_file"]).exists()
    e = client.post("/api/export/csv")
    assert e.status_code == 200 and Path(e.json()["path"]).exists()
