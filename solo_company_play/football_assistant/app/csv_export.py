"""CSV 导出（F5/T11）：比赛+出场明细 → CSV，保存到指定目录并返回路径。

一行 = 一场比赛的一次出场；无出场明细的比赛也保留一行（球员列留空）。
UTF-8 BOM 头，Excel 双击直接打开不乱码（PRD 验收：常见表格软件可打开）。
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime
from pathlib import Path


def export_csv(conn: sqlite3.Connection, out_dir: Path) -> dict:
    """导出全部比赛与出场明细。返回 {path, rows}；无数据时 rows=0 仍生成表头文件。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"football-export-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"

    matches = conn.execute(
        "SELECT id, match_date, opponent, score_for, score_against "
        "FROM matches ORDER BY match_date, id").fetchall()

    rows = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["比赛日期", "对手", "我方比分", "对方比分", "球员", "进球", "助攻"])
        for m in matches:
            aps = conn.execute(
                "SELECT p.name, a.goals, a.assists FROM appearances a "
                "JOIN players p ON p.id = a.player_id WHERE a.match_id = ? "
                "ORDER BY a.goals DESC, a.assists DESC, p.name", (m["id"],)).fetchall()
            if not aps:
                w.writerow([m["match_date"], m["opponent"], m["score_for"],
                            m["score_against"], "", "", ""])
                rows += 1
            for a in aps:
                w.writerow([m["match_date"], m["opponent"], m["score_for"],
                            m["score_against"], a["name"], a["goals"], a["assists"]])
                rows += 1

    return {"path": str(path), "rows": rows}
