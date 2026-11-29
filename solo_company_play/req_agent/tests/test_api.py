"""API 端点测试：TestClient + monkeypatch pipeline/llm（不发真实请求）。

覆盖：空输入 422、顺序错 422、会话过期 404、生成链路、强制放行、导出。
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # 供 from test_pipeline import 夹具

from app import main, pipeline, schemas, sessions
from app.main import app

from test_pipeline import (GOOD_ASSESS, GOOD_PRD, GOOD_SPEC, GOOD_TECH, GOOD_TASKS)


@pytest.fixture()
def client(monkeypatch):
    """清空会话 + monkeypatch 全部 LLM 调用为即时成功。"""
    sessions._SESSIONS.clear()
    monkeypatch.setattr(pipeline, "assess", lambda llm, brief: dict(GOOD_ASSESS))
    # spec 走真实 validate，带上 fid/内部键，贴近真实链路
    monkeypatch.setattr(pipeline, "generate_spec",
                        lambda llm, brief: schemas.validate_spec(dict(GOOD_SPEC))[0])
    monkeypatch.setattr(pipeline, "generate_prd", lambda llm, spec: GOOD_PRD)
    monkeypatch.setattr(pipeline, "generate_tech", lambda llm, spec, prd: dict(GOOD_TECH))
    monkeypatch.setattr(pipeline, "generate_tasks", lambda llm, spec, tech:
                        [dict(t) for t in GOOD_TASKS["tasks"]])
    return TestClient(app)


NOT_READY = {**GOOD_ASSESS, "ready": False,
             "dims": {**GOOD_ASSESS["dims"], "scope": {"status": "missing", "evidence": ""}},
             "questions": [{"qid": "Q1", "question": "给谁用？", "why": "w", "example": "e"}]}


# ---------- analyze ----------

def test_analyze_empty_422(client):
    r = client.post("/api/analyze", json={"text": "   "})
    assert r.status_code == 422


def test_analyze_ready_immediately(client):
    r = client.post("/api/analyze", json={"text": "详细需求文档……"})
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True and body["questions"] == []
    assert body["session_id"]


def test_analyze_not_ready_returns_questions(client, monkeypatch):
    monkeypatch.setattr(pipeline, "assess", lambda llm, brief: dict(NOT_READY))
    r = client.post("/api/analyze", json={"text": "帮我做个客户跟进小工具"})
    body = r.json()
    assert body["ready"] is False
    assert body["questions"][0]["qid"] == "Q1"


# ---------- clarify ----------

def test_clarify_submit_and_round_limit(client, monkeypatch):
    monkeypatch.setattr(pipeline, "assess", lambda llm, brief: dict(NOT_READY))
    sid = client.post("/api/analyze", json={"text": "一句话"}).json()["session_id"]

    r1 = client.post("/api/clarify", json={"session_id": sid, "answers": {"Q1": "小商家"}, "action": "submit"})
    assert r1.json()["round"] == 1

    r2 = client.post("/api/clarify", json={"session_id": sid, "answers": {}, "action": "skip"})
    body = r2.json()
    assert body["round"] == 2
    assert body["forced"] is True
    assert body["questions"] == []  # 到顶强制放行：清空问题

    r3 = client.post("/api/clarify", json={"session_id": sid, "action": "skip"})
    assert r3.status_code == 422  # 超轮数


def test_clarify_when_ready_422(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    r = client.post("/api/clarify", json={"session_id": sid, "action": "skip"})
    assert r.status_code == 422


# ---------- 生成顺序与依赖 ----------

def test_generate_out_of_order_422(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    assert client.post("/api/generate/tech", json={"session_id": sid}).status_code == 422
    assert client.post("/api/generate/tasks", json={"session_id": sid}).status_code == 422


def test_generate_full_chain(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    prd = client.post("/api/generate/prd", json={"session_id": sid}).json()
    assert "## 三、功能需求" in prd["prd_md"]
    assert prd["spec"]["features"][0]["fid"] == "F1"  # 内部键已剥离

    tech = client.post("/api/generate/tech", json={"session_id": sid}).json()
    assert len(tech["tech"]["layers"]) == 4

    tasks = client.post("/api/generate/tasks", json={"session_id": sid}).json()
    assert tasks["tasks"][0]["tid"] == "T1"

    # 重复调用不重复生成（幂等）
    prd_again = client.post("/api/generate/prd", json={"session_id": sid}).json()
    assert prd_again == prd


# ---------- regen ----------

def test_regen_part_and_downstream(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    client.post("/api/generate/prd", json={"session_id": sid})
    client.post("/api/generate/tech", json={"session_id": sid})
    client.post("/api/generate/tasks", json={"session_id": sid})

    r = client.post("/api/regen/tasks", json={"session_id": sid})
    assert r.status_code == 200 and r.json()["tasks"][0]["tid"] == "T1"

    # regen prd 会连带重建 tech/tasks
    r2 = client.post("/api/regen/prd", json={"session_id": sid})
    assert r2.status_code == 200 and "prd_md" in r2.json()
    state = client.get(f"/api/session/{sid}").json()
    assert state["tech"] and state["tasks"]  # 下游已重建

    assert client.post("/api/regen/nope", json={"session_id": sid}).status_code == 422
    assert client.post("/api/regen/tech", json={"session_id": "nope"}).status_code == 404


# ---------- amend（需求变更） ----------

def test_amend_invalidates_artifacts_and_reassesses(client, monkeypatch):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    for p in ("prd", "tech", "tasks"):
        client.post(f"/api/generate/{p}", json={"session_id": sid})

    # 变更后重新评估 → 又出现澄清问题
    monkeypatch.setattr(pipeline, "assess", lambda llm, brief: dict(NOT_READY))
    r = client.post("/api/amend", json={"session_id": sid, "text": "还要能导出 Excel"})
    body = r.json()
    assert r.status_code == 200 and body["invalidated"] is True
    assert body["questions"] and body["round"] == 0  # 新一轮澄清周期

    state = client.get(f"/api/session/{sid}").json()
    assert state["prd_md"] is None and state["spec"] is None
    assert state["tech"] is None and state["tasks"] is None
    assert "导出 Excel" in state["amendments"][0]["text"]

    # 清空后可基于新 brief 重新生成
    monkeypatch.setattr(pipeline, "assess", lambda llm, brief: dict(GOOD_ASSESS))
    assert client.post("/api/generate/prd", json={"session_id": sid}).status_code == 200


def test_amend_empty_and_unknown_session(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    assert client.post("/api/amend", json={"session_id": sid, "text": "  "}).status_code == 422
    assert client.post("/api/amend", json={"session_id": "nope", "text": "x"}).status_code == 404


def test_export_contains_amendment_log(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    client.post("/api/amend", json={"session_id": sid, "text": "加个导出"})
    for p in ("prd", "tech", "tasks"):
        client.post(f"/api/generate/{p}", json={"session_id": sid})
    r = client.get(f"/api/export/{sid}")
    assert "客户补充/变更记录" in r.text and "加个导出" in r.text


# ---------- session / export / 404 ----------

def test_session_state_recovery(client):
    sid = client.post("/api/analyze", json={"text": "原始需求文本"}).json()["session_id"]
    state = client.get(f"/api/session/{sid}").json()
    assert state["raw_text"] == "原始需求文本"
    assert state["summary"] == GOOD_ASSESS["summary"]


def test_expired_session_404(client):
    assert client.get("/api/session/nope").status_code == 404
    assert client.post("/api/generate/prd", json={"session_id": "nope"}).status_code == 404
    assert client.get("/api/export/nope").status_code == 404


def test_export_all_and_prd(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    # 未生成时导出 → 422
    assert client.get(f"/api/export/{sid}").status_code == 422

    client.post("/api/generate/prd", json={"session_id": sid})
    r = client.get(f"/api/export/{sid}?part=prd")
    assert r.status_code == 200 and "PRD" in r.headers["content-disposition"]

    client.post("/api/generate/tech", json={"session_id": sid})
    client.post("/api/generate/tasks", json={"session_id": sid})
    r = client.get(f"/api/export/{sid}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert "任务拆解" in r.text


def test_export_bad_part_422(client):
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    assert client.get(f"/api/export/{sid}?part=nope").status_code == 422


# ---------- LLM 失败 → 502 ----------

def test_analyze_llm_failure_502(client, monkeypatch):
    def boom(llm, brief):
        raise RuntimeError("deepseek down")
    monkeypatch.setattr(pipeline, "assess", boom)
    r = client.post("/api/analyze", json={"text": "x"})
    assert r.status_code == 502
    assert "deepseek down" in r.json()["detail"]
    # 失败会话已回收
    assert sessions._SESSIONS == {}


def test_generate_llm_failure_502(client, monkeypatch):
    def boom(llm, brief):
        raise pipeline.PipelineError("修复轮耗尽")
    monkeypatch.setattr(pipeline, "generate_spec", boom)
    sid = client.post("/api/analyze", json={"text": "x"}).json()["session_id"]
    r = client.post("/api/generate/prd", json={"session_id": sid})
    assert r.status_code == 502 and "修复轮耗尽" in r.json()["detail"]


# ---------- 首页 ----------

def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
