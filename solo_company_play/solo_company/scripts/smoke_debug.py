"""调试脚本：真实跑一天并把 transcript 打印出来（不入库正式 DB）。"""

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db as app_db, day_cycle  # noqa: E402
from app.budget import BudgetGuard  # noqa: E402
from app.llm import get_model_client  # noqa: E402

AGENDA = (
    "今天只讨论一件事：req_agent 用什么定价能最快收到第一笔钱？"
    "请快速收敛到一个 set_price 决策。"
)


async def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    conn = app_db.connect(tmp / "debug.db")
    app_db.init_db(conn)
    day = day_cycle.create_day(conn, AGENDA)
    client = get_model_client()
    guard = BudgetGuard()
    done = await day_cycle.run_discussion(conn, day, client, guard)
    print("=== done ===", done)
    for m in day_cycle.get_messages(conn, day):
        print(f"\n--- [{m['speaker']}] (p={m['tokens_prompt']}, c={m['tokens_completion']})")
        print(m["content"])
    conn.close()


if __name__ == "__main__":
    asyncio.run(main())
