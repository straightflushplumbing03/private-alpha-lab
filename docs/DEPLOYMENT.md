# Deployment and operation

## Requirements

- Python 3.11 or newer
- ~200 MB disk for the code and dependencies
- A writable data directory (default `./var`)

Dependencies: numpy, pandas, Flask, requests (see `requirements.txt`).

## Install

```bash
git clone https://github.com/straightflushplumbing03/private-alpha-lab.git
cd private-alpha-lab
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Configure

Copy `.env.example` to `.env` and set what you need. Everything has a safe
default, so an empty configuration still runs (authentication on, live trading
off, bound to `127.0.0.1`).

| Variable | Default | Purpose |
|---|---|---|
| `PAL_DATA_DIR` | `./var` | database, backups and logs |
| `PAL_HOST` | `127.0.0.1` | bind address |
| `PAL_PORT` | `12000` | bind port |
| `PAL_AUTH_REQUIRED` | `true` | require login |
| `PAL_SESSION_TTL_SECONDS` | `28800` | session lifetime |
| `PAL_LOGIN_MAX_ATTEMPTS` | `8` | failed logins before lockout |
| `PAL_LOGIN_LOCKOUT_SECONDS` | `900` | lockout duration |
| `PAL_BOOTSTRAP_EMAIL` | *(unset)* | first-run account email (hosted deploys) |
| `PAL_BOOTSTRAP_PASSWORD` | *(unset)* | first-run account password |
| `PAL_BOOTSTRAP_ROLE` | `researcher` | role for the bootstrapped account |
| `PAL_BOOTSTRAP_RESET` | `false` | rotate the bootstrap password on boot |

## First run

```bash
python -m pal.cli init
python -m pal.cli create-user --email you@example.com
python -m pal.cli seed            # optional demo data
python -m pal.cli serve
```

## Account bootstrap (hosted deploys)

A hosted deploy has no interactive terminal, so `pal.cli create-user` cannot be
used there. Set `PAL_BOOTSTRAP_EMAIL` and `PAL_BOOTSTRAP_PASSWORD` in the
environment instead: the application creates that account on startup **if it
does not already exist**. An existing account is never overwritten, so a
redeploy cannot silently reset a live password. Set `PAL_BOOTSTRAP_RESET=true`
only when you intend to rotate the password on the next boot.

```bash
PAL_BOOTSTRAP_EMAIL=op@example.com \
PAL_BOOTSTRAP_PASSWORD='a-strong-password' \
python -m pal.cli serve
```

Safety properties:

* The password is stored only as a PBKDF2 hash and is never logged or echoed.
* If only one of the two variables is set, bootstrap does nothing (fails closed).
* Creation and any reset are recorded in `event_log` as `warn` events.
* Leave both unset and use `pal.cli create-user` locally.

## Deploying on Render

`render.yaml`, `Procfile` and `wsgi.py` are committed, so a Render Blueprint
deploy is reproducible. The service runs
`gunicorn --bind 0.0.0.0:$PORT wsgi:app` and the health check is `/api/health`.

Set these in the Render dashboard (Environment tab); the two secrets are marked
`sync: false` in `render.yaml` so they are prompted for rather than committed:

| Key | Value |
|---|---|
| `PAL_BOOTSTRAP_EMAIL` | the operator account email |
| `PAL_BOOTSTRAP_PASSWORD` | the operator account password |
| `PAL_AUTH_REQUIRED` | `true` |

### Persistence caveat (important)

The free plan has **no persistent disk**. `render.yaml` sets
`PAL_DATA_DIR=/tmp/pal`, so the SQLite database — including any account in it —
is recreated on every deploy or restart. The bootstrap account is what makes
that survivable: it is re-seeded on each cold start. All research history
(datasets, experiments, paper runs) is lost on restart under this setting.

For durable history, attach a Render Disk (requires a paid instance type) and
point `PAL_DATA_DIR` at its mount path:

```yaml
    disk:
      name: pal-data
      mountPath: /var/pal
      sizeGB: 1
    envVars:
      - key: PAL_DATA_DIR
        value: /var/pal
```

With a disk attached, drop `PAL_BOOTSTRAP_PASSWORD` once you have signed in and
changed it, or leave `PAL_BOOTSTRAP_RESET` unset so the stored password is kept.

## Running the dashboard

```bash
python -m pal.cli serve
# http://127.0.0.1:12000
```

The development server is fine for a private, single-user deployment. For a
shared host, put it behind a reverse proxy and run it with a production WSGI
server, for example:

```bash
pip install waitress
python -c "from waitress import serve; from pal.api.app import create_app; \
from pal.db import Database; from pal.config import load_settings; \
s = load_settings(); s.ensure_dirs(); \
app = create_app(Database(s.resolved_db_path), s); serve(app, host=s.host, port=s.port)"
```

Set `PAL_HOST=0.0.0.0` only behind a proxy you trust, and keep
`PAL_AUTH_REQUIRED=true`.

## Backups

```bash
python -m pal.cli backup --keep 30
```

Snapshots are written to `$PAL_DATA_DIR/backups/`. Schedule this with cron for
a durable deployment. Restoring is done with `pal.db.backup.restore()`, which
takes a safety copy and clears WAL sidecars first.

## Logs

Structured logs go to `$PAL_DATA_DIR/logs/` and to stderr. Security and
lifecycle events are also recorded in the `event_log` table.

## Tests and CI

```bash
python -m pytest tests/ -q
python scripts/smoke_test.py
```

GitHub Actions (`.github/workflows/verify.yml`) runs the test suite, the safety
invariant checks, and a CLI smoke test on every pull request.

## Recommended operating routine

1. Ingest data for the universes you care about.
2. Run a discovery campaign; read the deflated Sharpe and OOS columns, not the
   in-sample equity curve.
3. Inspect the pattern-discovery comparison before believing any single rule.
4. Paper-trade the few strategies that survive ranking.
5. Re-run on new data; a strategy that only worked once is not a strategy.
