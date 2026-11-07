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


def verify_backup(path: Path) -> dict:
    """Check that a backup file is a readable, self-consistent SQLite database.

    Runs SQLite's integrity check and counts the core tables so a corrupt or
    truncated snapshot is caught before it is relied upon for a restore.
    """
    if not path.exists():
        return {"ok": False, "path": str(path), "error": "file not found"}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            counts = {}
            for t in ("datasets", "bars", "experiments", "strategy_versions"):
                if t in tables:
                    counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return {"ok": False, "path": str(path), "error": str(exc)}
    return {"ok": integrity == "ok", "path": str(path),
            "integrity": integrity, "tables": len(tables), "counts": counts}


def verify_latest(dest_dir: Path) -> dict:
    backups = sorted(dest_dir.glob("pal-*.sqlite3"))
    if not backups:
        return {"ok": False, "error": "no backups found", "path": None}
    return verify_backup(backups[-1])

