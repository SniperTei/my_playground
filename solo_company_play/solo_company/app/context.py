"""每日 task 构建：创始人画像 + 产品材料 + 昨日摘要。"""

from __future__ import annotations

from functools import lru_cache

from . import prompts
from .paths import CONTEXT_MD, PRODUCTS_MD, load_env

# ---------------------------------------------------------------- 画像/产品


@lru_cache(maxsize=1)
def founder_profile() -> str:
    """读容器根 context.md 创始人画像（不入库，缓存）。"""
    load_env()
    if CONTEXT_MD.exists():
        return CONTEXT_MD.read_text(encoding="utf-8")
    return "（创始人画像缺失：context.md 不存在）"


@lru_cache(maxsize=1)
def products_material() -> str:
    if PRODUCTS_MD.exists():
        return PRODUCTS_MD.read_text(encoding="utf-8")
    return "（产品材料缺失：products.md 不存在）"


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


# ---------------------------------------------------------------- 每日 task


def build_day_task(conn, day: int, agenda: str, round_no: int = 1,
                   user_feedback: str = "") -> str:
    """构造 SelectorGroupChat 的 task（老板=用户不进对话，以议程注入）。"""
    chunks = [
        f"【公司第一阶段目标】月入 100 元，验证商业模式。\n",
        f"【创始人画像】\n{founder_profile()}\n",
        f"【产品组合现状】\n{products_material()}\n",
        f"【历史进展】\n{previous_day_summary(conn, day)}\n",
        f"【参会角色】本场只有：{'、'.join(prompts.AGENT_NAMES)}"
        f"（没有其他同事，请勿提及或 @ 不存在的角色）\n",
        f"【今日议程（第 {day} 天，第 {round_no} 轮讨论）——来自老板】\n{agenda}",
    ]
    if user_feedback:
        chunks.append(f"\n【老板对本轮讨论的补充要求】\n{user_feedback}")
    chunks.append("\n" + prompts.CONVERGENCE_RULE)
    return "\n".join(chunks)
