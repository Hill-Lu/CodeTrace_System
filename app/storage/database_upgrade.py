"""Local-only destructive upgrade rule; user confirmation is mandatory."""
from pathlib import Path
import os
import shutil
import sqlite3
from contextlib import closing
from uuid import uuid4

from .model_settings import MODEL_KEYS
from app.updates.release import SCHEMA_VERSION


def database_version(path):
    path = Path(path)
    if not path.exists():
        return 0
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def recover_interrupted_rebuild(path):
    path = Path(path)
    rollback = path.with_name(path.name + ".rollback")
    if rollback.exists() and not path.exists():
        os.replace(rollback, path)
    elif rollback.exists():
        # A crash after switching: only finish cleanup after confirming the new DB.
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("数据库切换未完成，请保留现有文件进行修复")
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise RuntimeError("待恢复数据库结构不兼容")
        rollback.unlink()


def rebuild_database(path, confirmed=False):
    if not confirmed:
        raise PermissionError("需要用户明确确认清除业务数据")
    from .database import Repository
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise RuntimeError("拒绝重建符号链接数据库")
    values = {}
    if path.exists():
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            for key in MODEL_KEYS:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                if row:
                    values[key] = row[0]
    staged = path.with_name(path.name + ".new-" + uuid4().hex)
    rollback = path.with_name(path.name + ".rollback")
    if rollback.exists():
        raise RuntimeError("发现未完成数据库切换，请先恢复，不覆盖旧数据")
    try:
        repo = Repository(staged)
        with repo.connection() as conn:
            conn.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", values.items())
            if dict(conn.execute("SELECT key,value FROM settings")) != values or conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("新版模型配置或数据库校验失败")
        if path.exists():
            os.replace(path, rollback)
        try:
            os.replace(staged, path)
        except Exception:
            if rollback.exists():
                os.replace(rollback, path)
            raise
        rollback.unlink(missing_ok=True)  # short transaction fallback, not a permanent backup
        for suffix in ("-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
    finally:
        staged.unlink(missing_ok=True)


def clear_invalid_indexes(data_root):
    """Only the app-owned index directory; never projects/ZIP source copies."""
    root = Path(data_root).resolve()
    target = root / "indexes"
    if target.exists():
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise RuntimeError("索引路径不安全，未清理")
        shutil.rmtree(target)
