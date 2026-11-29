"""schemas 确定性校验测试：ready 兜底、编号重编、引用合法性、输入截断。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import schemas


def _dims(**kw):
    """快速构造 dims：默认全 clear，覆盖指定维度。"""
    base = {d: {"status": "clear", "evidence": "原文"} for d in schemas.DIMS}
    for k, v in kw.items():
        base[k] = {"status": v, "evidence": ""}
    return base


# ---------- 评估 ----------

def test_assess_ready_fallback_when_llm_lies():
    """LLM 说 ready=true 但 scope 缺失 → 兜底重算为 False。"""
    out = {"ready": True, "summary": "做个工具", "dims": _dims(scope="missing"), "questions": []}
    cleaned, errors = schemas.validate_assessment(out, "原文")
    assert cleaned["ready"] is False
    assert any("兜底重算" in e for e in errors)


def test_assess_ready_clears_questions():
    """ready=true 时残留 questions 被清空。"""
    out = {"ready": True, "summary": "s", "dims": _dims(),
           "questions": [{"question": "还问什么", "why": "", "example": ""}]}
    cleaned, errors = schemas.validate_assessment(out, "原文")
    assert cleaned["ready"] is True and cleaned["questions"] == []


def test_assess_qid_renumbered():
    out = {"ready": False, "summary": "s", "dims": _dims(goal="vague"),
           "questions": [{"question": "q1", "why": "w", "example": "e"},
                         {"question": "q2", "why": "", "example": ""},
                         {"question": "", "why": "x", "example": ""}]}  # 无问题文本，丢弃
    cleaned, _ = schemas.validate_assessment(out, "原文")
    assert [q["qid"] for q in cleaned["questions"]] == ["Q1", "Q2"]


def test_assess_not_ready_but_no_questions_is_error():
    out = {"ready": False, "summary": "s", "dims": _dims(goal="missing"), "questions": []}
    _, errors = schemas.validate_assessment(out, "原文")
    assert any("questions 为空" in e for e in errors)


# ---------- spec ----------

def test_spec_fid_renumber_and_priority_fallback():
    out = {"title": "t", "goals": ["g"],
           "features": [{"name": "a", "priority": "P0", "desc": "", "acceptance": ["x"]},
                        {"name": "b", "priority": "urgent"},   # 非法 → 报错+兜底 P1
                        {"name": "", "priority": "P0"},        # 无名 → 丢弃
                        "not-a-dict"]}
    cleaned, errors = schemas.validate_spec(out)
    assert [f["fid"] for f in cleaned["features"]] == ["F1", "F2"]
    assert cleaned["features"][1]["priority"] == "P1"
    assert cleaned["_p0_p1_fids"] == {"F1", "F2"}
    assert len(errors) >= 2


def test_spec_missing_core_fields():
    cleaned, errors = schemas.validate_spec({"features": [{"name": "x", "priority": "P0"}]})
    assert not cleaned["title"] and not cleaned["goals"]
    assert any("title" in e for e in errors) and any("goals" in e for e in errors)


# ---------- 技术选型 ----------

def test_tech_layers_cleaned():
    out = {"layers": [{"layer": "前端", "recommendation": "Vue3", "reason": "r",
                       "alternatives": ["React", ""]},
                      {"layer": "", "recommendation": ""},  # 丢弃
                      "bad"]}
    cleaned, errors = schemas.validate_tech(out)
    assert len(cleaned["layers"]) == 1
    assert cleaned["layers"][0]["alternatives"] == ["React"]
    assert errors  # 丢弃的条目有报错


# ---------- 任务 ----------

def _spec(fids_p0=("F1",), fids_all=("F1", "F2")):
    feats = [{"fid": f, "name": f, "desc": "", "priority": "P0" if f in fids_p0 else "P2",
              "acceptance": []} for f in fids_all]
    return {"features": feats}


def test_tasks_covers_must_reference_valid_fids():
    out = {"tasks": [{"name": "t1", "covers": ["F99"], "depends_on": [],
                      "desc": "", "module": "", "acceptance": [], "priority": "P0"}]}
    cleaned, errors = schemas.validate_tasks(out, _spec())
    assert cleaned["tasks"][0]["covers"] == []  # 非法引用被剔除
    assert any("F99" in e for e in errors)


def test_tasks_uncovered_p0_is_error():
    out = {"tasks": [{"name": "基建", "covers": [], "depends_on": [],
                      "desc": "", "module": "", "acceptance": [], "priority": "P0"}]}
    _, errors = schemas.validate_tasks(out, _spec())
    assert any("没有被任何任务覆盖" in e for e in errors)


def test_tasks_forward_dependency_autofixed_by_topo():
    """前向依赖不再报错：拓扑排序自动把被依赖者挪到前面并重编号。"""
    out = {"tasks": [
        {"name": "后做的", "covers": ["F1"], "depends_on": ["T2"],
         "desc": "", "module": "", "acceptance": [], "priority": "P0"},
        {"name": "先做的", "covers": ["F1"], "depends_on": [],
         "desc": "", "module": "", "acceptance": [], "priority": "P0"},
    ]}
    cleaned, errors = schemas.validate_tasks(out, _spec())
    assert errors == []
    ts = cleaned["tasks"]
    assert [t["tid"] for t in ts] == ["T1", "T2"]
    assert ts[0]["name"] == "先做的"
    assert ts[1]["name"] == "后做的" and ts[1]["depends_on"] == ["T1"]


def test_tasks_dep_by_name_resolved():
    """LLM 用任务名代替编号 → 自动解析成对应 tid。"""
    out = {"tasks": [
        {"name": "工程初始化", "covers": [], "depends_on": [], "module": "",
         "desc": "", "acceptance": [], "priority": "P0"},
        {"name": "实现F1", "covers": ["F1"], "depends_on": ["工程初始化"],
         "desc": "", "module": "", "acceptance": [], "priority": "P0"},
        {"name": "依赖两层", "covers": ["F1"], "depends_on": ["实现F1", "T1"],
         "desc": "", "module": "", "acceptance": [], "priority": "P1"},
    ]}
    cleaned, errors = schemas.validate_tasks(out, _spec())
    assert errors == []
    assert cleaned["tasks"][1]["depends_on"] == ["T1"]
    assert cleaned["tasks"][2]["depends_on"] == ["T2", "T1"]  # 重编号后映射正确


def test_tasks_unresolvable_dep_error_with_mapping():
    out = {"tasks": [
        {"name": "实现F1", "covers": ["F1"], "depends_on": ["不存在的任务"],
         "desc": "", "module": "", "acceptance": [], "priority": "P0"},
    ]}
    cleaned, errors = schemas.validate_tasks(out, _spec())
    assert cleaned["tasks"][0]["depends_on"] == []
    assert any("已剔除" in e and "对照" in e for e in errors)


def test_tasks_cycle_falls_back_in_place():
    out = {"tasks": [
        {"name": "a", "covers": [], "depends_on": ["T2"], "module": "",
         "desc": "", "acceptance": [], "priority": "P1"},
        {"name": "b", "covers": ["F1"], "depends_on": ["T1"], "module": "",
         "desc": "", "acceptance": [], "priority": "P1"},
    ]}
    cleaned, _errors = schemas.validate_tasks(out, _spec())
    # 环不炸：保持原相对顺序垫底
    assert [t["name"] for t in cleaned["tasks"]] == ["a", "b"]


def test_tasks_happy_path():
    out = {"tasks": [
        {"name": "基建", "covers": [], "depends_on": [], "module": "工程",
         "desc": "", "acceptance": ["可运行"], "priority": "P0"},
        {"name": "实现F1", "covers": ["F1"], "depends_on": ["T1"], "module": "core",
         "desc": "", "acceptance": ["闭环"], "priority": "P0"},
    ]}
    cleaned, errors = schemas.validate_tasks(out, _spec())
    assert errors == []
    assert [t["tid"] for t in cleaned["tasks"]] == ["T1", "T2"]
    assert cleaned["tasks"][1]["depends_on"] == ["T1"]


# ---------- 输入截断 ----------

def test_clamp_input():
    short, flag = schemas.clamp_input("短文本")
    assert short == "短文本" and flag is False
    long = "x" * (schemas.MAX_INPUT_CHARS + 1)
    clamped, flag = schemas.clamp_input(long)
    assert len(clamped) == schemas.MAX_INPUT_CHARS and flag is True


# ---------- merge_answers ----------

def test_merge_answers_appends_to_brief():
    qs = [{"qid": "Q1", "question": "给谁用？"}]
    merged = schemas.merge_answers("原始需求", qs, {"Q1": "小商家"}, "submit")
    assert "原始需求" in merged and "小商家" in merged
    skipped = schemas.merge_answers("原始需求", qs, {}, "skip")
    assert "跳过" in skipped
