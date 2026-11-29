"""真实 DeepSeek 冒烟测试（REQ_SMOKE=1 才跑，平时跳过，防止烧 key / CI 失败）。

只断结构（章节齐全、P0 覆盖、编号合法），不断内容质量。
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

pytestmark = pytest.mark.skipif(
    os.environ.get("REQ_SMOKE") != "1", reason="需要 REQ_SMOKE=1（真实调用 DeepSeek，约 1-2 分钟）")

from app import pipeline, schemas  # noqa: E402


VAGUE = "帮我做个客户跟进小工具"  # 模糊一句话：应触发澄清


def test_vague_input_full_flow():
    llm = __import__("app.llm", fromlist=["chat_json"])
    assessment = pipeline.assess(llm, VAGUE)
    # 模糊输入：要么直接 ready（P0 全 clear），要么有结构化澄清问题
    assert assessment["summary"]
    assert all(d["status"] in ("clear", "vague", "missing") for d in assessment["dims"].values())
    if not assessment["ready"]:
        assert 1 <= len(assessment["questions"]) <= 5
        assert all(q["qid"] and q["question"] for q in assessment["questions"])
        # 模拟客户回答 → 重新评估
        answers = {q["qid"]: f"（示例回答）{q['question']}——小商家自己用，记客户和跟进记录就行" for q in assessment["questions"]}
        assessment, brief = pipeline.apply_answers(llm, VAGUE, assessment["questions"], answers, "submit")
    else:
        brief = VAGUE

    spec = pipeline.generate_spec(llm, brief)
    assert spec["title"] and spec["goals"]
    fids = {f["fid"] for f in spec["features"]}
    assert len(fids) >= 3
    assert all(f["priority"] in ("P0", "P1", "P2") and f["acceptance"] for f in spec["features"])
    spec = {**spec, "_valid_fids": fids,
            "_p0_p1_fids": {f["fid"] for f in spec["features"] if f["priority"] in ("P0", "P1")}}

    prd_md = pipeline.generate_prd(llm, spec)
    for sec in ["## 一、背景与目标", "## 二、用户与场景", "## 三、功能需求",
                "## 四、非功能需求", "## 五、范围外", "## 六、假设与风险"]:
        assert sec in prd_md, f"PRD 缺章节 {sec}"

    tech = pipeline.generate_tech(llm, spec, prd_md)
    assert {l["layer"] for l in tech["layers"]} == {"前端", "后端", "存储", "部署"}
    joined = " ".join(l["recommendation"] + l["reason"] for l in tech["layers"])
    assert "Kubernetes" not in joined and "微服务" not in joined  # 反过度设计

    tasks = pipeline.generate_tasks(llm, spec, tech)
    tids = [t["tid"] for t in tasks]
    assert 8 <= len(tasks) <= 25
    assert tids == [f"T{i}" for i in range(1, len(tasks) + 1)]
    covered = {c for t in tasks for c in t["covers"]}
    p0p1 = {f["fid"] for f in spec["features"] if f["priority"] in ("P0", "P1")}
    assert p0p1 <= covered, f"P0/P1 未被覆盖：{p0p1 - covered}"

    md = pipeline.build_docs_md(VAGUE, assessment, [], spec, prd_md, tech, tasks)
    assert "任务拆解" in md and "技术选型" in md and prd_md in md
    print(f"\n[smoke] spec={len(spec['features'])}功能 任务={len(tasks)} PRD={len(prd_md)}字")


def test_detailed_input_skips_clarify():
    """清晰详单输入：应 ready=true 直接生成，questions=[]。"""
    llm = __import__("app.llm", fromlist=["chat_json"])
    detailed = (
        "客户是做外贸的小商家（1人用）。要做一个记账工具：每天把收入支出发一句话给系统，"
        "系统自动分类记账（餐饮/物流/采购/其他），月底按分类出汇总报表。"
        "数据只存本地 SQLite，网页访问，手机上能用。不需要多人、不需要对接银行。"
        "预算一周内做完，技术栈用 Python。")
    assessment = pipeline.assess(llm, detailed)
    assert assessment["ready"] is True
    assert assessment["questions"] == []
