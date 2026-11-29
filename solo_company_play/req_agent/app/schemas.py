"""确定性校验与清洗（Python 侧，不信任 LLM 输出）。

每个 validate_* 返回 (cleaned, errors)：cleaned 是修补过编号/字段的 dict，
errors 是修复轮要回传给 LLM 的错误列表（空列表 = 通过）。
"""

from __future__ import annotations

# 7 个成熟度维度；P0 = 必须明确才能直接生成
DIMS = ["goal", "users", "scope", "func_detail", "data", "non_func", "constraints"]
P0_DIMS = {"goal", "users", "scope"}

PRIORITIES = {"P0", "P1", "P2"}


def _ensure_str_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    return [str(x) for x in v if str(x).strip()]


# ---------- [A] 评估 ----------

def validate_assessment(out: dict, brief: str) -> tuple[dict, list[str]]:
    """校验评估结果；ready 按 P0 维度状态兜底重算，qid 重编。"""
    errors: list[str] = []
    dims = out.get("dims")
    if not isinstance(dims, dict):
        errors.append("dims 必须是对象，键为 goal/users/scope/func_detail/data/non_func/constraints")
        dims = {}

    cleaned_dims: dict[str, dict] = {}
    for d in DIMS:
        raw = dims.get(d)
        if not isinstance(raw, dict):
            cleaned_dims[d] = {"status": "missing", "evidence": "", "note": "LLM 未提供该维度"}
            errors.append(f"dims.{d} 缺失或不是对象")
            continue
        status = raw.get("status")
        if status not in ("clear", "vague", "missing"):
            errors.append(f"dims.{d}.status 必须是 clear/vague/missing，收到 {status!r}")
            status = "missing"
        cleaned_dims[d] = {"status": status, "evidence": str(raw.get("evidence") or "")[:500]}

    # 兜底重算 ready：P0 维度全部 clear 才算 ready
    ready = all(cleaned_dims[d]["status"] == "clear" for d in P0_DIMS)
    if out.get("ready") is not ready:
        errors.append(f"ready 字段与 P0 维度状态不符，已按维度兜底重算为 {ready}")

    summary = str(out.get("summary") or "").strip()
    if not summary:
        errors.append("summary 缺失")

    questions = out.get("questions")
    if not isinstance(questions, list):
        questions = []
        errors.append("questions 必须是数组")

    cleaned_qs: list[dict] = []
    for i, q in enumerate(questions, 1):
        if not isinstance(q, dict):
            errors.append(f"questions[{i}] 不是对象")
            continue
        text = str(q.get("question") or "").strip()
        if not text:
            errors.append(f"questions[{i}].question 缺失")
            continue
        cleaned_qs.append({
            "qid": f"Q{i}",
            "question": text,
            "why": str(q.get("why") or "").strip()[:300],
            "example": str(q.get("example") or "").strip()[:300],
        })

    # 不 ready 却没有问题；ready 却带了问题
    if not ready and not cleaned_qs:
        errors.append("需求未就绪但 questions 为空，请针对 vague/missing 的维度提出澄清问题")
    if ready and cleaned_qs:
        cleaned_qs = []

    cleaned = {"ready": ready, "summary": summary, "dims": cleaned_dims, "questions": cleaned_qs}
    return cleaned, errors


def merge_answers(brief: str, questions: list[dict], answers: dict[str, str],
                  action: str) -> str:
    """把用户回答（或跳过标记）合并进 brief，形成新一轮评估输入。"""
    lines = [brief]
    lines.append("\n## 客户补充信息（澄清记录）")
    if action == "skip":
        lines.append("- （客户/用户选择跳过本轮澄清，以下按现有信息处理）")
    else:
        for q in questions:
            qid = q.get("qid") or ""
            ans = str(answers.get(qid) or "").strip()
            label = q.get("question") or qid
            if ans:
                lines.append(f"- 问：{label}\n  答：{ans}")
            else:
                lines.append(f"- 问：{label}\n  答：（未回答）")
    return "\n".join(lines)


# ---------- [C1] spec ----------

def validate_spec(out: dict) -> tuple[dict, list[str]]:
    errors: list[str] = []
    title = str(out.get("title") or "").strip()
    if not title:
        errors.append("title 缺失")

    goals = _ensure_str_list(out.get("goals"))
    if not goals:
        errors.append("goals 必须是非空字符串数组")

    stories = out.get("user_stories")
    if not isinstance(stories, list):
        stories = []
        errors.append("user_stories 必须是数组")

    raw_features = out.get("features")
    if not isinstance(raw_features, list) or not raw_features:
        errors.append("features 必须是非空数组")
        raw_features = []

    features: list[dict] = []
    valid_fids: set[str] = set()
    for i, f in enumerate(raw_features, 1):
        if not isinstance(f, dict):
            errors.append(f"features[{i}] 不是对象")
            continue
        name = str(f.get("name") or "").strip()
        if not name:
            errors.append(f"features[{i}].name 缺失")
            continue
        fid = f"F{i}"
        valid_fids.add(fid)
        priority = str(f.get("priority") or "").strip().upper()
        if priority not in PRIORITIES:
            errors.append(f"feature「{name}」priority 必须是 P0/P1/P2，收到 {priority!r}")
            priority = "P1"  # 兜底但记录错误，修复轮让 LLM 改
        features.append({
            "fid": fid,
            "name": name,
            "desc": str(f.get("desc") or "").strip()[:500],
            "priority": priority,
            "acceptance": _ensure_str_list(f.get("acceptance")),
        })

    p0_p1 = {f["fid"] for f in features if f["priority"] in ("P0", "P1")}

    cleaned = {
        "title": title,
        "goals": goals,
        "user_stories": [str(s)[:500] for s in stories if str(s).strip()],
        "features": features,
        "non_func": _ensure_str_list(out.get("non_func")),
        "out_of_scope": _ensure_str_list(out.get("out_of_scope")),
        "assumptions": _ensure_str_list(out.get("assumptions")),
        "risks": _ensure_str_list(out.get("risks")),
    }
    cleaned["_valid_fids"] = valid_fids
    cleaned["_p0_p1_fids"] = p0_p1
    return cleaned, errors


# ---------- [C3] 技术选型 ----------

TECH_LAYERS = ["前端", "后端", "存储", "部署"]


def validate_tech(out: dict) -> tuple[dict, list[str]]:
    errors: list[str] = []
    raw_layers = out.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        errors.append("layers 必须是非空数组")
        raw_layers = []

    layers: list[dict] = []
    for i, l in enumerate(raw_layers, 1):
        if not isinstance(l, dict):
            errors.append(f"layers[{i}] 不是对象")
            continue
        name = str(l.get("layer") or "").strip()
        rec = str(l.get("recommendation") or "").strip()
        if not name or not rec:
            errors.append(f"layers[{i}] 的 layer/recommendation 缺失")
            continue
        layers.append({
            "layer": name,
            "recommendation": rec,
            "reason": str(l.get("reason") or "").strip()[:500],
            "alternatives": _ensure_str_list(l.get("alternatives")),
        })
    if not layers:
        errors.append("layers 至少要有一项有效选型")

    return {"layers": layers}, errors


# ---------- [C4] 任务拆解 ----------

def _topo_sort(tasks: list[dict]) -> list[dict]:
    """稳定拓扑排序：被依赖者在前，同层保持原相对顺序；循环依赖部分原样垫底。

    排序后按新顺序重编号 T1..Tn，并同步改写 depends_on。
    """
    placed: set[str] = set()
    ordered: list[dict] = []
    remaining = list(tasks)
    while remaining:
        ready = [t for t in remaining if all(d in placed for d in t["depends_on"])]
        if not ready:  # 剩余互相成环，原样接尾
            ordered.extend(remaining)
            break
        ordered.extend(ready)
        placed.update(t["tid"] for t in ready)
        remaining = [t for t in remaining if t not in ready]

    old2new = {t["tid"]: f"T{i}" for i, t in enumerate(ordered, 1)}
    for i, t in enumerate(ordered, 1):
        t["tid"] = f"T{i}"
        t["depends_on"] = [old2new[d] for d in t["depends_on"]]
    return ordered

def validate_tasks(out: dict, spec: dict) -> tuple[dict, list[str]]:
    errors: list[str] = []
    feats = spec.get("features", [])
    valid_fids: set[str] = spec.get("_valid_fids") or {f"F{i}" for i, f in enumerate(feats, 1)}
    p0_p1: set[str] = spec.get("_p0_p1_fids") or {f"F{i}" for i, f in enumerate(feats, 1)
                                                  if f.get("priority") in ("P0", "P1")}

    raw_tasks = out.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        errors.append("tasks 必须是非空数组")
        raw_tasks = []

    tasks: list[dict] = []
    for i, t in enumerate(raw_tasks, 1):
        if not isinstance(t, dict):
            errors.append(f"tasks[{i}] 不是对象")
            continue
        name = str(t.get("name") or "").strip()
        if not name:
            errors.append(f"tasks[{i}].name 缺失")
            continue
        tid = f"T{i}"

        covers = _ensure_str_list(t.get("covers"))
        bad_covers = [c for c in covers if c not in valid_fids]
        if bad_covers:
            errors.append(f"任务「{name}」covers 引用了不存在的功能编号 {bad_covers}，"
                          f"合法编号：{sorted(valid_fids)}")
        covers = [c for c in covers if c in valid_fids]

        tasks.append({
            "tid": tid,
            "name": name,
            "module": str(t.get("module") or "").strip()[:100],
            "desc": str(t.get("desc") or "").strip()[:500],
            "covers": covers,
            "depends_on": _ensure_str_list(t.get("depends_on")),
            "acceptance": _ensure_str_list(t.get("acceptance")),
            "priority": str(t.get("priority") or "").strip().upper() or "P1",
        })

    # 依赖解析：LLM 常写任务名而非编号（甚至前向引用）——机械修正归 Python，不浪费修复轮
    all_tids = {t["tid"] for t in tasks}
    name2tid = {}
    for t in tasks:
        name2tid.setdefault(t["name"], t["tid"])
    unresolved_all: list[str] = []
    for t in tasks:
        resolved: list[str] = []
        for d in t["depends_on"]:
            if d in all_tids:
                resolved.append(d)
            elif d in name2tid:
                resolved.append(name2tid[d])
            else:
                unresolved_all.append(f"{t['tid']}「{t['name']}」→ {d!r}")
        # 去重且去掉自依赖
        t["depends_on"] = [d for d in dict.fromkeys(resolved) if d != t["tid"]]

    # 拓扑排序（稳定：同层保持原相对顺序）+ 依新顺序重编号，被依赖者保证在前
    tasks = _topo_sort(tasks)

    if unresolved_all:
        mapping = "；".join(f"{t['tid']}={t['name']}" for t in tasks)
        errors.append(f"depends_on 里这些引用既不是任务编号也不是任务名，已剔除："
                      f"{'、'.join(unresolved_all)}。任务编号对照：{mapping}")

    # P0/P1 功能必须被覆盖（基建任务 covers=[] 豁免）
    covered: set[str] = set()
    for t in tasks:
        covered.update(t["covers"])
    uncovered = p0_p1 - covered
    if tasks and uncovered:
        errors.append(f"P0/P1 功能 {sorted(uncovered)} 没有被任何任务覆盖，"
                      f"请补充对应任务或在 covers 中引用")

    return {"tasks": tasks}, errors


# ---------- 输入长度 ----------

MAX_INPUT_CHARS = 15000


def clamp_input(text: str) -> tuple[str, bool]:
    """超长截断；返回 (text, was_truncated)。"""
    if len(text) > MAX_INPUT_CHARS:
        return text[:MAX_INPUT_CHARS], True
    return text, False
