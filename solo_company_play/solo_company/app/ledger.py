"""SQLite 复式账本（继承 v1 SCHEMA：accounts / transactions / postings）。

所有金钱动作必须走 post()。post() 对 ref_id 幂等（UNIQUE 约束），
决策重放/崩溃恢复不会重复记账。

借贷记号法：posting 记 debit/credit（均 >= 0）。
asset/expense 为借方科目（debit-natural）；liability/equity/income
为贷方科目（credit-natural）。balance() 返回 debit-credit 原始差。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

ACCOUNT_TYPES = ("asset", "liability", "equity", "income", "expense")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    name TEXT PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('asset','liability','equity','income','expense'))
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ref_id TEXT NOT NULL UNIQUE,
    day INTEGER NOT NULL,
    memo TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    txn_id INTEGER NOT NULL REFERENCES transactions(id),
    account TEXT NOT NULL REFERENCES accounts(name),
    debit REAL NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit REAL NOT NULL DEFAULT 0 CHECK (credit >= 0)
);
"""

OPEN_CAPITAL_REF = "bootstrap:initial-capital"

SEED_ACCOUNTS: tuple[tuple[str, str], ...] = (
    ("cash", "asset"),
    ("founder_equity", "equity"),
    ("product_income", "income"),
    ("seo_expense", "expense"),
    ("infra_expense", "expense"),
    ("misc_expense", "expense"),
)


class LedgerError(ValueError):
    pass


class Ledger:
    def __init__(self, path: str | Path, initial_capital: float = 0) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        for name, type_ in SEED_ACCOUNTS:
            self.ensure_account(name, type_)
        if initial_capital > 0 and not self.has_ref(OPEN_CAPITAL_REF):
            self.post(
                OPEN_CAPITAL_REF,
                day=0,
                memo="初始资本注入",
                lines=[
                    ("cash", round(initial_capital, 2), 0.0),
                    ("founder_equity", 0.0, round(initial_capital, 2)),
                ],
            )

    # ----- 科目 -----
    def ensure_account(self, name: str, type_: str) -> None:
        if type_ not in ACCOUNT_TYPES:
            raise LedgerError(f"unknown account type: {type_}")
        self.conn.execute(
            "INSERT INTO accounts(name, type) VALUES(?, ?) ON CONFLICT(name) DO NOTHING",
            (name, type_),
        )
        self.conn.commit()

    def accounts(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT name, type FROM accounts").fetchall()
        return {r["name"]: r["type"] for r in rows}

    # ----- 流水 -----
    def has_ref(self, ref_id: str) -> bool:
        row = self.conn.execute("SELECT id FROM transactions WHERE ref_id=?", (ref_id,)).fetchone()
        return row is not None

    def post(self, ref_id: str, day: int, memo: str, lines: Iterable[Iterable]) -> int | None:
        """记一笔平衡分录。幂等：ref_id 已存在则直接返回 None。

        lines: iterable of (account, debit, credit)。
        """
        if self.has_ref(ref_id):
            return None
        norm: list[tuple[str, float, float]] = []
        for account, debit, credit in lines:
            debit, credit = round(float(debit), 2), round(float(credit), 2)
            if debit < 0 or credit < 0:
                raise LedgerError(f"negative amount in line {account}: {debit}/{credit}")
            if (debit > 0) == (credit > 0):
                raise LedgerError(f"line {account} must have exactly one positive side")
            if account not in self.accounts():
                raise LedgerError(f"unknown account: {account}")
            norm.append((account, debit, credit))
        if not norm:
            raise LedgerError("empty transaction")
        total_debit = round(sum(d for _, d, _ in norm), 2)
        total_credit = round(sum(c for _, _, c in norm), 2)
        if abs(total_debit - total_credit) > 1e-6:
            raise LedgerError(
                f"unbalanced transaction {ref_id}: debit {total_debit} != credit {total_credit}"
            )
        cur = self.conn.execute(
            "INSERT INTO transactions(ref_id, day, memo) VALUES(?, ?, ?)", (ref_id, day, memo)
        )
        txn_id = cur.lastrowid
        self.conn.executemany(
            "INSERT INTO postings(txn_id, account, debit, credit) VALUES(?, ?, ?, ?)",
            [(txn_id, a, d, c) for a, d, c in norm],
        )
        self.conn.commit()
        return txn_id

    # ----- 查询 -----
    def balance(self, account: str) -> float:
        """原始借贷差（借方科目为正）。"""
        row = self.conn.execute(
            "SELECT COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) AS bal "
            "FROM postings WHERE account=?",
            (account,),
        ).fetchone()
        return round(row["bal"], 2)

    def balances(self) -> dict[str, float]:
        rows = self.conn.execute(
            "SELECT account, SUM(debit) - SUM(credit) AS bal FROM postings GROUP BY account"
        ).fetchall()
        return {r["account"]: round(r["bal"], 2) for r in rows}

    def trial_balance(self) -> tuple[float, float]:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c FROM postings"
        ).fetchone()
        return round(row["d"], 2), round(row["c"], 2)

    def pnl(self) -> dict[str, float]:
        """损益视图：income - expense（自然符号）。"""
        result = {"income": 0.0, "expense": 0.0, "net": 0.0}
        for name, type_ in self.accounts().items():
            raw = self.balance(name)
            if type_ == "income":
                result["income"] += -raw
            elif type_ == "expense":
                result["expense"] += raw
        result["income"] = round(result["income"], 2)
        result["expense"] = round(result["expense"], 2)
        result["net"] = round(result["income"] - result["expense"], 2)
        return result

    def transactions(self, limit: int = 100) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM transactions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()

    def close(self) -> None:
        self.conn.close()
