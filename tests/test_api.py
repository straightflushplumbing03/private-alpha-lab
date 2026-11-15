"""HTTP API tests using Flask's test client against a real database."""
import pytest

from pal.api.app import create_app
from pal.config import Settings
from pal.db import Database
from pal.security.auth import AuthService


@pytest.fixture()
def app(tmp_path):
    db = Database(tmp_path / "api.sqlite3")
    db.initialize()
    settings = Settings(data_dir=tmp_path, auth_required=True)
    application = create_app(db, settings)
    application.config.update(TESTING=True)
    return application, db


@pytest.fixture()
def client(app):
    application, _ = app
    return application.test_client()


def _make_user(db, email="r@pal.local", password="research-only-123"):
    AuthService(db).create_user(email, password)


def test_health_is_public_and_safe(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["live_trading"] is False


def test_dashboard_requires_auth(client):
    assert client.get("/api/dashboard").status_code == 401


def test_catalysts_route_requires_auth(client):
    assert client.get("/api/catalysts?ticker=ABCD").status_code == 401


def test_login_flow_sets_cookie_and_grants_access(app, client):
    _, db = app
    _make_user(db)
    r = client.post("/api/login", json={"email": "r@pal.local",
                                        "password": "research-only-123"})
    assert r.status_code == 200
    assert r.get_json()["ok"] is True
    # Cookie is set and grants access.
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/session").status_code == 200


def test_login_wrong_password_rejected(client):
    r = client.post("/api/login", json={"email": "r@pal.local", "password": "x"})
    assert r.status_code == 401


def test_login_missing_fields(client):
    r = client.post("/api/login", json={"email": "r@pal.local"})
    assert r.status_code == 400


def test_session_cookie_is_httponly_and_samesite(app, client):
    _, db = app
    _make_user(db)
    r = client.post("/api/login", json={"email": "r@pal.local",
                                        "password": "research-only-123"})
    set_cookie = r.headers.get("Set-Cookie", "")
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie


def test_cross_origin_write_is_rejected(app, client):
    _, db = app
    _make_user(db)
    client.post("/api/login", json={"email": "r@pal.local",
                                    "password": "research-only-123"})
    r = client.post("/api/campaigns/run", json={"dataset_id": 1},
                    headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_logout_clears_access(app, client):
    _, db = app
    _make_user(db)
    client.post("/api/login", json={"email": "r@pal.local",
                                    "password": "research-only-123"})
    client.post("/api/logout")
    assert client.get("/api/dashboard").status_code == 401


def test_fetch_and_campaign_endpoints(app, client):
    _, db = app
    _make_user(db)
    client.post("/api/login", json={"email": "r@pal.local",
                                    "password": "research-only-123"})
    r = client.post("/api/datasets/fetch", json={
        "adapter": "synthetic", "symbol": "MNQ", "interval": "5m",
        "start": "2024-01-01", "end": "2024-02-01"})
    assert r.status_code == 200
    dataset_id = r.get_json()["dataset_id"]
    assert r.get_json()["provenance"]["source"] == "synthetic"

    r = client.post("/api/campaigns/run", json={"dataset_id": dataset_id,
                                                "include_generated": False})
    assert r.status_code == 200
    assert r.get_json()["n_candidates"] > 0

    r = client.get("/api/ranking")
    assert r.status_code == 200
    assert "ranked" in r.get_json()


def test_fetch_validates_required_fields(app, client):
    _, db = app
    _make_user(db)
    client.post("/api/login", json={"email": "r@pal.local",
                                    "password": "research-only-123"})
    r = client.post("/api/datasets/fetch", json={"adapter": "synthetic"})
    assert r.status_code == 400


def test_auth_required_fails_closed_without_users(app, client):
    """If auth is required and no user exists, protected routes stay 401."""
    r = client.get("/api/dashboard")
    assert r.status_code == 401


def test_pages_are_served(client):
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/assets/app.js").status_code == 200
