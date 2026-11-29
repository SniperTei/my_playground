"""编排核心：评估→澄清→（spec→PRD→选型→任务）→拼文档。

不用 agent 工具循环（无外部数据源）：全部是 chat_json/chat_text +
Python 确定性校验 + 失败回传修复（MAX_REPAIRS=2，仍败抛 PipelineError）。

llm 参数可注入 mock（测试用），默认用 app.llm 真实实现。
"""

from __future__ import annotations

import json

from . import prompts, schemas

MAX_REPAIRS = 2


class PipelineError(Exception):
    """LLM 调用/修复轮耗尽等失败（main.py 转 502）。"""


def _chat_json(llm, system: str, user: str, repair_user_fn=None, validate_fn=None,
               max_repairs: int = MAX_REPAIRS) -> dict:
    """chat_json + 校验 + 失败回传修复轮。validate_fn(out) -> (cleaned, errors)。

    返回 cleaned；spec/tasks 会带内部键 _valid_fids 等。
    """
    out = llm.chat_json(system, user)
    if validate_fn is None:
        if not isinstance(out, dict):
            raise PipelineError("LLM 返回的不是 JSON 对象")
        return out
    cleaned, errors = validate_fn(out)
    rounds = 0
    while errors and rounds < max_repairs:
        rounds += 1
        out = llm.chat_json(system, repair_user_fn(json.dumps(out, ensure_ascii=False), errors))
        cleaned, errors = validate_fn(out)
    if errors:
        raise PipelineError(f"修复轮耗尽仍有校验错误：{'；'.join(errors[:5])}")
    return cleaned


# ---------- [A] 评估 ----------

def assess(llm, brief: str) -> dict:
    """评估需求成熟度，返回 cleaned 评估结果。"""
    return _chat_json(llm, prompts.ASSESS_SYSTEM, prompts.assess_user(brief),
                      repair_user_fn=lambda _old, errs: prompts.assess_user(brief) +
                      prompts.REPAIR_SUFFIX + "\n失败项：\n" + "\n".join(f"- {e}" for e in errs),
                      validate_fn=lambda out: schemas.validate_assessment(out, brief))


# ---------- [A'] 澄清回合 ----------

def apply_answers(llm, brief: str, questions: list[dict],
                  answers: dict[str, str], action: str) -> tuple[dict, str]:
    """合并回答→重新评估。返回 (新评估, 新 brief)。"""
    new_brief = schemas.merge_answers(brief, questions, answers, action)
    return assess(llm, new_brief), new_brief


def _clean(obj: dict) -> dict:
    """剥掉 _ 开头的内部键（_valid_fids 等含 set，不可 json.dumps）。"""
    return {k: v for k, v in obj.items() if not k.startswith("_")}


# ---------- [C1] spec ----------

def generate_spec(llm, brief: str) -> dict:
    return _chat_json(llm, prompts.SPEC_SYSTEM, prompts.spec_user(brief),
                      repair_user_fn=lambda old, errs: prompts.spec_repair_user(brief, old, errs),
                      validate_fn=schemas.validate_spec)


# ---------- [C2] PRD ----------

_PRD_REQUIRED = ["## 一、背景与目标", "## 二、用户与场景", "## 三、功能需求",
                 "## 四、非功能需求", "## 五、范围外", "## 六、假设与风险"]


def _prd_missing_sections(md: str) -> list[str]:
    return [s for s in _PRD_REQUIRED if s not in md]


def generate_prd(llm, spec: dict) -> str:
    spec = _clean(spec)
    md = llm.chat_text(prompts.PRD_SYSTEM, prompts.prd_user(spec))
    missing = _prd_missing_sections(md)
    if missing:  # 截断/漏章节 → 重试 1 次
        md = llm.chat_text(prompts.PRD_SYSTEM, prompts.prd_repair_user(spec, md, missing))
        missing = _prd_missing_sections(md)
    if missing:
        raise PipelineError(f"PRD 缺少必需章节：{missing}")
    return md


# ---------- [C3] 技术选型 ----------

def generate_tech(llm, spec: dict, prd_md: str) -> dict:
    spec = _clean(spec)
    return _chat_json(llm, prompts.TECH_SYSTEM, prompts.tech_user(spec, prd_md),
                      validate_fn=schemas.validate_tech,
                      repair_user_fn=lambda old, errs: prompts.tech_user(spec, prd_md) +
                      prompts.REPAIR_SUFFIX + "\n失败项：\n" + "\n".join(f"- {e}" for e in errs))


# ---------- [C4] 任务拆解 ----------

def generate_tasks(llm, spec: dict, tech: dict) -> list[dict]:
    spec = _clean(spec)
    cleaned = _chat_json(llm, prompts.TASKS_SYSTEM, prompts.tasks_user(spec, tech),
                         repair_user_fn=lambda old, errs: prompts.tasks_repair_user(spec, tech, old, errs),
                         validate_fn=lambda out: schemas.validate_tasks(out, spec))
    return cleaned["tasks"]


# ---------- [D] 文档拼接 ----------

def build_docs_md(raw_text: str, assessment: dict, clarify_log: list[dict],
                  spec: dict, prd_md: str, tech: dict, tasks: list[dict],
                  truncated: bool = False, amendments: list[dict] | None = None) -> str:
    """纯 Python 拼接完整交付 markdown。spec 需已剥离内部键。"""
    parts: list[str] = []

    parts.append("# 需求分析报告\n")
    if truncated:
        parts.append("> ⚠️ 原始输入超过长度上限被截断，分析基于截断后的内容。\n")

    parts.append("## 零、原始需求与澄清记录\n")
    parts.append("<原始需求>\n" + raw_text + "\n</原始需求>\n")
    if clarify_log:
        parts.append("### 澄清问答\n")
        for item in clarify_log:
            parts.append(f"- **问：** {item['question']}\n  **答：** {item.get('answer') or '（跳过/未答）'}\n")
    else:
        parts.append("（输入即就绪，无澄清环节）\n")
    if amendments:
        parts.append("### 客户补充/变更记录\n")
        for i, a in enumerate(amendments, 1):
            parts.append(f"**变更 {i}：**\n\n<变更>\n{a.get('text')}\n</变更>\n\n")

    parts.append("## 〇、成熟度评估\n")
    dims = assessment.get("dims", {})
    status_zh = {"clear": "明确", "vague": "模糊", "missing": "缺失"}
    parts.append("| 维度 | 状态 | 依据 |\n|---|---|---|\n")
    for d, info in dims.items():
        parts.append(f"| {d} | {status_zh.get(info['status'], info['status'])} "
                     f"| {(info.get('evidence') or '—')[:120]} |\n")

    parts.append("## 附录：假设与风险\n")
    for a in spec.get("assumptions", []):
        parts.append(f"- 假设：{a}\n")
    for r in spec.get("risks", []):
        parts.append(f"- 风险：{r}\n")

    parts.append("\n---\n\n")
    parts.append(prd_md.rstrip() + "\n")

    parts.append("\n---\n\n# 技术选型\n")
    parts.append("| 层 | 推荐 | 理由 | 备选 |\n|---|---|---|---|\n")
    for l in tech.get("layers", []):
        alt = "；".join(l.get("alternatives", []))
        parts.append(f"| {l['layer']} | {l['recommendation']} | {l.get('reason', '')[:150]} | {alt} |\n")

    parts.append("\n---\n\n# 任务拆解\n")
    parts.append("| 编号 | 任务 | 模块 | 覆盖 | 依赖 | 优先级 | 验收 |\n|---|---|---|---|---|---|---|\n")
    for t in tasks:
        cov = "、".join(t.get("covers", [])) or "—"
        dep = "、".join(t.get("depends_on", [])) or "—"
        acc = "；".join(t.get("acceptance", []))[:150]
        parts.append(f"| {t['tid']} | {t['name']} | {t.get('module', '')} | {cov} | {dep} "
                     f"| {t.get('priority', 'P1')} | {acc} |\n")

    return "".join(parts)
