"""Database backup and restore helpers.

SQLite's online backup API produces a consistent snapshot even while the
database is in use. Backups are rotated by count so disk use stays bounded.
"""
from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path


def backup(db_path: Path, dest_dir: Path, *, keep: int = 10) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = dest_dir / f"pal-{stamp}.sqlite3"
    src = sqlite3.connect(str(db_path))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    _rotate(dest_dir, keep=keep)
    return dest


def _rotate(dest_dir: Path, *, keep: int) -> None:
    backups = sorted(dest_dir.glob("pal-*.sqlite3"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)


def restore(backup_path: Path, db_path: Path) -> None:
    if not backup_path.exists():
        raise FileNotFoundError(backup_path)
    if db_path.exists():
        safety = db_path.with_suffix(db_path.suffix + f".pre-restore-{int(time.time())}")
        shutil.copy2(db_path, safety)
    # Remove the database and its WAL/SHM sidecars before copying the snapshot.
    # Overwriting in place is unsafe: a WAL-mode database can replay a stale
    # write-ahead log over the new file, resurrecting post-snapshot data or
    # raising "disk I/O error".
    for path in (db_path.with_name(db_path.name + "-wal"),
                 db_path.with_name(db_path.name + "-shm"),
                 db_path):
        path.unlink(missing_ok=True)
    shutil.copy2(backup_path, db_path)


def list_backups(dest_dir: Path) -> list[dict]:
    out = []
    for p in sorted(dest_dir.glob("pal-*.sqlite3")):
        st = p.stat()
        out.append({"path": str(p), "size": st.st_size,
                    "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))})
    return out
