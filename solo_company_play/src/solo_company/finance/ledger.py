"""SQLite double-entry ledger.

All money movements in every scenario MUST go through post().
post() is idempotent on ref_id (unique constraint) so checkpoint
replay after --resume can never double-record.

Sign convention: postings carry debit/credit amounts (>= 0).
Asset & expense accounts are debit-natural; liability/equity/income
are credit-natural. balance() returns the raw debit-minus-credit sum.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

ACCOUNT_TYPES = ("asset", "liability", "equity", "income", "expense")
DEBIT_NATURAL = ("asset", "expense")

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
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    qty REAL NOT NULL,
    unit_cost REAL NOT NULL,
    opened_day INTEGER NOT NULL,
    closed_day INTEGER,
    meta TEXT NOT NULL DEFAULT '{}'
);
"""

OPEN_CAPITAL_REF = "bootstrap:initial-capital"


class LedgerError(ValueError):
    pass


class Ledger:
    def __init__(self, path: str | Path, initial_capital: float = 0) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        if initial_capital > 0 and not self.has_ref(OPEN_CAPITAL_REF):
            self.ensure_account("cash", "asset")
            self.ensure_account("founder_equity", "equity")
            self.post(
                OPEN_CAPITAL_REF,
                day=0,
                memo="初始资本注入",
                lines=[("cash", round(initial_capital, 2), 0.0), ("founder_equity", 0.0, round(initial_capital, 2))],
            )

    # ----- accounts -----
    def ensure_account(self, name: str, type_: str) -> None:
        if type_ not in ACCOUNT_TYPES:
            raise LedgerError(f"unknown account type: {type_}")
        self.conn.execute(
            "INSERT INTO accounts(name, type) VALUES(?, ?) ON CONFLICT(name) DO NOTHING", (name, type_)
        )
        self.conn.commit()

    def accounts(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT name, type FROM accounts").fetchall()
        return {r["name"]: r["type"] for r in rows}

    # ----- transactions -----
    def has_ref(self, ref_id: str) -> bool:
        row = self.conn.execute("SELECT id FROM transactions WHERE ref_id=?", (ref_id,)).fetchone()
        return row is not None

    def post(self, ref_id: str, day: int, memo: str, lines: Iterable[Iterable[Any]]) -> int | None:
        """Post a balanced transaction. Idempotent: existing ref_id is a no-op.

        lines: iterable of (account, debit, credit).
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
            raise LedgerError(f"unbalanced transaction {ref_id}: debit {total_debit} != credit {total_credit}")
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

    # ----- queries -----
    def balance(self, account: str) -> float:
        """Raw debit-credit sum (positive for debit-natural accounts)."""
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
        row = self.conn.execute("SELECT COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c FROM postings").fetchone()
        return round(row["d"], 2), round(row["c"], 2)

    def pnl(self) -> dict[str, float]:
        """Realized P&L view: income minus expense (natural sign)."""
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

    # ----- positions (non-money holdings: content items, stock lots) -----
    def open_position(self, kind: str, ref: str, qty: float, unit_cost: float, day: int, meta: dict | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO positions(kind, ref, qty, unit_cost, opened_day, meta) VALUES(?, ?, ?, ?, ?, ?)",
            (kind, ref, qty, unit_cost, day, json.dumps(meta or {}, ensure_ascii=False)),
        )
        self.conn.commit()
        return cur.lastrowid

    def open_positions(self, kind: str | None = None) -> list[sqlite3.Row]:
        return self._positions(kind, open_only=True)

    def all_positions(self, kind: str | None = None) -> list[sqlite3.Row]:
        return self._positions(kind, open_only=False)

    def _positions(self, kind: str | None, open_only: bool) -> list[sqlite3.Row]:
        sql = "SELECT * FROM positions"
        conds, params = [], []
        if open_only:
            conds.append("closed_day IS NULL")
        if kind:
            conds.append("kind=?")
            params.append(kind)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY id"
        return self.conn.execute(sql, params).fetchall()

    def reduce_positions_fifo(self, kind: str, ref: str, qty: float, close_day: int) -> float:
        """Consume `qty` from open positions (FIFO). Returns cost basis of consumed qty."""
        remaining = qty
        basis = 0.0
        for row in self.open_positions(kind):
            if row["ref"] != ref or remaining <= 1e-9:
                continue
            take = min(row["qty"], remaining)
            basis += take * row["unit_cost"]
            new_qty = round(row["qty"] - take, 6)
            if new_qty <= 1e-9:
                self.conn.execute(
                    "UPDATE positions SET qty=0, closed_day=? WHERE id=?", (close_day, row["id"])
                )
            else:
                self.conn.execute("UPDATE positions SET qty=? WHERE id=?", (new_qty, row["id"]))
            remaining = round(remaining - take, 6)
        if remaining > 1e-9:
            raise LedgerError(f"insufficient open positions {kind}/{ref}: short by {remaining}")
        self.conn.commit()
        return round(basis, 2)

    def close_expired(self, kind: str, day: int, predicate) -> list[int]:
        """Close open positions of `kind` where predicate(row_meta_dict, opened_day, day) is True."""
        closed: list[int] = []
        for row in self.open_positions(kind):
            meta = json.loads(row["meta"])
            if predicate(meta, row["opened_day"], day):
                self.conn.execute("UPDATE positions SET closed_day=? WHERE id=?", (day, row["id"]))
                closed.append(row["id"])
        if closed:
            self.conn.commit()
        return closed

    def set_position_meta(self, pos_id: int, meta: dict) -> None:
        self.conn.execute(
            "UPDATE positions SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), pos_id)
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
