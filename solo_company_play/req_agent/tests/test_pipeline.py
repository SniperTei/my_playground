"""pipeline 编排测试（脚本式 mock LLM，含修复轮），照抄 test_agent.py 模式。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import pipeline
from app.pipeline import PipelineError


class MockLLM:
    """按队列吐 chat_json/chat_text 响应的 mock。"""

    def __init__(self, json_queue=None, text_queue=None):
        self.json_queue = list(json_queue or [])
        self.text_queue = list(text_queue or [])
        self.calls: list[str] = []  # 记录每次 user 消息，断言修复轮回传

    def chat_json(self, system, user):
        self.calls.append(user)
        return self.json_queue.pop(0) if self.json_queue else {"tasks": []}

    def chat_text(self, system, user):
        self.calls.append(user)
        return self.text_queue.pop(0) if self.text_queue else "空"


GOOD_ASSESS = {"ready": True, "summary": "s",
               "dims": {d: {"status": "clear", "evidence": "原文"} for d in
                        ["goal", "users", "scope", "func_detail", "data", "non_func", "constraints"]},
               "questions": []}

GOOD_SPEC = {"title": "客户跟进工具", "goals": ["管客户"],
             "user_stories": ["作为销售，我要记跟进，以便不漏客户"],
             "features": [{"name": "客户列表", "desc": "", "priority": "P0",
                           "acceptance": ["能增删改查"]},
                          {"name": "跟进提醒", "desc": "", "priority": "P1",
                           "acceptance": ["到期提醒"]}],
             "non_func": [], "out_of_scope": [], "assumptions": ["(假设) 单人使用"], "risks": []}

GOOD_PRD = "# X\n## 一、背景与目标\nb\n## 二、用户与场景\nu\n## 三、功能需求\nf\n" \
           "## 四、非功能需求\nn\n## 五、范围外\no\n## 六、假设与风险\nr"

GOOD_TECH = {"layers": [{"layer": "前端", "recommendation": "Vue3", "reason": "轻",
                         "alternatives": ["React"]},
                        {"layer": "后端", "recommendation": "FastAPI", "reason": "快", "alternatives": []},
                        {"layer": "存储", "recommendation": "SQLite", "reason": "零运维", "alternatives": []},
                        {"layer": "部署", "recommendation": "单机 Docker", "reason": "省事", "alternatives": []}]}

GOOD_TASKS = {"tasks": [
    {"tid": "T1", "name": "工程初始化", "covers": [], "depends_on": [], "module": "基建",
     "desc": "", "acceptance": ["可运行"], "priority": "P0"},
    {"tid": "T2", "name": "客户列表", "covers": ["F1"], "depends_on": ["T1"], "module": "客户",
     "desc": "", "acceptance": ["增删改查可用"], "priority": "P0"},
    {"tid": "T3", "name": "跟进提醒", "covers": ["F2"], "depends_on": ["T2"], "module": "提醒",
     "desc": "", "acceptance": ["到期出提醒"], "priority": "P1"},
]}


# ---------- assess：修复轮 ----------

def test_assess_repair_round():
    """第一轮评估非法（scope 缺失却 ready）→ 错误回传 → 第二轮修正。"""
    bad = dict(GOOD_ASSESS, ready=True, dims={**GOOD_ASSESS["dims"], "scope": {"status": "missing", "evidence": ""}})
    llm = MockLLM(json_queue=[bad, GOOD_ASSESS])
    out = pipeline.assess(llm, "需求原文")
    assert out["ready"] is True
    assert len(llm.calls) == 2
    assert "失败项" in llm.calls[1]  # 修复轮带上了失败项


def test_assess_repair_exhausted_raises():
    bad = dict(GOOD_ASSESS, ready=True, dims={**GOOD_ASSESS["dims"], "scope": {"status": "missing", "evidence": ""}})
    llm = MockLLM(json_queue=[bad, bad, bad])
    with pytest.raises(PipelineError, match="修复轮耗尽"):
        pipeline.assess(llm, "需求原文")
    assert len(llm.calls) == 3  # 1 次初始 + 2 次修复


# ---------- spec ----------

def test_generate_spec_ok():
    llm = MockLLM(json_queue=[GOOD_SPEC])
    spec = pipeline.generate_spec(llm, "需求")
    assert spec["title"] == "客户跟进工具"
    assert [f["fid"] for f in spec["features"]] == ["F1", "F2"]


def test_generate_spec_repair_invalid_priority():
    bad = {**GOOD_SPEC, "features": [{**GOOD_SPEC["features"][0], "priority": "urgent"},
                                     GOOD_SPEC["features"][1]]}
    llm = MockLLM(json_queue=[bad, GOOD_SPEC])
    spec = pipeline.generate_spec(llm, "需求")
    assert len(llm.calls) == 2
    assert spec["features"][0]["priority"] == "P0"


# ---------- PRD：章节校验与重试 ----------

def test_generate_prd_ok():
    llm = MockLLM(text_queue=[GOOD_PRD])
    md = pipeline.generate_prd(llm, GOOD_SPEC)
    assert "## 六、假设与风险" in md


def test_generate_prd_truncated_retry_then_fail():
    truncated = GOOD_PRD.replace("## 六、假设与风险\nr", "")  # 截掉最后一章
    llm = MockLLM(text_queue=[truncated, truncated])
    with pytest.raises(PipelineError, match="缺少必需章节"):
        pipeline.generate_prd(llm, GOOD_SPEC)
    assert len(llm.calls) == 2  # 初次 + 1 次重试


def test_generate_prd_retry_recovers():
    truncated = GOOD_PRD.replace("## 六、假设与风险\nr", "")
    llm = MockLLM(text_queue=[truncated, GOOD_PRD])
    md = pipeline.generate_prd(llm, GOOD_SPEC)
    assert "## 六、假设与风险" in md


# ---------- tech / tasks ----------

def test_generate_tech():
    llm = MockLLM(json_queue=[GOOD_TECH])
    tech = pipeline.generate_tech(llm, GOOD_SPEC, GOOD_PRD)
    assert len(tech["layers"]) == 4


def test_generate_tasks_repair_round():
    bad = {"tasks": [
        {"name": "a", "covers": ["F99"], "depends_on": [], "module": "", "acceptance": [], "priority": "P0"},
    ]}
    llm = MockLLM(json_queue=[bad, GOOD_TASKS])
    tasks = pipeline.generate_tasks(llm, GOOD_SPEC, GOOD_TECH)
    assert [t["tid"] for t in tasks] == ["T1", "T2", "T3"]
    assert "F99" in llm.calls[1]  # 失败项回传


def test_generate_tasks_exhausted():
    bad = {"tasks": [{"name": "a", "covers": [], "depends_on": [], "module": "",
                      "acceptance": [], "priority": "P0"}]}  # P0 永不被覆盖
    llm = MockLLM(json_queue=[bad, bad, bad])
    with pytest.raises(PipelineError):
        pipeline.generate_tasks(llm, GOOD_SPEC, GOOD_TECH)


def test_generate_tasks_deps_by_name_no_repair_needed():
    """真实故障形态：LLM 依赖写任务名 → Python 解析，一轮通过，不烧修复轮。"""
    by_name = {"tasks": [
        {"name": "工程初始化", "covers": [], "depends_on": [], "module": "基建",
         "desc": "", "acceptance": ["可运行"], "priority": "P0"},
        {"name": "客户列表", "covers": ["F1"], "depends_on": ["工程初始化"], "module": "客户",
         "desc": "", "acceptance": ["增删改查可用"], "priority": "P0"},
        {"name": "跟进提醒", "covers": ["F2"], "depends_on": ["客户列表"], "module": "提醒",
         "desc": "", "acceptance": ["到期出提醒"], "priority": "P1"},
    ]}
    llm = MockLLM(json_queue=[by_name])
    tasks = pipeline.generate_tasks(llm, GOOD_SPEC, GOOD_TECH)
    assert [t["tid"] for t in tasks] == ["T1", "T2", "T3"]
    assert tasks[1]["depends_on"] == ["T1"] and tasks[2]["depends_on"] == ["T2"]
    assert len(llm.calls) == 1  # 没有修复轮


# ---------- build_docs_md ----------

def _clean(obj):
    return {k: v for k, v in obj.items() if not k.startswith("_")}


def test_build_docs_md_full():
    assess = GOOD_ASSESS
    clarify = [{"question": "给谁用？", "answer": "小商家"}]
    md = pipeline.build_docs_md(
        "做个客户跟进工具", assess, clarify, _clean(GOOD_SPEC), GOOD_PRD,
        GOOD_TECH, GOOD_TASKS["tasks"], truncated=True)
    assert "原始需求" in md and "做个客户跟进工具" in md
    assert "被截断" in md
    assert "给谁用" in md and "小商家" in md
    assert "## 一、背景与目标" in md  # PRD 原样嵌入
    assert "| 前端 | Vue3" in md     # 选型表
    assert "| T2 | 客户列表" in md   # 任务表
    assert "(假设) 单人使用" in md


def test_build_docs_md_no_clarify():
    md = pipeline.build_docs_md("清晰需求", GOOD_ASSESS, [], _clean(GOOD_SPEC),
                                GOOD_PRD, GOOD_TECH, GOOD_TASKS["tasks"])
    assert "无澄清环节" in md


def test_build_docs_md_amendments():
    md = pipeline.build_docs_md("需求", GOOD_ASSESS, [], _clean(GOOD_SPEC),
                                GOOD_PRD, GOOD_TECH, GOOD_TASKS["tasks"],
                                amendments=[{"text": "加导出 Excel"}])
    assert "客户补充/变更记录" in md and "加导出 Excel" in md
