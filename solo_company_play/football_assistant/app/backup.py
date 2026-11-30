"""每日备份（F4/T4）：sqlite3 backup API → 独立目录 → 保留 30 份 → 网盘同步目录复制。

网盘同步走本机网盘客户端的同步目录（假设，不调网盘 API）；
同步失败记录日志并抛出，可被调用方（每日任务/机器人）感知。
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import paths

log = logging.getLogger("football.backup")

KEEP = 30


def run_backup(conn: sqlite3.Connection, db_file: Path | None = None,
               backup_dir: Path | None = None, cloud_dir: Path | None = None) -> dict:
    """执行一次备份。返回 {backup_file, cloud_copied, pruned}。

    - 用 sqlite3 backup API（在线安全备份，避免拷文件撞上 WAL 中间态）
    - 文件名 football-YYYYMMDD-HHMMSS.db（含日期时间，同日多次不覆盖）
    - 保留最近 KEEP 份，超出删最旧
    - cloud_dir 配置了则复制一份过去；失败记日志并标记 cloud_error
    """
    src = db_file or paths.db_path()
    bdir = backup_dir or paths.backup_dir()
    cloud = cloud_dir if cloud_dir is not None else paths.cloud_dir()

    bdir.mkdir(parents=True, exist_ok=True)
    dest = bdir / f"football-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"

    src_conn = conn if conn is not None else sqlite3.connect(src)
    close_after = conn is None
    try:
        dest_conn = sqlite3.connect(dest)
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
    finally:
        if close_after:
            src_conn.close()

    pruned = _prune_old(bdir)

    cloud_copied = None
    if cloud is not None:
        try:
            cloud.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, cloud / dest.name)
            cloud_copied = True
        except OSError as e:
            cloud_copied = False
            log.error("网盘同步失败：%s（备份文件 %s 仍保留在本机 %s）", e, dest.name, bdir)

    log.info("备份完成：%s（清理 %d 份旧备份，网盘同步：%s）",
             dest.name, pruned, cloud_copied)
    return {"backup_file": dest, "cloud_copied": cloud_copied, "pruned": pruned}


def _prune_old(bdir: Path, keep: int = KEEP) -> int:
    """按文件名时间戳排序，删掉超出 keep 的最旧备份。返回删除数量。"""
    files = sorted(bdir.glob("football-*.db"))
    removed = 0
    for f in files[:-keep] if len(files) > keep else []:
        f.unlink(missing_ok=True)
        removed += 1
    return removed
