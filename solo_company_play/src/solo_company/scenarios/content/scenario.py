"""Content-creation monetization scenario (priority plugin)."""

from __future__ import annotations

import json
from typing import Any

from ...finance.ledger import Ledger
from ..base import ActionSpace, ActionSpec, Decision, MarketSnapshot, Scenario
from ..registry import register
from .market import ContentMarket

FORMATS = {"article": ("文章", 100), "video": ("视频", 500)}


@register("content")
class ContentScenario(Scenario):
    id = "content"

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = dict(cfg or {})
        self.market = ContentMarket(cfg)
        self.formats = {
            "article": ("文章", float(cfg.get("article_cost", 100))),
            "video": ("视频", float(cfg.get("video_cost", 500))),
        }
        self._article_writer = None  # optional: writer(meta) -> Path

    def set_article_writer(self, writer) -> None:
        """Inject an LLM article writer (called by the CLI runner)."""
        self._article_writer = writer

    # ----- contract -----
    def setup(self, ledger: Ledger) -> None:
        ledger.ensure_account("content_income", "income")
        ledger.ensure_account("production_expense", "expense")

    def action_space(self) -> ActionSpace:
        topics = "、".join(ContentMarket.TOPICS)
        return ActionSpace(
            description="内容创作变现：发布内容后从 D+1 起连续 7 天获得流量分成收益，命中当日热点话题曝光约 3 倍。",
            actions=[
                ActionSpec(
                    name="produce_article",
                    description=f"制作并发布一篇文章（成本 {self.formats['article'][1]:.0f}），话题命中热点时性价比最高。",
                    params='{"topic": "<话题，可选：" + topics + ">"}',
                    example='submit_decision(action="produce_article", params={"topic": "AI工具"}, rationale="...")',
                ),
                ActionSpec(
                    name="produce_video",
                    description=f"制作并发布一条视频（成本 {self.formats['video'][1]:.0f}），质量上限更高但回本依赖热点。",
                    params='{"topic": "<话题>"}',
                    example='submit_decision(action="produce_video", params={"topic": "游戏娱乐"}, rationale="...")',
                ),
                ActionSpec(
                    name="hold",
                    description="今天不发布新内容，节省现金。",
                    params="{}",
                    example='submit_decision(action="hold", params={}, rationale="...")',
                ),
            ],
        )

    def market_snapshot(self, day: int) -> MarketSnapshot:
        text, data = self.market.snapshot_text(day)
        return MarketSnapshot(day=day, text=text, data=data)

    def validate(self, decision: Decision, ledger: Ledger) -> tuple[bool, str]:
        if decision.action == "hold":
            return True, ""
        if decision.action not in ("produce_article", "produce_video"):
            return False, f"未知动作 {decision.action}"
        topic = decision.params.get("topic")
        if topic not in ContentMarket.TOPICS:
            return False, f"话题 '{topic}' 不在可选列表"
        fmt = decision.action.replace("produce_", "")
        cost = self.formats[fmt][1]
        if ledger.balance("cash") < cost:
            return False, f"现金不足：需要 {cost:.0f}，余额 {ledger.balance('cash'):.0f}"
        return True, ""

    def execute(self, decision: Decision, ledger: Ledger, day: int) -> dict[str, Any]:
        if decision.action == "hold":
            return {"summary": "今日未发布内容（hold）。", "postings": []}
        fmt = decision.action.replace("produce_", "")
        label, cost = self.formats[fmt]
        topic = decision.params["topic"]
        quality = self.market.draw_quality()
        seq = len(ledger.open_positions("content")) + 1
        ref = f"c{day}-{seq:02d}"
        ledger.open_position(
            "content", ref, qty=1, unit_cost=cost, day=day, meta={"topic": topic, "format": fmt, "quality": round(quality, 1)}
        )
        cost = round(cost, 2)
        article_path = None
        if fmt == "article" and self._article_writer is not None:
            try:
                article_path = self._article_writer(
                    {"ref": ref, "topic": topic, "day": day, "quality": round(quality, 1), "cost": cost}
                )
            except Exception as exc:  # writing must never break the ledger flow
                article_path = None
                detail_note = f"（正文生成失败：{exc}）"
            else:
                detail_note = ""
        else:
            detail_note = ""
        result = {
            "summary": f"发布{label}《{topic}》({ref})，制作成本 {cost:.0f}，基础质量指数 {quality:.0f}。",
            "postings": [
                {
                    "ref_id": f"content:d{day}:produce:{ref}",
                    "day": day,
                    "memo": f"{label}制作成本 {ref} ({topic})",
                    "lines": [["production_expense", cost, 0], ["cash", 0, cost]],
                }
            ],
            "position": {"ref": ref, "topic": topic, "format": fmt, "quality": round(quality, 1)},
        }
        if article_path is not None:
            result["summary"] += f" 正文已生成：{article_path}"
        result["summary"] += detail_note
        return result

    def settle(self, day: int, ledger: Ledger) -> dict[str, Any]:
        details: list[str] = []
        total = 0.0
        for row in ledger.open_positions("content"):
            meta = json.loads(row["meta"])
            rev = self.market.revenue(meta["quality"], meta["topic"], day, row["opened_day"])
            if rev > 0:
                total += rev
                trending = "🔥" if meta["topic"] in self.market.trending(day) else "  "
                details.append(f"{trending} {row['ref']} 《{meta['topic']}》{meta['format']}: 曝光分成 {rev:.2f}")
        total = round(total, 2)
        # retire expired content
        ledger.close_expired("content", day, lambda meta, opened, d: d - opened > self.market.lifetime)
        postings = []
        if total > 0:
            postings.append(
                {
                    "ref_id": f"content:d{day}:settle",
                    "day": day,
                    "memo": f"D{day} 内容流量分成收入",
                    "lines": [["cash", total, 0], ["content_income", 0, total]],
                }
            )
        summary = f"D{day} 内容收益结算：{total:.2f} 虚拟币。" + ("；".join(details) if details else "（今日无存续内容产生收益）")
        return {"summary": summary, "postings": postings, "total": total, "details": details}

    def position_summary(self, ledger: Ledger) -> str:
        rows = ledger.open_positions("content")
        alive = [r for r in rows if r["opened_day"] is not None]
        if not alive:
            return "- 内容资产：无存续内容"
        lines = ["- 内容资产（仍在收益期内）："]
        for row in alive:
            meta = json.loads(row["meta"])
            lines.append(
                f"  - {row['ref']} 《{meta['topic']}》{meta['format']} | 质量指数 {meta['quality']:.0f} | 成本 {row['unit_cost']:.0f}"
            )
        return "\n".join(lines)
