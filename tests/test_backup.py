"""Database backup / restore tests."""
from pathlib import Path

from pal.db import Database
from pal.db.backup import backup, list_backups, restore


def test_backup_creates_file(tmp_path):
    db_path = tmp_path / "pal.sqlite3"
    db = Database(db_path)
    db.initialize()
    db.execute("INSERT INTO event_log (level, event) VALUES ('info','x')")
    dest = backup(db_path, tmp_path / "backups", keep=3)
    assert dest.exists()
    assert dest.stat().st_size > 0


def test_backup_rotation_keeps_n(tmp_path, monkeypatch):
    import pal.db.backup as bk

    db_path = tmp_path / "pal.sqlite3"
    Database(db_path).initialize()
    dest_dir = tmp_path / "backups"
    # Create several distinct backups by controlling the timestamp.
    stamps = ["20240101T000000Z", "20240102T000000Z", "20240103T000000Z", "20240104T000000Z"]
    for s in stamps:
        monkeypatch.setattr(bk.time, "strftime", lambda fmt, *a, _s=s: _s)
        backup(db_path, dest_dir, keep=2)
    assert len(list_backups(dest_dir)) == 2


def test_restore_recovers_data(tmp_path):
    db_path = tmp_path / "pal.sqlite3"
    db = Database(db_path)
    db.initialize()
    db.execute("INSERT INTO event_log (level, event) VALUES ('info','before')")
    snap = backup(db_path, tmp_path / "backups")

    db.execute("INSERT INTO event_log (level, event) VALUES ('info','after')")
    assert len(db.query("SELECT * FROM event_log")) == 2

    restore(snap, db_path)
    restored = Database(db_path)
    rows = restored.query("SELECT * FROM event_log")
    assert len(rows) == 1
    assert rows[0]["event"] == "before"
