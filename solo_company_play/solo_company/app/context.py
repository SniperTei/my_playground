"""每日 task 构建：老板背景 + 昨日摘要。

老板背景持久化在 data/background.json（独立于营业 DB，清库/重启都不丢），
UI 可编辑。空 = 真的什么都不注入，Agent 只知道老板交代过的内容。
"""

from __future__ import annotations

import json

from . import paths, prompts

BACKGROUND_KEYS = ("company_goal", "founder_profile", "products_material")


# ---------------------------------------------------------------- 画像/产品


def load_background() -> dict:
    """从 data/background.json 读背景；文件不存在/字段缺失 = 空串。"""
    try:
        data = json.loads(paths.BACKGROUND_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    return {k: str(data.get(k, "")) for k in BACKGROUND_KEYS}


def save_background(bg: dict) -> None:
    paths.ensure_dirs()
    current = load_background()
    for k in BACKGROUND_KEYS:
        if k in bg:
            current[k] = str(bg[k] or "").strip()
    paths.BACKGROUND_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def founder_profile(conn) -> str:
    """老板交代的创始人画像。空 = 不注入。"""
    return load_background()["founder_profile"]


def products_material(conn) -> str:
    """老板交代的产品材料。空 = 不注入。"""
    return load_background()["products_material"]


def company_goal(conn) -> str:
    """老板交代的公司目标。空 = 不注入。"""
    return load_background()["company_goal"]


# ---------------------------------------------------------------- 昨日摘要


def previous_day_summary(conn, day: int) -> str:
    """day-1 的日报摘要 + 已确认决策（跨日上下文只注入这个，不回灌对话）。"""
    if day <= 1:
        return "（第一天，无历史）"
    row = conn.execute(
        "SELECT report_md, status FROM business_days WHERE day=?", (day - 1,)
    ).fetchone()
    parts: list[str] = []
    if row and row["report_md"]:
        # 日报全文可能很长，取前 1200 字
        parts.append(f"昨日（第 {day - 1} 天）日报摘要：\n{row['report_md'][:1200]}")
    decisions = conn.execute(
        "SELECT action, params, note FROM decisions WHERE day=? AND status IN ('confirmed','executed')",
        (day - 1,),
    ).fetchall()
    if decisions:
        lines = [f"- {d['action']} {d['params']} {d['note']}".strip() for d in decisions]
        parts.append(f"昨日已确认决策：\n" + "\n".join(lines))
    return "\n\n".join(parts) if parts else f"（第 {day - 1} 天无日报，视为跳过）"


# ---------------------------------------------------------------- 背景快照


def snapshot_background(conn, day: int) -> None:
    """开日时定格当天背景；当天内改背景不影响此日，下日生效。"""
    conn.execute(
        "INSERT INTO day_background(day, company_goal, founder_profile, products_material)"
        " VALUES(?,?,?,?) ON CONFLICT(day) DO NOTHING",
        (day, company_goal(conn), founder_profile(conn), products_material(conn)),
    )
    conn.commit()


def day_background(conn, day: int) -> dict:
    """当天生效的背景：优先取快照，无快照（旧数据）回落当前值。"""
    row = conn.execute(
        "SELECT company_goal, founder_profile, products_material"
        " FROM day_background WHERE day=?",
        (day,),
    ).fetchone()
    if row:
        return dict(row)
    return {
        "company_goal": company_goal(conn),
        "founder_profile": founder_profile(conn),
        "products_material": products_material(conn),
    }


# ---------------------------------------------------------------- 每日 task


def build_day_task(conn, day: int, agenda: str, round_no: int = 1,
                   user_feedback: str = "") -> str:
    """构造 SelectorGroupChat 的 task（老板=用户不进对话，以议程注入）。

    背景取该日快照（开日时定格），三段为空则整段省略。
    """
    bg = day_background(conn, day)
    chunks = []
    if goal := bg["company_goal"]:
        chunks.append(f"【公司目标（老板交代）】{goal}\n")
    if profile := bg["founder_profile"]:
        chunks.append(f"【创始人画像（老板交代的背景）】\n{profile}\n")
    if products := bg["products_material"]:
        chunks.append(f"【产品组合现状（老板交代的材料）】\n{products}\n")
    chunks.append(f"【历史进展】\n{previous_day_summary(conn, day)}\n")
    chunks.append(
        f"【参会角色】本场只有：{'、'.join(prompts.AGENT_NAMES)}"
        f"（没有其他同事，请勿提及或 @ 不存在的角色）\n"
    )
    chunks.append(f"【今日议程（第 {day} 天，第 {round_no} 轮讨论）——来自老板】\n{agenda}")
    if user_feedback:
        chunks.append(f"\n【老板对本轮讨论的补充要求】\n{user_feedback}")
    chunks.append("\n" + prompts.CONVERGENCE_RULE)
    return "\n".join(chunks)
