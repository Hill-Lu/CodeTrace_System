"""Explicit maintenance operation, never called during application startup."""
from datetime import datetime
from pathlib import Path
import sqlite3
from contextlib import closing


def backup_and_clear(db_path: Path) -> Path:
    """Caller must stop all app workers. Preserve schema and a full backup."""
    db_path = db_path.resolve(strict=True)
    backup_path = db_path.with_name(
        f"{db_path.stem}.before-reset-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3")
    with closing(sqlite3.connect(db_path)) as conn, conn:
        with closing(sqlite3.connect(backup_path)) as backup:
            conn.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("数据库备份校验失败，未清空数据")
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN EXCLUSIVE")
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            conn.execute(f"DELETE FROM {quoted}")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("清空后外键校验失败，事务已回滚")
    return backup_path
