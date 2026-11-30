"""共享 fixtures：内存/临时文件数据库。"""

from __future__ import annotations

import pytest

from app import db as app_db
from app.ledger import Ledger


@pytest.fixture()
def tmp_db(tmp_path):
    conn = app_db.connect(tmp_path / "test.db")
    app_db.init_db(conn)
    yield conn
    conn.close()


@pytest.fixture()
def ledger(tmp_path):
    led = Ledger(tmp_path / "ledger.db", initial_capital=2000.0)
    yield led
    led.close()
