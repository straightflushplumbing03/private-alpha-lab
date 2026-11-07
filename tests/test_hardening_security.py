"""Security hardening and append-only audit tests.

These exercise real code paths: a real SQLite database, the real Flask app and
the real auth service. Nothing here is mocked.
"""
from __future__ import annotations

import sqlite3

import pytest

from pal.api.app import COOKIE_NAME, create_app
from pal.config import Settings
from pal.data.service import MarketDataService
from pal.db import Database
from pal.security.auth import AuthService


# -- HTTP security headers ----------------------------------------------
@pytest.fixture()
def app(tmp_path):
    db = Database(tmp_path / "sec.sqlite3")
    db.initialize()
    settings = Settings(data_dir=tmp_path, auth_required=True)
    application = create_app(db, settings)
    application.config.update(TESTING=True)
    return application, db


def test_security_headers_present_on_every_response(app):
    application, _ = app
    client = application.test_client()
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


def test_csp_forbids_inline_scripts(app):
    """script-src must not allow 'unsafe-inline' (all JS is served from /assets)."""
    application, _ = app
    client = application.test_client()
    csp = client.get("/").headers["Content-Security-Policy"]
    script_directive = [d for d in csp.split(";") if d.strip().startswith("script-src")][0]
    assert "unsafe-inline" not in script_directive


def test_hsts_only_over_https(app):
    application, _ = app
    client = application.test_client()
    assert "Strict-Transport-Security" not in client.get("/api/health").headers
    r = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" in r.headers


def test_session_cookie_is_httponly_and_samesite(app):
    application, db = app
    AuthService(db).create_user("c@pal.local", "pw-123456")
    client = application.test_client()
    r = client.post("/api/login", json={"email": "c@pal.local", "password": "pw-123456"})
    assert r.status_code == 200
    set_cookie = r.headers["Set-Cookie"]
    assert COOKIE_NAME in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie


def test_secure_cookies_flag_marks_cookie_secure(tmp_path):
    db = Database(tmp_path / "s2.sqlite3")
    db.initialize()
    settings = Settings(data_dir=tmp_path, auth_required=True, secure_cookies=True)
    application = create_app(db, settings)
    application.config.update(TESTING=True)
    AuthService(db).create_user("d@pal.local", "pw-123456")
    r = application.test_client().post(
        "/api/login", json={"email": "d@pal.local", "password": "pw-123456"})
    assert "Secure" in r.headers["Set-Cookie"]


# -- session rotation / revocation --------------------------------------
def test_login_rotates_sessions(db):
    auth = AuthService(db)
    auth.create_user("e@pal.local", "pw-123456")
    first = auth.login("e@pal.local", "pw-123456")
    second = auth.login("e@pal.local", "pw-123456")
    assert first.token != second.token
    assert not auth.validate(first.token).ok, "old session must be invalidated"
    assert auth.validate(second.token).ok


def test_password_change_revokes_sessions(db):
    auth = AuthService(db)
    auth.create_user("f@pal.local", "pw-123456")
    res = auth.login("f@pal.local", "pw-123456")
    assert auth.validate(res.token).ok
    auth.set_password("f@pal.local", "new-pw-999999")
    assert not auth.validate(res.token).ok, "sessions must not survive a password reset"


def test_revoke_sessions_by_user(db):
    auth = AuthService(db)
    uid = auth.create_user("g@pal.local", "pw-123456")
    auth.login("g@pal.local", "pw-123456")
    assert auth.revoke_sessions(uid) >= 1


# -- cross-origin write protection --------------------------------------
def test_cross_origin_write_is_rejected(app):
    application, db = app
    AuthService(db).create_user("h@pal.local", "pw-123456")
    client = application.test_client()
    client.post("/api/login", json={"email": "h@pal.local", "password": "pw-123456"})
    r = client.post("/api/datasets/fetch",
                    headers={"Origin": "https://evil.example"},
                    json={"adapter": "synthetic", "symbol": "X", "interval": "5m",
                          "start": "2024-01-01", "end": "2024-01-02"})
    assert r.status_code == 403


def test_same_origin_write_is_allowed(app):
    application, db = app
    AuthService(db).create_user("i@pal.local", "pw-123456")
    client = application.test_client()
    client.post("/api/login", json={"email": "i@pal.local", "password": "pw-123456"})
    r = client.post("/api/datasets/fetch",
                    headers={"Origin": "http://localhost"},
                    json={"adapter": "synthetic", "symbol": "X", "interval": "5m",
                          "start": "2024-01-01", "end": "2024-01-05"})
    assert r.status_code == 200


# -- append-only audit trail enforced at the DB level -------------------
def _raw(db: Database) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db.path))
    conn.row_factory = sqlite3.Row
    return conn


def test_trades_cannot_be_deleted_or_updated(db, futures_frame):
    dataset_id, frame = futures_frame
    from pal.backtest.costs import FUTURES_DEFAULT
    from pal.backtest.validation import chronological_split
    from pal.discovery.engine import DiscoveryEngine
    from pal.strategies.library import library
    eng = DiscoveryEngine(db)
    eng.run_experiment(
        spec=library()["fut_vwap_reversion"], frame=frame,
        dataset_id=dataset_id, cost=FUTURES_DEFAULT, symbol="MNQ",
        asset_class="futures", split=chronological_split(len(frame), purge=5),
        walk_forward=False, n_trials=1, starting_equity=100_000.0,
        sensitivity=False)
    conn = _raw(db)
    n = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
    assert n > 0
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM trades")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE trades SET net_pnl = 999999")


def test_provider_usage_ledger_is_append_only(db):
    db.execute("INSERT INTO provider_usage (provider, requests, note) VALUES (?,?,?)",
               ("polygon", 1, "test"))
    conn = _raw(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM provider_usage")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE provider_usage SET estimated_cost = 0")


def test_event_log_is_append_only(db):
    AuthService(db).log_event("info", "test_event", "detail")
    conn = _raw(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM event_log")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE event_log SET detail='tampered'")


def test_forward_observations_cannot_be_deleted(db, futures_frame):
    dataset_id, frame = futures_frame
    from pal.backtest.costs import FUTURES_DEFAULT
    from pal.paper.forward import ForwardObserver
    from pal.strategies.library import library
    spec = library()["fut_vwap_reversion"]
    feed = frame.to_dict("records")
    ForwardObserver(db).observe(spec=spec, symbol="MNQ", feed=feed,
                                cost=FUTURES_DEFAULT, feed_name="replay-feed")
    conn = _raw(db)
    n = conn.execute("SELECT COUNT(*) FROM forward_observations").fetchone()[0]
    assert n >= 1
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM forward_observations")


def test_dataset_provenance_history_preserved_on_refetch(db):
    svc = MarketDataService(db)
    svc.fetch_and_store("synthetic", "MNQ", interval="5m",
                        start="2024-01-01", end="2024-02-01", dataset_name="dup")
    svc.fetch_and_store("synthetic", "MNQ", interval="5m",
                        start="2024-01-01", end="2024-03-01", dataset_name="dup")
    assert db.query_one("SELECT COUNT(*) n FROM datasets")["n"] == 1
    assert db.query_one("SELECT COUNT(*) n FROM dataset_versions")["n"] == 1
    conn = _raw(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM dataset_versions")


def test_provenance_json_is_stored(db):
    svc = MarketDataService(db)
    svc.fetch_and_store("synthetic", "MNQ", interval="5m",
                        start="2024-01-01", end="2024-02-01")
    row = db.query_one("SELECT provenance_json FROM datasets")
    assert row["provenance_json"]
    assert "synthetic" in row["provenance_json"]
