"""统计查询服务（F2/T3）：确定性 SQL 聚合，不经过 LLM——保证「与数据库聚合一致」。

四类查询：
1. player_totals(player, start, end)      → 进球/助攻总数
2. top_scorers / top_assisters(start, end) → 最佳球员（并列全部返回）
3. win_rate(start, end)                    → 球队胜率
4. win_rate_vs(opponent, start, end)       → 对特定对手胜率

胜率口径：score_for > score_against 记胜；平局不计胜；总场次含胜平负。
所有结果同时给出 rows（表格数据）与 sentence（自然语言一句话）。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class StatResult:
    title: str
    sentence: str
    columns: list[str]
    rows: list[list]

    def to_table_md(self) -> str:
        head = "| " + " | ".join(self.columns) + " |"
        sep = "|" + "---|" * len(self.columns)
        body = "\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in self.rows)
        return f"{head}\n{sep}\n{body}" if self.rows else f"{head}\n{sep}\n"


def _range_sql(start: str | None, end: str | None) -> tuple[str, list]:
    """日期过滤条件片段（不带 WHERE 关键字）；日期 TEXT(YYYY-MM-DD) 字符串比较即正确。"""
    conds, params = [], []
    if start:
        conds.append("match_date >= ?")
        params.append(start)
    if end:
        conds.append("match_date <= ?")
        params.append(end)
    return " AND ".join(conds), params


def _where(conds: str) -> str:
    return f"WHERE {conds}" if conds else ""


# ---------- 1. 球员时间段进球/助攻总数 ----------

def player_totals(conn: sqlite3.Connection, player: str,
                  start: str | None = None, end: str | None = None) -> StatResult:
    conds, params = _range_sql(start, end)
    extra = f" AND {conds}" if conds else ""
    row = conn.execute(
        "SELECT p.name, "
        "  COALESCE((SELECT SUM(a.goals) FROM appearances a JOIN matches m ON m.id = a.match_id "
        f"   WHERE a.player_id = p.id{extra}), 0) g, "
        "  COALESCE((SELECT SUM(a.assists) FROM appearances a JOIN matches m ON m.id = a.match_id "
        f"   WHERE a.player_id = p.id{extra}), 0) s, "
        "  (SELECT COUNT(*) FROM appearances a JOIN matches m ON m.id = a.match_id "
        f"   WHERE a.player_id = p.id{extra}) played "
        "FROM players p WHERE p.name = ?", [*params, *params, *params, player]).fetchone()

    if row is None:
        return StatResult("球员统计", f"没有找到球员「{player}」的记录。",
                          ["球员", "进球", "助攻", "出场"], [])
    if row["played"] == 0:
        return StatResult("球员统计", f"{player} 在该时间段内没有出场记录。",
                          ["球员", "进球", "助攻", "出场"], [])
    period = _period_label(start, end)
    sentence = (f"{player}{period}共出场 {row['played']} 场，"
                f"进球 {row['g']} 个、助攻 {row['s']} 次。")
    return StatResult("球员统计", sentence, ["球员", "进球", "助攻", "出场"],
                      [[row["name"], row["g"], row["s"], row["played"]]])


# ---------- 2. 最佳射手 / 最佳助攻（并列全列） ----------

def _top_by(conn: sqlite3.Connection, col: str, label: str,
            start: str | None, end: str | None) -> StatResult:
    conds, params = _range_sql(start, end)
    base = ("FROM appearances a JOIN matches m ON m.id = a.match_id "
            "JOIN players p ON p.id = a.player_id " + _where(conds))
    top = conn.execute(
        f"SELECT MAX(v) mv FROM (SELECT SUM(a.{col}) v {base} GROUP BY a.player_id)",
        params).fetchone()
    if top is None or top["mv"] is None:
        return StatResult(f"最佳{label}", "该时间段内没有比赛记录。", ["球员", label], [])
    rows = conn.execute(
        f"SELECT p.name, SUM(a.{col}) v {base} "
        "GROUP BY a.player_id HAVING v = ? ORDER BY p.name",
        [*params, top["mv"]]).fetchall()
    title = "最佳射手" if col == "goals" else "最佳助攻"
    vals = "、".join(f"{r['name']}（{r['v']}）" for r in rows)
    sentence = f"{_period_label(start, end)}的{title}：{vals}。"
    return StatResult(title, sentence, ["球员", label],
                      [[r["name"], r["v"]] for r in rows])


def top_scorers(conn: sqlite3.Connection, start: str | None = None,
                end: str | None = None) -> StatResult:
    return _top_by(conn, "goals", "射手", start, end)


def top_assisters(conn: sqlite3.Connection, start: str | None = None,
                  end: str | None = None) -> StatResult:
    return _top_by(conn, "assists", "助攻手", start, end)


# ---------- 3/4. 胜率 ----------

def _win_rate_row(conn: sqlite3.Connection, where: str, params: list) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) total, "
        "  SUM(CASE WHEN score_for > score_against THEN 1 ELSE 0 END) wins, "
        "  SUM(CASE WHEN score_for = score_against THEN 1 ELSE 0 END) draws "
        f"FROM matches {where}", params).fetchone()
    return dict(row)


def _rate_result(title: str, d: dict, opponent: str | None) -> StatResult:
    total = d["total"] or 0
    if total == 0:
        target = f"对「{opponent}」" if opponent else ""
        return StatResult(title, f"{target}该时间段内没有比赛记录。", ["对手", "胜", "平", "负", "胜率"], [])
    wins, draws = d["wins"] or 0, d["draws"] or 0
    losses = total - wins - draws
    pct = f"{wins / total * 100:.0f}%"
    sentence = f"共 {total} 场，{wins} 胜 {draws} 平 {losses} 负，胜率 {wins}/{total}（{pct}）。"
    return StatResult(title, sentence, ["对手", "胜", "平", "负", "胜率"],
                      [[opponent or "全部", wins, draws, losses, f"{wins}/{total}（{pct}）"]])


def win_rate(conn: sqlite3.Connection, start: str | None = None,
             end: str | None = None) -> StatResult:
    conds, params = _range_sql(start, end)
    return _rate_result("球队胜率", _win_rate_row(conn, _where(conds), params), None)


def win_rate_vs(conn: sqlite3.Connection, opponent: str,
                start: str | None = None, end: str | None = None) -> StatResult:
    conds, params = _range_sql(start, end)
    all_conds = ([conds] if conds else []) + ["opponent = ?"]
    where2 = _where(" AND ".join(all_conds))
    return _rate_result(f"对「{opponent}」胜率",
                        _win_rate_row(conn, where2, [*params, opponent]), opponent)


def _period_label(start: str | None, end: str | None) -> str:
    if start and end:
        return f"{start} 至 {end}"
    if start:
        return f"{start} 以来"
    if end:
        return f"截至 {end}"
    return "全部时间"
