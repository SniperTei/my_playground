"""Direction-finding scenario: the multi-day strategic retreat.

Day 1 diverges (shortlist candidate directions), middle days converge
(eliminate weak candidates), the last day commits (choose + first steps).
Grounded in the founder's context.md. The candidate board lives in the
ledger positions table (resume-safe); board.md / decision.md are projections.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...finance.ledger import Ledger
from ..base import ActionSpace, ActionSpec, Decision, MarketSnapshot, Scenario
from ..registry import register


@register("direction")
class DirectionScenario(Scenario):
    id = "direction"

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = dict(cfg or {})
        self.context_file = Path(cfg.get("context_file", "context.md"))
        self.workdir = Path(cfg.get("workdir", "data/direction"))
        self.horizon: int | None = None  # injected by CLI via set_horizon()
        self._chosen: dict[str, Any] | None = None

    def set_horizon(self, days: int) -> None:
        self.horizon = days

    # ----- board state (single source of truth: ledger positions) -----
    def _board(self, ledger: Ledger) -> dict[str, list[dict]]:
        alive, cut = [], []
        for row in ledger.all_positions("direction"):
            meta = json.loads(row["meta"])
            item = {"id": row["id"], "ref": row["ref"], "day": row["opened_day"], "closed_day": row["closed_day"], **meta}
            (cut if row["closed_day"] is not None else alive).append(item)
        return {"alive": alive, "cut": cut}

    def _chosen_from_board(self, ledger: Ledger) -> dict | None:
        if self._chosen is not None:
            return self._chosen
        for item in self._board(ledger)["alive"]:
            if item.get("chosen"):
                self._chosen = item
                return item
        return None

    def _context_text(self) -> str:
        if self.context_file.is_file():
            return self.context_file.read_text(encoding="utf-8").strip()
        return "（未提供 context.md — 请基于一人公司通用成功要素讨论，并提示用户补充背景可让建议更落地。）"

    def _phase(self, day: int, ledger: Ledger) -> str:
        board = self._board(ledger)
        if not board["alive"] and not board["cut"]:
            return "diverge"  # day 1 style: nothing on the table yet
        if self._chosen_from_board(ledger) or board["alive"] == [] :
            return "commit"
        if self.horizon and day >= self.horizon:
            return "commit"
        return "converge"

    # ----- contract -----
    def setup(self, ledger: Ledger) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)

    def action_space(self) -> ActionSpace:
        return ActionSpace(
            description="方向探索：先发散候选，再批判淘汰，最后锁定一个方向并给出前三步。",
            actions=[
                ActionSpec(
                    name="shortlist",
                    description="发散日：提出 3~5 个候选方向（结合创始人背景，宽窄搭配）。",
                    params='{"candidates": [{"name": "<方向名>", "pitch": "<一句话：做什么+为什么可能成"}}, ...]}',
                    example='submit_decision(action="shortlist", params={"candidates": [{"name": "AI效率工具", "pitch": "给中小团队做AI工作流模板"}]}, rationale="...")',
                ),
                ActionSpec(
                    name="eliminate",
                    description="收敛日：淘汰 1~N 个最弱候选，理由要具体（变现/竞争/匹配度）。",
                    params='{"cut": ["<方向名>", ...], "reason": "<淘汰理由>"}',
                    example='submit_decision(action="eliminate", params={"cut": ["出海电商"], "reason": "供应链重、试错成本高"}, rationale="...")',
                ),
                ActionSpec(
                    name="choose",
                    description="定方向日：锁定唯一方向，给出理由和可立即执行的前三步。",
                    params='{"direction": "<方向名>", "rationale_detail": "<为什么是它>", "first_steps": ["<步骤1>", "<步骤2>", "<步骤3>"]}',
                    example='submit_decision(action="choose", params={"direction": "AI效率工具", "rationale_detail": "...", "first_steps": ["...", "..."]}, rationale="...")',
                ),
                ActionSpec(
                    name="hold",
                    description="今天无法推进（如信息不足），保留候选池不动。",
                    params="{}",
                    example='submit_decision(action="hold", params={}, rationale="...")',
                ),
            ],
        )

    def market_snapshot(self, day: int) -> MarketSnapshot:
        if day <= 1:
            phase = "diverge"
        elif self.horizon and day >= self.horizon:
            phase = "commit"
        else:
            phase = "converge"
        agenda = {
            "diverge": "发散日：提出 3~5 个候选方向，宽窄搭配，先不批判。",
            "converge": "收敛日：批判候选（可行性/变现/竞争/背景匹配度），淘汰最弱的。",
            "commit": "定方向日：锁定唯一方向并给出前三步。",
        }[phase]
        return MarketSnapshot(day=day, text=f"战略推演 第 {day} 天｜{agenda}", data={"phase": phase})

    # phase agenda is injected via position_summary so employees always see it
    def _agenda(self, day: int, ledger: Ledger) -> str:
        phase = self._phase(day, ledger)
        if phase == "diverge":
            return "今天是发散日：请提出 3~5 个候选方向（shortlist），宽窄搭配，先不批判。"
        if phase == "converge":
            return "今天是收敛日：请批判现有候选（可行性/变现/竞争/与创始人背景匹配度），淘汰最弱的（eliminate）；若候选已缩到 2 个以内且分歧不大，也可直接 choose。"
        return "今天必须定方向（choose）：锁定唯一方向并给出可立即执行的前三步。"

    def validate(self, decision: Decision, ledger: Ledger) -> tuple[bool, str]:
        board = self._board(ledger)
        action = decision.action
        if action == "hold":
            return True, ""
        if action == "shortlist":
            if board["alive"]:
                return False, "候选池已有内容，不能再 shortlist；请用 eliminate/choose 推进"
            cands = decision.params.get("candidates")
            if not isinstance(cands, list) or not (3 <= len(cands) <= 5):
                return False, "candidates 需为 3~5 个元素的数组"
            for c in cands:
                if not isinstance(c, dict) or not c.get("name") or not c.get("pitch"):
                    return False, "每个候选需含 name 和 pitch"
            return True, ""
        if action == "eliminate":
            if not board["alive"]:
                return False, "候选池为空，无可淘汰"
            names = {i["name"] for i in board["alive"]}
            cut = decision.params.get("cut")
            if not isinstance(cut, list) or not cut:
                return False, "cut 需为非空数组"
            unknown = [n for n in cut if n not in names]
            if unknown:
                return False, f"候选不存在：{unknown}；现有候选：{sorted(names)}"
            if len(cut) >= len(board["alive"]):
                return False, "不能一次淘汰全部候选；要定方向请用 choose"
            if not decision.params.get("reason"):
                return False, "eliminate 必须给出 reason"
            return True, ""
        if action == "choose":
            if not board["alive"] and not board["cut"]:
                return False, "候选池为空，请先 shortlist"
            if not decision.params.get("direction"):
                return False, "choose 必须给出 direction"
            steps = decision.params.get("first_steps")
            if not isinstance(steps, list) or len(steps) < 3:
                return False, "first_steps 需为至少 3 步的数组"
            return True, ""
        return False, f"未知动作 {action}"

    def execute(self, decision: Decision, ledger: Ledger, day: int) -> dict[str, Any]:
        board = self._board(ledger)
        if decision.action == "hold":
            return {"summary": "今日未推进（hold），候选池保持不变。", "postings": []}

        if decision.action == "shortlist":
            seq = 0
            for c in decision.params["candidates"]:
                seq += 1
                ledger.open_position(
                    "direction", f"d{day}-{seq:02d}", qty=1, unit_cost=0, day=day,
                    meta={"name": c["name"], "pitch": c["pitch"]},
                )
            names = [c["name"] for c in decision.params["candidates"]]
            self._write_board(ledger)
            return {"summary": f"发散日：新增候选 {names}（共 {len(names)} 个）。", "postings": []}

        if decision.action == "eliminate":
            cut_names = set(decision.params["cut"])
            for item in board["alive"]:
                if item["name"] in cut_names:
                    meta = {k: v for k, v in item.items() if k not in ("id", "ref", "day", "closed_day")}
                    meta["cut_reason"] = decision.params["reason"]
                    ledger.conn.execute("UPDATE positions SET closed_day=? WHERE id=?", (day, item["id"]))
                    ledger.set_position_meta(item["id"], meta)
            self._write_board(ledger)
            return {
                "summary": f"收敛日：淘汰 {sorted(cut_names)}。理由：{decision.params['reason']}",
                "postings": [],
            }

        if decision.action == "choose":
            direction = decision.params["direction"]
            # match a board candidate if one exists; otherwise create it
            target = next((i for i in board["alive"] if i["name"] == direction), None)
            if target is not None:
                meta = {k: v for k, v in target.items() if k not in ("id", "ref", "day", "closed_day")}
            else:
                ledger.open_position("direction", f"d{day}-pick", 1, 0, day,
                                     meta={"name": direction, "pitch": decision.params.get("rationale_detail", "")})
                target = self._board(ledger)["alive"][-1]
                meta = {"name": direction, "pitch": decision.params.get("rationale_detail", "")}
            meta["chosen"] = True
            meta["first_steps"] = decision.params.get("first_steps", [])
            ledger.set_position_meta(target["id"], meta)
            # close everyone else
            for item in self._board(ledger)["alive"]:
                if item["id"] != target["id"]:
                    ledger.conn.execute("UPDATE positions SET closed_day=? WHERE id=?", (day, item["id"]))
            ledger.conn.commit()
            self._chosen = {"name": direction, **decision.params}
            self._write_board(ledger)
            self._write_decision(ledger, decision, day)
            return {
                "summary": f"定方向：**{direction}**。理由：{decision.params.get('rationale_detail', '')} 前三步：{decision.params.get('first_steps')}",
                "postings": [],
                "direction": direction,
            }

        return {"summary": f"未知动作 {decision.action}", "postings": []}

    def settle(self, day: int, ledger: Ledger) -> dict[str, Any]:
        return {"summary": "方向探索日：无业务结算。", "postings": []}

    def position_summary(self, ledger: Ledger) -> str:
        board = self._board(ledger)
        day_guess = max([i["day"] for i in board["alive"] + board["cut"]], default=0) + 1
        lines = [f"- 今日议程：{self._agenda(day_guess, ledger)}"]
        chosen = self._chosen_from_board(ledger)
        if chosen:
            lines.append(f"- 已定方向：**{chosen['name']}**（后续日程用于细化执行计划）")
        if board["alive"]:
            lines.append("- 候选池：")
            lines.extend(f"  - {i['name']}：{i.get('pitch', '')}" for i in board["alive"])
        if board["cut"]:
            lines.append("- 已淘汰：" + "、".join(f"{i['name']}（D{i.get('closed_day', '?')}：{i.get('cut_reason', '')}）" for i in board["cut"]))
        lines.append(f"- 创始人背景（context.md）：\n\n```\n{self._context_text()}\n```")
        return "\n".join(lines)

    # ----- projections -----
    def _write_board(self, ledger: Ledger) -> None:
        board = self._board(ledger)
        chosen = self._chosen_from_board(ledger)
        parts = ["# 一人公司方向决策板", ""]
        if chosen:
            parts += [f"## 已定方向：**{chosen['name']}**", "", f"{chosen.get('pitch', '')}", ""]
            steps = chosen.get("first_steps") or []
            if steps:
                parts += ["前三步："] + [f"{i}. {s}" for i, s in enumerate(steps, 1)] + [""]
        if board["alive"]:
            parts.append("## 候选池")
            parts += [f"- **{i['name']}**：{i.get('pitch', '')}（D{i['day']} 提出）" for i in board["alive"]]
            parts.append("")
        if board["cut"]:
            parts.append("## 已淘汰")
            parts += [f"- ~~{i['name']}~~：{i.get('cut_reason', '(无理由)')}" for i in board["cut"]]
            parts.append("")
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "board.md").write_text("\n".join(parts), encoding="utf-8")

    def _write_decision(self, ledger: Ledger, decision: Decision, day: int) -> None:
        board = self._board(ledger)
        text = f"""# 方向建议书（D{day} 定稿）

## 方向：{decision.params.get('direction', '')}

## 为什么是它
{decision.params.get('rationale_detail', '')}

共识理由（提交人 {decision.submitted_by}）：{decision.rationale}

## 前三步
""" + "\n".join(f"{i}. {s}" for i, s in enumerate(decision.params.get("first_steps", []), 1)) + """

## 候选评估轨迹
""" + "\n".join(
            f"- ~~{i['name']}~~ 淘汰于 D{i.get('closed_day', '?')}：{i.get('cut_reason', '')}"
            if i.get("closed_day") is not None and not i.get("chosen")
            else f"- **{i['name']}** ✅ 最终入选"
            for i in sorted(board["alive"] + board["cut"], key=lambda x: x["day"])
        ) + f"""

## 创始人背景（决策依据）
```
{self._context_text()}
```
"""
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "decision.md").write_text(text, encoding="utf-8")
