"""Security tests: password hashing, sessions, lockout, audit log."""
import time

from pal.db import Database
from pal.security import hash_password, hash_token, verify_password
from pal.security.auth import AuthService


def test_password_hash_is_salted_and_verifies():
    h1 = hash_password("correct horse")
    h2 = hash_password("correct horse")
    assert h1 != h2  # distinct salts
    assert verify_password("correct horse", h1)
    assert not verify_password("wrong", h1)


def test_password_hash_never_contains_plaintext():
    h = hash_password("supersecret123")
    assert "supersecret123" not in h
    assert h.startswith("pbkdf2_sha256$")


def test_verify_rejects_malformed_hash():
    assert not verify_password("x", "not-a-hash")
    assert not verify_password("x", "")


def test_token_hash_is_not_reversible():
    token = "abc123"
    assert hash_token(token) != token
    assert len(hash_token(token)) == 64


def test_login_success_and_session_validation(db: Database):
    auth = AuthService(db)
    auth.create_user("a@example.com", "pw-123456")
    res = auth.login("a@example.com", "pw-123456")
    assert res.ok and res.token
    valid = auth.validate(res.token)
    assert valid.ok and valid.email == "a@example.com"


def test_login_wrong_password_fails(db: Database):
    auth = AuthService(db)
    auth.create_user("b@example.com", "pw-123456")
    res = auth.login("b@example.com", "nope")
    assert not res.ok
    assert res.token is None


def test_session_token_stored_hashed_not_plaintext(db: Database):
    auth = AuthService(db)
    auth.create_user("c@example.com", "pw-123456")
    res = auth.login("c@example.com", "pw-123456")
    row = db.query_one("SELECT token_hash FROM sessions")
    assert row["token_hash"] != res.token
    assert row["token_hash"] == hash_token(res.token)


def test_lockout_after_repeated_failures(db: Database):
    auth = AuthService(db, max_attempts=3, lockout_seconds=300)
    auth.create_user("d@example.com", "pw-123456")
    for _ in range(3):
        auth.login("d@example.com", "wrong")
    res = auth.login("d@example.com", "pw-123456")  # correct password, but locked
    assert not res.ok
    assert "Too many" in (res.reason or "")


def test_logout_invalidates_session(db: Database):
    auth = AuthService(db)
    auth.create_user("e@example.com", "pw-123456")
    res = auth.login("e@example.com", "pw-123456")
    auth.logout(res.token)
    assert not auth.validate(res.token).ok


def test_expired_session_is_rejected(db: Database):
    auth = AuthService(db, ttl_seconds=-1)
    auth.create_user("f@example.com", "pw-123456")
    res = auth.login("f@example.com", "pw-123456")
    assert not auth.validate(res.token).ok


def test_events_are_audited(db: Database):
    auth = AuthService(db)
    auth.create_user("g@example.com", "pw-123456")
    auth.login("g@example.com", "pw-123456")
    auth.login("g@example.com", "bad")
    events = {r["event"] for r in db.query("SELECT event FROM event_log")}
    assert {"user_created", "login_ok", "login_failed"} <= events


def test_duplicate_user_rejected(db: Database):
    auth = AuthService(db)
    auth.create_user("h@example.com", "pw-123456")
    try:
        auth.create_user("h@example.com", "pw-123456")
    except ValueError:
        return
    raise AssertionError("duplicate user should be rejected")
