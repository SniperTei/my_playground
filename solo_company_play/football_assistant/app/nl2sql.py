"""NL2SQL 只读查询（F8/T6）：LLM 生成 SQL → Python 只读安检 → 执行 → 表格+说明。

安检双保险（不信任 LLM）：
1. 语句级别：剥注释/空白后必须以 SELECT 开头（或 WITH…SELECT），禁止分号后再跟语句
2. 关键词黑名单：INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/ATTACH/PRAGMA/REPLACE/VACUUM 等
   （出现在任何位置即拒绝，含子串误伤也宁可错杀——单用户只读场景）
执行走只读连接（file:...?mode=ro），SQLite 引擎层面再兜一层底。
"""

from __future__ import annotations

import json
import re
import sqlite3

from . import prompts

_BLACKLIST = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|vacuum|attach|detach|"
    r"pragma|reindex|begin|commit|rollback|release|savepoint|grant|revoke)\b",
    re.IGNORECASE)


class SQLRejected(Exception):
    """SQL 未通过只读安检或执行失败。"""


def _extract_sql(llm_sql: str | None) -> str:
    """LLM 可能包 ```sql 代码围栏，剥掉。"""
    if not llm_sql:
        raise SQLRejected("没有生成 SQL")
    m = re.search(r"```(?:sql)?\s*(.*?)\s*```", llm_sql, re.DOTALL)
    sql = (m.group(1) if m else llm_sql).strip()
    # 剥尾部分号；禁止多语句
    sql = re.sub(r";\s*$", "", sql)
    if ";" in sql:
        raise SQLRejected("只允许单条查询语句")
    return sql


def check_readonly(sql: str) -> str:
    cleaned = _extract_sql(sql)
    no_comments = re.sub(r"--[^\n]*|/\*.*?\*/", " ", cleaned, flags=re.DOTALL)
    first = no_comments.lstrip().split(None, 1)
    if not first or first[0].upper() not in ("SELECT", "WITH"):
        raise SQLRejected("只允许 SELECT 查询")
    if _BLACKLIST.search(no_comments):
        raise SQLRejected("检测到写操作关键词，已拒绝执行")
    return cleaned


def run_query(conn: sqlite3.Connection, question: str, llm=None) -> dict:
    """自然语言 → SQL → 执行。返回 {sql, explain, columns, rows}；转换失败抛 SQLRejected。"""
    llm = llm or __import__("app.llm", fromlist=["chat_json"])
    out = llm.chat_json(prompts.NL2SQL_SYSTEM, prompts.nl2sql_user(question))
    if out.get("error") or not out.get("sql"):
        raise SQLRejected(out.get("error") or "无法把问题转换为查询，请换个问法。")

    sql = check_readonly(out["sql"])

    # 只读连接兜底：即便安检漏网，引擎也拒绝写
    ro = sqlite3.connect(f"file:{_db_file(conn)}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    try:
        cur = ro.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [list(r) for r in cur.fetchall()]
    except sqlite3.Error as e:
        raise SQLRejected(f"查询执行失败：{e}")
    finally:
        ro.close()

    # 结果行数保护：NL2SQL 不带 LIMIT 时补一个展示上限说明
    if len(rows) > 200:
        rows = rows[:200]
        explain = (out.get("explain") or "") + f"（结果过多，仅展示前 200 行）"
    else:
        explain = out.get("explain") or ""
    return {"sql": sql, "explain": explain, "columns": cols, "rows": rows}


def _db_file(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    path = row[2]
    if not path or path == ":memory:":
        raise SQLRejected("内存数据库不支持 NL2SQL（请使用文件数据库）")
    return path.replace("?", "%3f").replace("#", "%23")
