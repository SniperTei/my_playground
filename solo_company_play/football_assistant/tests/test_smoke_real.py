"""真实 DeepSeek 冒烟（FOOTBALL_SMOKE=1 才跑）：解析一句真实录入消息 → 确认/落库 → 查询路由。"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pytestmark = pytest.mark.skipif(
    os.environ.get("FOOTBALL_SMOKE") != "1", reason="需要 FOOTBALL_SMOKE=1（真实调用 DeepSeek）")

from app import db, record_service, router  # noqa: E402


def test_parse_real_message(tmp_path):
    conn = db.connect(tmp_path / "fb.db")
    db.init_db(conn)
    import app.llm as llm
    res = record_service.parse_message(
        conn, "3月5号对闪电队3比1，张三进2球助攻1次，李四进1个球", llm)
    assert res["status"] in ("ok", "confirm")
    if res["status"] == "confirm":  # 缺年 → 确认流程
        res = record_service.confirm_pending(conn, res["pending_id"], yes=True)
    assert res["status"] == "ok"
    m = db.get_match(conn, res["match_id"])
    assert m["opponent"] == "闪电队" and m["score_for"] == 3 and m["score_against"] == 1
    names = {a["player"] for a in m["appearances"]}
    assert names == {"张三", "李四"}
    conn.close()


def test_route_real_query(tmp_path):
    conn = db.connect(tmp_path / "fb.db")
    db.init_db(conn)
    db.record_match(conn, db.MatchIn("2026-11-01", "闪电队", 3, 1,
                                     [db.AppearanceIn("张三", 2, 1)]))
    import app.llm as llm
    r = router.reply_for(conn, "球队在11月的胜率是多少", llm)
    assert r["text"]
    assert "1 胜" in r["text"] or "胜率" in r["text"]
    conn.close()
