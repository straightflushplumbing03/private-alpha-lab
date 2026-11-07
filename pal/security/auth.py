"""Authentication, sessions and audit logging.

Design notes
------------
* Passwords are PBKDF2-hashed (see :mod:`pal.security`).
* Session tokens are random and stored only as SHA-256 hashes.
* Repeated failed logins for an email are counted and temporarily locked out.
* Every security-relevant event is written to ``event_log``.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from pal.db import Database
from pal.security import (
    hash_password,
    hash_token,
    new_token,
    verify_password,
)


@dataclass
class AuthResult:
    ok: bool
    token: str | None = None
    user_id: int | None = None
    email: str | None = None
    role: str | None = None
    reason: str | None = None


class AuthService:
    def __init__(self, db: Database, *, ttl_seconds: int = 8 * 3600,
                 max_attempts: int = 8, lockout_seconds: int = 900):
        self.db = db
        self.ttl_seconds = ttl_seconds
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds

    # -- user management -------------------------------------------------
    def create_user(self, email: str, password: str, role: str = "researcher") -> int:
        email = email.strip().lower()
        if "@" not in email:
            raise ValueError("invalid email")
        existing = self.db.query_one("SELECT id FROM users WHERE email=?", (email,))
        if existing:
            raise ValueError("user already exists")
        self.db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (?,?,?)",
            (email, hash_password(password), role),
        )
        row = self.db.query_one("SELECT id FROM users WHERE email=?", (email,))
        self.log_event("info", "user_created", f"user_id={row['id']}")
        return int(row["id"])

    def set_password(self, email: str, password: str) -> None:
        email = email.strip().lower()
        self.db.execute(
            "UPDATE users SET password_hash=? WHERE email=?",
            (hash_password(password), email),
        )
        # Changing a password revokes every existing session for that user, so a
        # stolen or shared session cannot survive a credential reset.
        row = self.db.query_one("SELECT id FROM users WHERE email=?", (email,))
        if row:
            self.revoke_sessions(int(row["id"]))
        self.log_event("info", "password_changed", f"email={email}")

    def revoke_sessions(self, user_id: int) -> int:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return cur.rowcount

    def user_count(self) -> int:
        row = self.db.query_one("SELECT COUNT(*) AS n FROM users")
        return int(row["n"]) if row else 0

    # -- login / sessions ------------------------------------------------
    def _locked_out(self, email: str) -> bool:
        since = time.time() - self.lockout_seconds
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM login_attempts "
            "WHERE email=? AND success=0 AND attempted_at>=?",
            (email, since),
        )
        return bool(row and row["n"] >= self.max_attempts)

    def login(self, email: str, password: str) -> AuthResult:
        email = email.strip().lower()
        if self._locked_out(email):
            self.log_event("warn", "login_locked", f"email={email}")
            return AuthResult(False, reason="Too many failed attempts. Try again later.")
        row = self.db.query_one(
            "SELECT id, password_hash, role, disabled FROM users WHERE email=?", (email,)
        )
        ok = bool(row) and not row["disabled"] and verify_password(password, row["password_hash"])
        self.db.execute(
            "INSERT INTO login_attempts (email, attempted_at, success) VALUES (?,?,?)",
            (email, time.time(), 1 if ok else 0),
        )
        if not ok:
            self.log_event("warn", "login_failed", f"email={email}")
            return AuthResult(False, reason="Invalid email or password.")
        token = new_token()
        now = time.time()
        # Rotate: drop this user's other sessions on login so only the newest
        # session is valid. A leaked old cookie stops working immediately.
        self.revoke_sessions(int(row["id"]))
        self.db.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) "
            "VALUES (?,?,?,?)",
            (hash_token(token), row["id"], now, now + self.ttl_seconds),
        )
        self.log_event("info", "login_ok", f"user_id={row['id']}")
        return AuthResult(True, token=token, user_id=row["id"], email=email, role=row["role"])

    def logout(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash=?", (hash_token(token),))

    def validate(self, token: str | None) -> AuthResult:
        if not token:
            return AuthResult(False, reason="missing token")
        row = self.db.query_one(
            "SELECT s.user_id, s.expires_at, u.email, u.role, u.disabled "
            "FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
            (hash_token(token),),
        )
        if not row:
            return AuthResult(False, reason="invalid token")
        if row["expires_at"] < time.time():
            self.logout(token)
            return AuthResult(False, reason="expired")
        if row["disabled"]:
            return AuthResult(False, reason="disabled")
        return AuthResult(True, token=token, user_id=row["user_id"],
                          email=row["email"], role=row["role"])

    def purge_expired_sessions(self) -> int:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
            return cur.rowcount

    # -- audit log -------------------------------------------------------
    def log_event(self, level: str, event: str, detail: str = "") -> None:
        self.db.execute(
            "INSERT INTO event_log (level, event, detail) VALUES (?,?,?)",
            (level, event, detail),
        )
