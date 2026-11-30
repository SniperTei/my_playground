"""T4/F4 备份测试：生成含日期文件、保留30份删最旧、写独立目录、网盘复制与失败。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlite3

from app import backup, db


def _seed(tmp_path):
    dbf = tmp_path / "data" / "fb.db"
    conn = db.connect(dbf)
    db.init_db(conn)
    db.record_match(conn, db.MatchIn("2026-11-29", "闪电队", 3, 1,
                                     [db.AppearanceIn("张三", 2, 1)]))
    return conn, dbf


def test_backup_creates_dated_file(tmp_path):
    conn, dbf = _seed(tmp_path)
    bdir = tmp_path / "backup_dir"  # 独立于数据库目录
    r = backup.run_backup(conn, db_file=dbf, backup_dir=bdir, cloud_dir=None)
    files = list(bdir.glob("football-*.db"))
    assert len(files) == 1
    assert r["backup_file"] == files[0]
    assert r["cloud_copied"] is None and r["pruned"] == 0
    # 备份文件可独立打开且数据完整
    chk = sqlite3.connect(files[0])
    chk.row_factory = sqlite3.Row
    assert chk.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"] == 1
    chk.close()
    conn.close()


def test_backup_keeps_30_prunes_oldest(tmp_path):
    conn, dbf = _seed(tmp_path)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    # 预置 30 份假备份（文件名按时间递增：000000~000029）
    for i in range(30):
        (bdir / f"football-20260101-0000{i:02d}.db").write_bytes(b"old")
    backup.run_backup(conn, db_file=dbf, backup_dir=bdir, cloud_dir=None)
    files = sorted(p.name for p in bdir.glob("football-*.db"))
    assert len(files) == 30
    assert files[0] == "football-20260101-000001.db"  # 最旧的 000000 被删
    assert backup._prune_old(bdir) == 0  # 已在保留窗口内，不再删
    conn.close()


def test_backup_cloud_copy(tmp_path):
    conn, dbf = _seed(tmp_path)
    cloud = tmp_path / "cloud_sync"
    r = backup.run_backup(conn, db_file=dbf,
                          backup_dir=tmp_path / "b", cloud_dir=cloud)
    assert r["cloud_copied"] is True
    assert len(list(cloud.glob("football-*.db"))) == 1
    conn.close()


def test_backup_cloud_failure_logged(tmp_path, caplog):
    conn, dbf = _seed(tmp_path)
    # 网盘目标是一个文件 → mkdir/copy 必失败
    cloud = tmp_path / "not_a_dir"
    cloud.write_text("blocker")
    import logging
    with caplog.at_level(logging.ERROR, logger="football.backup"):
        r = backup.run_backup(conn, db_file=dbf,
                              backup_dir=tmp_path / "b", cloud_dir=cloud)
    assert r["cloud_copied"] is False
    assert "网盘同步失败" in caplog.text
    conn.close()
