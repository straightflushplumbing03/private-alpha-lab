# Security model

## No live trading — by construction

- There is **no broker client and no order-routing code** in this repository.
- There is **no configuration switch** that can enable live trading. Any former
  live-trading override has been removed entirely.
- `config.assert_research_only()` aborts startup if a broker SDK ever appears in
  the environment. It is a tripwire that can only abort; it never grants
  permission.
- The historical paper simulator only replays recorded bars. It never opens a
  network connection.
- `tests/test_safety_invariants.py` fails the build if a broker symbol, a
  hard-coded secret, or a cross-project dependency is ever introduced.


## Authentication

- Accounts are created by an administrator on the host
  (`python -m pal.cli create-user`). There is no public sign-up endpoint.
- Passwords are hashed with PBKDF2-HMAC-SHA256 and a per-user random salt
  (`pal/security/__init__.py`). Plaintext passwords are never stored or logged.
- Sessions are opaque random tokens. Only the SHA-256 **hash** of a token is
  stored server-side, so a database read does not yield usable tokens.
- Sessions expire after `PAL_SESSION_TTL_SECONDS` (default 8 hours).
- Repeated failed logins lock an account for `PAL_LOGIN_LOCKOUT_SECONDS`.

## Web hardening

- The session cookie is `HttpOnly` and `SameSite=Strict`.
- State-changing requests (`POST`) are checked against the request `Origin`;
  a cross-origin request is rejected with 403.
- Request bodies are capped (`MAX_CONTENT_LENGTH`).
- Error responses never include secrets; detail is written to the server log.
- Authentication is required by default and **fails closed**: if no user
  exists, protected endpoints return 401 rather than falling open.

## Secrets

- All configuration comes from environment variables. Nothing secret is stored
  in the repository.
- `.env` and `var/` are git-ignored; `.env.example` documents the variables
  without values.
- The safety test scans the source tree for common credential patterns.

## Data integrity and backups

- `python -m pal.cli backup` writes a timestamped snapshot to `var/backups/`
  and rotates to keep the most recent N.
- `pal/db/backup.restore()` removes the database and its WAL/SHM sidecars
  before copying a snapshot back, so a stale write-ahead log cannot resurrect
  post-snapshot data.
- A safety copy of the current database is taken before any restore.

## Audit trail

Security and lifecycle events (`user_created`, `login_ok`, `login_failed`,
`login_locked`, `logout`, `dataset_stored`, `experiment_run`, `backup_created`)
are written to the `event_log` table with a timestamp.

## Reporting a problem

This is a private research tool. If you find a security issue, report it to the
repository owner directly; do not open a public issue.
