"""路径与配置：数据库/备份/网盘目录解析（env 可覆盖，默认相对项目根）。"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def db_path() -> Path:
    p = Path(os.environ.get("FOOTBALL_DB_PATH") or ROOT / "data" / "football.db")
    return p if p.is_absolute() else ROOT / p


def backup_dir() -> Path:
    p = Path(os.environ.get("FOOTBALL_BACKUP_DIR") or ROOT / "backups")
    return p if p.is_absolute() else ROOT / p


def cloud_dir() -> Path | None:
    """网盘同步目录；未配置返回 None。"""
    v = os.environ.get("FOOTBALL_CLOUD_DIR")
    if not v:
        return None
    p = Path(v)
    return p if p.is_absolute() else ROOT / p


def export_dir() -> Path:
    """CSV 导出目录。"""
    p = Path(os.environ.get("FOOTBALL_EXPORT_DIR") or ROOT / "exports")
    return p if p.is_absolute() else ROOT / p
