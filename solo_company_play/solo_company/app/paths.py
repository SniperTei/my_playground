"""根定位与路径解析。

目录结构：
  solo_company_play/          <- 容器根（.env / context.md 在这里）
    solo_company/             <- 本项目
      app/                    <- 本文件所在
      data/                   <- SQLite + 日报
        reports/
"""

from __future__ import annotations

from pathlib import Path

APP_DIR = Path(__file__).resolve().parent          # solo_company/app
PROJECT_DIR = APP_DIR.parent                        # solo_company/
CONTAINER_DIR = PROJECT_DIR.parent                  # solo_company_play/

DATA_DIR = PROJECT_DIR / "data"
REPORTS_DIR = DATA_DIR / "reports"
DB_PATH = DATA_DIR / "solo_company.db"
STATIC_DIR = PROJECT_DIR / "static"

CONTEXT_MD = CONTAINER_DIR / "context.md"
PRODUCTS_MD = PROJECT_DIR / "products.md"


def load_env() -> None:
    """逐级向上找 .env（容器根优先），幂等。"""
    from dotenv import load_dotenv

    for candidate in (CONTAINER_DIR / ".env", PROJECT_DIR / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
