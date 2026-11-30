"""CLI: `solo run` (live simulation) / `solo report` / `solo scenarios`."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from ..config import load_settings, make_llms
from ..finance.ledger import Ledger
from ..finance.reports import cumulative_pnl_text
from ..graph import build_company_graph
from ..scenarios.registry import available_scenarios, get_scenario

console = Console()


def _shorten(text: str, limit: int = 600) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " …"


def _print_update(node: str, payload: dict) -> None:
    if node == "market_open":
        console.print(Panel(payload.get("market_snapshot_text", ""), title=f"📅 D{payload.get('day')} 开盘", border_style="cyan"))
    elif node in ("employee0", "employee1"):
        for m in payload.get("discussion", []):
            if m.type == "ai":
                calls = ""
                if getattr(m, "tool_calls", None):
                    calls = "  🔧" + ", ".join(f"{t['name']}({t['args']})" for t in m.tool_calls)
                console.print(f"[bold green]{node}[/]: {_shorten(m.content, 400)}{calls}")
            elif m.type == "tool":
                console.print(f"  [dim]↳ {_shorten(m.content, 200)}[/dim]")
    elif node == "force_decision":
        console.print("[yellow]⏰ 讨论轮次耗尽，进入强制决策模式[/yellow]")
    elif node == "execute":
        r = payload.get("execution_result", {})
        style = "red" if r.get("rejected") else "magenta"
        console.print(Panel(_shorten(r.get("summary", "")), title="⚙️ 执行", border_style=style))
    elif node == "market_settle":
        console.print(Panel(_shorten(payload.get("settlement_result", {}).get("summary", "")), title="🌇 结算", border_style="blue"))
    elif node == "finance":
        report = payload.get("finance_report", "")
        console.print(Panel(_shorten(report, 800), title="💰 finance_agent", border_style="yellow"))


def _open_checkpointer(db_path: Path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    return SqliteSaver(conn)


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(args.config)
    if args.model:
        settings.models["default"] = args.model
    company = settings.company

    scenario_id = args.scenario or "content"
    scenario_cls = get_scenario(scenario_id)
    scenario = scenario_cls(settings.scenarios.get(scenario_id, {}))
    if hasattr(scenario, "set_horizon"):
        scenario.set_horizon(args.days)  # direction scenario: phase agenda needs the horizon

    data_dir = Path(args.data_dir)
    if hasattr(scenario, "workdir"):  # direction scenario artifacts follow --data-dir
        scenario.workdir = data_dir / "direction"
    ledger = Ledger(data_dir / "ledger.db", initial_capital=company.initial_capital)
    scenario.setup(ledger)

    llms = make_llms(settings)
    # content scenario: employee0's model actually writes the articles
    if hasattr(scenario, "set_article_writer"):
        from ..scenarios.content.writer import make_llm_writer

        scenario.set_article_writer(make_llm_writer(llms["employee0"], data_dir / "contents"))
    graph = build_company_graph(
        scenario, llms, company, ledger, reports_dir=data_dir / "reports", checkpointer=_open_checkpointer(data_dir / "checkpoints.db")
    )

    thread = args.thread or f"{scenario_id}-{datetime.now():%Y%m%d-%H%M%S}"
    config = {"configurable": {"thread_id": thread}, "recursion_limit": max(120, 40 * args.days + 80)}

    if args.resume:
        state = graph.get_state(config)
        if not state.next:
            console.print(f"[yellow]thread '{thread}' 已运行至 END，无需恢复。[/yellow]")
            return 0
        console.print(f"[bold]▶ 恢复 thread '{thread}'（当前: {state.next}）[/bold]")
        input_state = None
    else:
        input_state = {
            "scenario_id": scenario_id,
            "total_days": args.days,
            "day": 0,
            "round_count": 0,
            "tokens_used": 0,
            "day_tokens": 0,
            "budget_exceeded": False,
            "pending_decision": None,
            "discussion": [],
            "finance_messages": [],
        }
        console.print(f"[bold]▶ 新模拟：scenario={scenario_id} days={args.days} thread={thread}[/bold]")
        for slot in ("employee0", "employee1", "finance"):
            console.print(f"  模型 {slot}: {settings.model_spec(slot)}")

    try:
        for update in graph.stream(input_state, config, stream_mode="updates"):
            for node, payload in update.items():
                if payload:
                    _print_update(node, payload)
    except KeyboardInterrupt:
        console.print("\n[yellow]⏸ 已中断。用 --resume --thread {thread} 可续跑，账本写入幂等不会重复记账。[/yellow]")
        return 130

    final = graph.get_state(config)
    day = final.values.get("day", 0)
    console.rule(f"模拟结束：D{day} / {args.days} 天")
    console.print(cumulative_pnl_text(ledger))
    console.print(f"现金余额 {ledger.balance('cash'):.2f}｜累计 tokens {final.values.get('tokens_used', 0)}")
    console.print(f"报告目录：{data_dir / 'reports'}")
    ledger.close()
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    reports_dir = data_dir / "reports"
    files = sorted(reports_dir.glob("day_*.md")) if reports_dir.is_dir() else []
    if not files:
        console.print("[yellow]暂无报告，先运行 solo run。[/yellow]")
        return 1
    if args.list:
        for f in files:
            console.print(f.name)
        return 0
    target = reports_dir / f"day_{args.day:03d}.md" if args.day else files[-1]
    if not target.is_file():
        console.print(f"[red]报告不存在：{target}[/red]")
        return 1
    console.print(Markdown(target.read_text(encoding="utf-8")))
    ledger = Ledger(data_dir / "ledger.db")
    console.print(Panel(cumulative_pnl_text(ledger), title="累计损益"))
    ledger.close()
    return 0


def cmd_scenarios(_args: argparse.Namespace) -> int:
    table = Table("scenario")
    for sid in available_scenarios():
        table.add_row(sid)
    console.print(table)
    return 0


def cmd_positions(args: argparse.Namespace) -> int:
    import json

    led = Ledger(Path(args.data_dir) / "ledger.db")
    rows = led.all_positions()
    if not rows:
        console.print("[yellow]暂无仓位/内容，先运行 solo run。[/yellow]")
        return 1
    table = Table(title=f"仓位/内容（{args.data_dir}/ledger.db）")
    for col in ("ref", "类型", "详情", "数量", "成本", "建仓日", "状态"):
        table.add_column(col)
    for r in rows:
        meta = json.loads(r["meta"])
        if r["kind"] == "content":
            detail = f"《{meta.get('topic', '?')}》{meta.get('format', '?')}｜质量 {meta.get('quality', 0):.0f}"
        else:
            detail = " ".join(f"{k}={v}" for k, v in meta.items()) or "-"
        status = "持有中" if r["closed_day"] is None else f"D{r['closed_day']} 关闭"
        table.add_row(
            r["ref"],
            r["kind"],
            detail,
            f"{r['qty']:g}",
            f"{r['unit_cost']:.0f}",
            f"D{r['opened_day']}",
            status,
        )
    console.print(table)
    led.close()
    return 0


def cmd_contents(args: argparse.Namespace) -> int:
    contents_dir = Path(args.data_dir) / "contents"
    files = sorted(contents_dir.glob("*.md")) if contents_dir.is_dir() else []
    if not files:
        console.print("[yellow]暂无生成内容，先运行 solo run --scenario content。[/yellow]")
        return 1
    if args.ref:
        target = contents_dir / f"{args.ref}.md"
        if not target.is_file():
            console.print(f"[red]不存在：{target}[/red]")
            return 1
        console.print(Markdown(target.read_text(encoding="utf-8")))
        return 0
    table = Table(title=f"生成内容（{contents_dir}）")
    for col in ("ref", "话题", "标题", "字数"):
        table.add_column(col)
    import re

    for f in files:
        text = f.read_text(encoding="utf-8")
        topic = re.search(r"^topic: (.+)$", text, re.M)
        title = re.search(r"^# (.+)$", text, re.M)
        body = text.split("---", 2)[-1]
        table.add_row(f.stem, topic.group(1) if topic else "?", title.group(1) if title else "（无标题）", str(len(body)))
    console.print(table)
    console.print("查看正文：solo contents --ref <ref> --data-dir ...")
    return 0


def main(argv: list[str] | None = None) -> int:
    # project-level .env (keys/model overrides); never fails if missing
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    parser = argparse.ArgumentParser(prog="solo", description="一人公司多 Agent 模拟")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="运行模拟")
    p_run.add_argument("--scenario", "-s", default="content", help="场景 id（默认 content）")
    p_run.add_argument("--days", "-d", type=int, default=3, help="模拟营业日数")
    p_run.add_argument("--thread", "-t", help="checkpoint thread id（续跑时必填）")
    p_run.add_argument("--resume", action="store_true", help="从上次中断处续跑")
    p_run.add_argument("--config", "-c", help="settings.yaml 路径")
    p_run.add_argument("--data-dir", default="data")
    p_run.add_argument("--model", "-m", help="覆盖模型（如 anthropic:claude-sonnet-4-5）")
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser("report", help="查看报告")
    p_rep.add_argument("--day", type=int, help="指定营业日（默认最新）")
    p_rep.add_argument("--list", action="store_true")
    p_rep.add_argument("--data-dir", default="data")
    p_rep.set_defaults(func=cmd_report)

    p_sc = sub.add_parser("scenarios", help="列出可用场景")
    p_sc.set_defaults(func=cmd_scenarios)

    p_pos = sub.add_parser("positions", help="查看仓位/内容资产")
    p_pos.add_argument("--data-dir", default="data")
    p_pos.set_defaults(func=cmd_positions)

    p_ct = sub.add_parser("contents", help="查看生成的内容（文章正文）")
    p_ct.add_argument("--ref", help="指定内容 ref（如 c1-01）查看正文")
    p_ct.add_argument("--data-dir", default="data")
    p_ct.set_defaults(func=cmd_contents)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
