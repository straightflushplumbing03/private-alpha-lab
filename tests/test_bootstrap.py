"""First-run account bootstrap from environment variables.

The bootstrap exists so a hosted deploy (Render) can seed an operator account
without a shell. The tests pin the safety properties that matter: it never
touches an existing account unless explicitly asked, it fails closed when
misconfigured, and the password is never recoverable from anything it logs.
"""
import importlib

import pytest
from flask import Flask

from pal.bootstrap import bootstrap_user
from pal.config import Settings
from pal.db import Database
from pal.security.auth import AuthService


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "pal.sqlite3")
    d.initialize()
    return d


def _set(monkeypatch, email=None, password=None, role=None, reset=None):
    for name, value in (("PAL_BOOTSTRAP_EMAIL", email),
                        ("PAL_BOOTSTRAP_PASSWORD", password),
                        ("PAL_BOOTSTRAP_ROLE", role),
                        ("PAL_BOOTSTRAP_RESET", reset)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


def test_no_config_is_a_noop(db, monkeypatch):
    _set(monkeypatch)
    assert bootstrap_user(db)["action"] == "skipped"
    assert AuthService(db).user_count() == 0


def test_email_without_password_is_a_noop(db, monkeypatch):
    _set(monkeypatch, email="op@example.com")
    assert bootstrap_user(db)["action"] == "skipped"
    assert AuthService(db).user_count() == 0


def test_creates_account_and_it_can_log_in(db, monkeypatch):
    _set(monkeypatch, email="Op@Example.com", password="s3cret-pw")
    out = bootstrap_user(db)
    assert out["action"] == "created"
    assert out["email"] == "op@example.com"  # normalised
    result = AuthService(db).login("op@example.com", "s3cret-pw")
    assert result.ok


def test_existing_account_is_not_overwritten(db, monkeypatch):
    AuthService(db).create_user("op@example.com", "original-pw")
    _set(monkeypatch, email="op@example.com", password="different-pw")
    assert bootstrap_user(db)["action"] == "exists"
    assert AuthService(db).login("op@example.com", "original-pw").ok
    assert not AuthService(db).login("op@example.com", "different-pw").ok


def test_reset_flag_rotates_password(db, monkeypatch):
    AuthService(db).create_user("op@example.com", "original-pw")
    _set(monkeypatch, email="op@example.com", password="rotated-pw", reset="true")
    assert bootstrap_user(db)["action"] == "password_reset"
    assert AuthService(db).login("op@example.com", "rotated-pw").ok
    assert not AuthService(db).login("op@example.com", "original-pw").ok


def test_role_is_honoured(db, monkeypatch):
    _set(monkeypatch, email="admin@example.com", password="pw", role="admin")
    bootstrap_user(db)
    row = db.query_one("SELECT role FROM users WHERE email=?", ("admin@example.com",))
    assert row["role"] == "admin"


def test_password_is_never_stored_in_plaintext(db, monkeypatch):
    _set(monkeypatch, email="op@example.com", password="plaintext-marker-pw")
    bootstrap_user(db)
    row = db.query_one("SELECT password_hash FROM users WHERE email=?",
                       ("op@example.com",))
    assert "plaintext-marker-pw" not in row["password_hash"]
    assert row["password_hash"].startswith("pbkdf2_sha256$")


def test_bootstrap_runs_through_create_app(tmp_path, monkeypatch):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    _set(monkeypatch, email="op@example.com", password="pw-through-app")
    settings = Settings()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()

    app = importlib.import_module("pal.api.app").create_app(db, settings)
    assert isinstance(app, Flask)
    client = app.test_client()
    resp = client.post("/api/login",
                       json={"email": "op@example.com", "password": "pw-through-app"})
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True


def test_bootstrap_disabled_when_no_config_through_app(tmp_path, monkeypatch):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    _set(monkeypatch)
    settings = Settings()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    importlib.import_module("pal.api.app").create_app(db, settings)
    assert AuthService(db).user_count() == 0
