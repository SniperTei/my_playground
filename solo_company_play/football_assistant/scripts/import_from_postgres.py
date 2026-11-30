"""一次性迁移：本机 PostgreSQL（football_platform_dev）→ football_assistant SQLite。

用法（项目根目录）：
    uv run python scripts/import_from_postgres.py

前提：psql 可用且本机 postgres 里已有 football_platform_dev 库（旧系统）。
映射：home_team_id=1（梅州客家队）恒为我方；对手=away 队名；
      match_players 只导 played=true 的出场（61 条名单项但未上场的不导）。
写入走 app.db.record_match（与线上同一条路径）；执行前清空现有 SQLite 数据。
"""

from __future__ import annotations

import csv
import io
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, paths  # noqa: E402

PG_DB = "football_platform_dev"
OUR_TEAM_ID = 1  # 梅州客家队


def pg_csv(sql: str) -> list[dict]:
    out = subprocess.run(
        ["psql", "-d", PG_DB, "--csv", "-c", sql],
        capture_output=True, text=True, check=True).stdout
    return list(csv.DictReader(io.StringIO(out)))


def main() -> None:
    matches = pg_csv(
        "SELECT m.id, m.match_date::date AS d, t.name AS opponent, "
        "       m.home_score, m.away_score "
        "FROM matches m JOIN teams t ON t.id = m.away_team_id "
        "WHERE m.home_team_id = 1 AND m.status = 'completed' "
        "  AND m.home_score IS NOT NULL ORDER BY m.id")
    apps = pg_csv(
        "SELECT mp.match_id, p.name, mp.goals, mp.assists "
        "FROM match_players mp JOIN players p ON p.id = mp.player_id "
        "WHERE mp.played ORDER BY mp.match_id, mp.id")
    by_match: dict[str, list[db.AppearanceIn]] = defaultdict(list)
    for r in apps:
        by_match[r["match_id"]].append(
            db.AppearanceIn(r["name"], int(r["goals"]), int(r["assists"])))

    target = paths.db_path()
    assert "football.db" in target.name, f"目标库异常: {target}"
    conn = db.connect(target)
    with conn:
        conn.execute("DELETE FROM appearances")
        conn.execute("DELETE FROM players")
        conn.execute("DELETE FROM matches")
    print(f"已清空旧数据: {target}")

    n_goal = 0
    for m in matches:
        mid = db.record_match(conn, db.MatchIn(
            m["d"], m["opponent"].strip(), int(m["home_score"]), int(m["away_score"]),
            by_match.get(m["id"], [])))
        assert mid
        n_goal += int(m["home_score"])
    total_apps = sum(len(v) for v in by_match.values())
    print(f"导入完成: {len(matches)} 场比赛, {conn.execute('SELECT COUNT(*) FROM players').fetchone()[0]} 名球员, "
          f"{total_apps} 条出场记录, 我方总进球 {n_goal}")
    conn.close()


if __name__ == "__main__":
    main()
