"""FastAPI 应用工厂：lifespan 初始化 + 静态挂载。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db as app_db
from . import day_cycle
from .ledger import Ledger
from .paths import DB_PATH, STATIC_DIR, ensure_dirs, load_env
from .router import FanoutSink, router


def create_app(db_path=None) -> FastAPI:
    load_env()
    ensure_dirs()
    db = db_path or DB_PATH

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = app_db.connect(db)
        app_db.init_db(conn)
        initial_capital = float(app_db.get_meta(conn, "initial_capital", "2000"))
        ledger = Ledger(db, initial_capital=initial_capital)
        # 崩溃恢复：上次运行遗留的 discussing → stalled
        day_cycle.mark_stalled(conn)
        app.state.conn = conn
        app.state.ledger = ledger
        app.state.sink = FanoutSink()
        app.state.tasks: dict[int, object] = {}
        yield
        ledger.close()
        conn.close()

    app = FastAPI(title="solo_company v2", lifespan=lifespan)
    app.include_router(router)

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
