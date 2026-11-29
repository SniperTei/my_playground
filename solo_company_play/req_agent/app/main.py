"""FastAPI 表现层：评估/澄清/分段生成/导出端点。

会话纯内存（TTL 2h）；生成端点同步阻塞（30-90s），前端负责防重复点击。
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import pipeline, schemas, sessions
from . import llm as _llm

app = FastAPI(title="需求分析 Agent", version="0.1.0")

MAX_CLARIFY_ROUNDS = 2

_STATIC = Path(__file__).resolve().parent / "static"


# ---------- 请求模型 ----------

class AnalyzeReq(BaseModel):
    text: str


class ClarifyReq(BaseModel):
    session_id: str
    answers: dict[str, str] = {}
    action: str = "submit"  # submit | skip


class SidReq(BaseModel):
    session_id: str


# ---------- 辅助 ----------

def _session(sid: str) -> dict:
    try:
        return sessions.get_session(sid)
    except KeyError:
        raise HTTPException(404, "会话不存在或已过期（2 小时未活跃），请重新输入需求")


def _assess_response(sid: str, s: dict) -> dict:
    a = s["assessment"]
    return {
        "session_id": sid,
        "ready": a["ready"],
        "summary": a["summary"],
        "dims": a["dims"],
        "questions": a["questions"],
        "round": s["round"],
    }


def _strip_spec(spec: dict) -> dict:
    return {k: v for k, v in spec.items() if not k.startswith("_")}


def _require_assessment(s: dict) -> dict:
    if not s.get("assessment"):
        raise HTTPException(422, "请先调用 /api/analyze 完成需求评估")
    return s["assessment"]


# ---------- 端点 ----------

@app.post("/api/analyze")
def analyze(req: AnalyzeReq):
    """原始输入 → 评估成熟度 + 澄清问题。"""
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(422, "需求输入不能为空")
    text, truncated = schemas.clamp_input(text)

    sid, s = sessions.new_session(text)
    try:
        assessment = pipeline.assess(_llm, s["brief"])
    except Exception as e:
        _discard_session(sid)
        raise HTTPException(502, f"评估失败：{e}")
    sessions.update_session(sid, assessment=assessment, truncated=truncated)
    return _assess_response(sid, {**s, "assessment": assessment})


def _discard_session(sid: str) -> None:
    sessions._SESSIONS.pop(sid, None)


@app.post("/api/clarify")
def clarify(req: ClarifyReq):
    """提交澄清回答（或跳过）→ 合并进 brief → 重新评估。"""
    if req.action not in ("submit", "skip"):
        raise HTTPException(422, "action 只能是 submit 或 skip")
    s = _session(req.session_id)
    _require_assessment(s)
    a = s["assessment"]
    if a["ready"]:
        raise HTTPException(422, "需求已就绪，无需澄清，可直接生成")

    new_round = s["round"] + 1
    if new_round > MAX_CLARIFY_ROUNDS:
        raise HTTPException(422, f"澄清最多 {MAX_CLARIFY_ROUNDS} 轮，请直接生成")

    try:
        assessment, new_brief = pipeline.apply_answers(
            _llm, s["brief"], a["questions"], req.answers, req.action)
    except Exception as e:
        raise HTTPException(502, f"重新评估失败：{e}")

    # 审计记录：本轮问答进 clarify_log（跳过记一条 skip）
    log = list(s.get("clarify_log") or [])
    if req.action == "skip":
        log.append({"question": "（本轮澄清被跳过）", "answer": None})
    else:
        for q in a["questions"]:
            log.append({"question": q["question"], "answer": req.answers.get(q.get("qid"))})

    # 达到轮数上限仍不 ready → 强制放行：清空问题，前端自然进入生成态
    forced = False
    if not assessment["ready"] and new_round >= MAX_CLARIFY_ROUNDS:
        forced = True
        assessment = {**assessment, "questions": []}

    sessions.update_session(req.session_id, brief=new_brief, round=new_round,
                            assessment=assessment, clarify_log=log)
    resp = _assess_response(req.session_id, sessions.get_session(req.session_id))
    resp["forced"] = forced
    return resp


@app.post("/api/generate/prd")
def generate_prd(req: SidReq):
    """C1 spec + C2 PRD（spec 是后续两段的前置，所以在这一步一起出）。"""
    s = _session(req.session_id)
    _require_assessment(s)
    if not s.get("spec"):
        try:
            spec = pipeline.generate_spec(_llm, s["brief"])
            prd_md = pipeline.generate_prd(_llm, spec)
        except Exception as e:
            raise HTTPException(502, f"生成失败：{e}")
        sessions.update_session(req.session_id, spec=spec, prd_md=prd_md)
    return {"prd_md": s["prd_md"], "spec": _strip_spec(s["spec"])}


@app.post("/api/generate/tech")
def generate_tech(req: SidReq):
    s = _session(req.session_id)
    if not s.get("spec") or not s.get("prd_md"):
        raise HTTPException(422, "请先生成 PRD（/api/generate/prd）")
    if not s.get("tech"):
        try:
            tech = pipeline.generate_tech(_llm, s["spec"], s["prd_md"])
        except Exception as e:
            raise HTTPException(502, f"生成失败：{e}")
        sessions.update_session(req.session_id, tech=tech)
    return {"tech": s["tech"]}


@app.post("/api/generate/tasks")
def generate_tasks(req: SidReq):
    s = _session(req.session_id)
    if not s.get("spec") or not s.get("tech"):
        raise HTTPException(422, "请先生成 PRD 与技术选型")
    if not s.get("tasks"):
        try:
            tasks = pipeline.generate_tasks(_llm, s["spec"], s["tech"])
        except Exception as e:
            raise HTTPException(502, f"生成失败：{e}")
        sessions.update_session(req.session_id, tasks=tasks)
    return {"tasks": s["tasks"]}


@app.post("/api/regen/{part}")
def regen(part: str, req: SidReq):
    """强制重生成单段：清掉该段及下游缓存后按序重建（prd→顺带清 tech/tasks）。"""
    if part not in ("prd", "tech", "tasks"):
        raise HTTPException(422, "part 只能是 prd/tech/tasks")
    s = _session(req.session_id)
    _require_assessment(s)

    if part == "prd":
        try:
            spec = pipeline.generate_spec(_llm, s["brief"])
            prd_md = pipeline.generate_prd(_llm, spec)
            tech = pipeline.generate_tech(_llm, spec, prd_md)
            tasks = pipeline.generate_tasks(_llm, spec, tech)
        except Exception as e:
            raise HTTPException(502, f"生成失败：{e}")
        sessions.update_session(req.session_id, spec=spec, prd_md=prd_md, tech=tech, tasks=tasks)
        return {"prd_md": prd_md, "spec": _strip_spec(spec)}

    if not s.get("spec") or not s.get("prd_md"):
        raise HTTPException(422, "请先生成 PRD")
    if part == "tech":
        try:
            tech = pipeline.generate_tech(_llm, s["spec"], s["prd_md"])
            tasks = pipeline.generate_tasks(_llm, s["spec"], tech)
        except Exception as e:
            raise HTTPException(502, f"生成失败：{e}")
        sessions.update_session(req.session_id, tech=tech, tasks=tasks)
        return {"tech": tech}

    if not s.get("tech"):
        raise HTTPException(422, "请先生成技术选型")
    try:
        tasks = pipeline.generate_tasks(_llm, s["spec"], s["tech"])
    except Exception as e:
        raise HTTPException(502, f"生成失败：{e}")
    sessions.update_session(req.session_id, tasks=tasks)
    return {"tasks": tasks}


class AmendReq(BaseModel):
    session_id: str
    text: str


@app.post("/api/amend")
def amend(req: AmendReq):
    """看完三件套后客户补充/变更需求：追加进 brief 重新评估，并清空已生成结果。"""
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(422, "变更内容不能为空")
    s = _session(req.session_id)
    _require_assessment(s)
    text, truncated = schemas.clamp_input(text)

    new_brief = (s["brief"] + f"\n\n## 客户补充/变更（第 {len(s.get('amendments') or []) + 1} 次）\n" + text)
    try:
        assessment = pipeline.assess(_llm, new_brief)
    except Exception as e:
        raise HTTPException(502, f"重新评估失败：{e}")

    # 变更使旧三件套失效：全部清空，生成端点会基于新 brief 重建
    amendments = list(s.get("amendments") or []) + [{"text": text}]
    sessions.update_session(req.session_id, brief=new_brief, amendments=amendments,
                            assessment=assessment, round=0,
                            spec=None, prd_md=None, tech=None, tasks=None)
    resp = _assess_response(req.session_id, sessions.get_session(req.session_id))
    resp["invalidated"] = True
    return resp


@app.get("/api/session/{sid}")
def get_session_state(sid: str):
    """刷新恢复：返回会话全量。"""
    s = _session(sid)
    return {
        "session_id": sid,
        "ready": bool(s.get("assessment") and s["assessment"]["ready"]),
        "summary": (s.get("assessment") or {}).get("summary", ""),
        "dims": (s.get("assessment") or {}).get("dims", {}),
        "questions": (s.get("assessment") or {}).get("questions", []),
        "round": s.get("round", 0),
        "raw_text": s.get("raw_text", ""),
        "clarify_log": s.get("clarify_log", []),
        "amendments": s.get("amendments", []),
        "spec": _strip_spec(s["spec"]) if s.get("spec") else None,
        "prd_md": s.get("prd_md"),
        "tech": s.get("tech"),
        "tasks": s.get("tasks"),
    }


@app.get("/api/export/{sid}")
def export_md(sid: str, part: str = "all"):
    """导出 markdown：part=all（完整报告）| prd（仅 PRD）。"""
    s = _session(sid)
    _require_assessment(s)
    if part not in ("all", "prd"):
        raise HTTPException(422, "part 只能是 all 或 prd")

    if part == "prd":
        if not s.get("prd_md"):
            raise HTTPException(422, "PRD 尚未生成")
        content, fname = s["prd_md"], "PRD.md"
    else:
        for key, hint in [("prd_md", "PRD"), ("tech", "技术选型"), ("tasks", "任务拆解")]:
            if not s.get(key):
                raise HTTPException(422, f"{hint} 尚未生成")
        content = pipeline.build_docs_md(
            s["raw_text"], s["assessment"], s.get("clarify_log") or [],
            _strip_spec(s["spec"]), s["prd_md"], s["tech"], s["tasks"],
            truncated=bool(s.get("truncated")), amendments=s.get("amendments") or [])
        fname = "需求分析报告.md"

    quoted = urllib.parse.quote(fname)
    return Response(content=content, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})


@app.get("/")
def index():
    return FileResponse(_STATIC / "index.html",
                        headers={"Cache-Control": "no-cache"})
