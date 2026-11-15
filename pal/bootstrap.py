"""First-run account bootstrap from environment variables.

A hosted deployment (Render, Fly, a container) has no interactive terminal, so
``pal.cli create-user`` cannot be used there. When the operator sets
``PAL_BOOTSTRAP_EMAIL`` and ``PAL_BOOTSTRAP_PASSWORD`` the application creates
that account on startup if it does not already exist.

Safety rules, in order of importance:

* The password is never logged, echoed, or written anywhere but as a PBKDF2
  hash in the ``users`` table.
* The account is only created when it is *absent*. An existing account is left
  untouched, so a redeploy cannot silently reset a password.
* Rotation is opt-in via ``PAL_BOOTSTRAP_RESET=true``. Without it a bootstrap
  password set once is ignored on every later boot.
* Anything less than both variables set is a no-op, so a misconfigured deploy
  fails closed rather than creating a blank account.
"""
from __future__ import annotations

import os

from pal.db import Database
from pal.security.auth import AuthService


def bootstrap_user(db: Database) -> dict:
    """Create the bootstrap account if configured and absent.

    Returns a small status dict (never containing the password) so callers can
    log or assert on the outcome.
    """
    email = (os.environ.get("PAL_BOOTSTRAP_EMAIL") or "").strip().lower()
    password = os.environ.get("PAL_BOOTSTRAP_PASSWORD") or ""
    role = (os.environ.get("PAL_BOOTSTRAP_ROLE") or "researcher").strip() or "researcher"
    reset = (os.environ.get("PAL_BOOTSTRAP_RESET") or "").strip().lower() in {
        "1", "true", "yes", "on"}

    if not email or not password:
        return {"action": "skipped", "reason": "no bootstrap credentials configured"}

    auth = AuthService(db)
    existing = db.query_one("SELECT id FROM users WHERE email=?", (email,))
    if existing:
        if reset:
            auth.set_password(email, password)
            auth.log_event("warn", "bootstrap_password_reset", f"email={email}")
            return {"action": "password_reset", "email": email}
        return {"action": "exists", "email": email}

    uid = auth.create_user(email, password, role=role)
    auth.log_event("warn", "bootstrap_user_created", f"user_id={uid} email={email}")
    return {"action": "created", "email": email, "user_id": uid, "role": role}
