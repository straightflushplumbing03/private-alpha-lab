# Private Alpha Lab — Current Status

**Audit date:** 2026-11-13
**Auditor:** autonomous agent (OpenHands), on behalf of the owner
**Repository:** `straightflushplumbing03/private-alpha-lab` — **private: true**, default branch `Main`
**Scope:** read-only audit of the live repository and application, plus two
research-integrity fixes found during the audit (see §7).

This document reports what is *verified*, with the command or commit that proves
it. Anything not proven is labelled as such. No strategy is claimed profitable.

---

## 1. GitHub state (verified against the live API on 2026-11-13)

| Item | Value | Evidence |
|------|-------|----------|
| Visibility | **private: true** | `GET /repos/...` → `"private": true` |
| Default branch | `Main` (capital M) | `GET /repos/...` → `"default_branch": "Main"` |
| Created | 2026-11-07T03:25:45Z | repo metadata |
| Last push | 2026-11-09T14:57:23Z | repo metadata |
| Open issues | 0 (only the open PR counts) | `GET /issues` → 5 rows, all PRs |

### Branches (4)

| Branch | Head | State |
|--------|------|-------|
| `Main` | `2fe92be4` | default; now the merge of PR #5 (was `0d3eb76` at audit start) |
| `pal/hardening-2` | `5e96ca38` | merged (PR #3) |
| `pal/phase2-research` | `d8351287` | merged (PR #4) |
| `pal/phase2-data-foundation` | `bcb7219` | **merged during this audit (PR #5)** |

The earlier duplicate `main` branch was **deleted** on 2026-11-07; `git fetch
--prune` shows `- [deleted] (none) -> origin/main`. `Main` is the single
long-lived branch and the CI workflow triggers on it by that exact name.

### Pull requests (5)

| # | State | Head → Base | Title |
|---|-------|-------------|-------|
| 1 | merged | `pal/platform` → `main` | Private Alpha Lab — initial research platform (Modules 1–8) |
| 2 | merged | `main` → `pal/initial-platform` | Main |
| 3 | merged | `pal/hardening-2` → `Main` | Hardening pass 3: exact statistics, point-in-time universe loading, CI |
| 4 | merged | `pal/phase2-research` → `Main` | Phase 3: data integrity + adversarial robustness |
| **5** | **merged** | `pal/phase2-data-foundation` → `Main` | Phase 2: data foundation for genuine historical research |

**PR #5 was merged by the owner during this audit** at 2026-11-13T15:07:21Z; `Main`
is now `2fe92be4` ("Merge pull request #5"). It was verified before merge as open,
not a draft, `mergeable: true`, 18 files, +1623/−18, with CI run `42639797851`
(commit `bcb7219`) green. This audit's own work is **PR #6**, based on `Main`.

### CI (GitHub Actions)

Single workflow `.github/workflows/verify.yml` (job `test`), 16 runs total:

| Run | Branch | SHA | Result |
|-----|--------|-----|--------|
| 43453185979 | `pal/audit-2026-11-13` | `c779a4f` | success |
| 42639797851 | `pal/phase2-data-foundation` | `bcb7219` | success |
| 42631812229 | `Main` | `0d3eb76` | success |
| 42626924712 | `pal/phase2-research` | `d8351287` | success |
| 42424063571 | `pal/phase2-research` | `f6c923a` | success |
| 42420298484 | `Main` | `f8ac0b3` | success |
| 42337602487 | `pal/platform` | `3528759` | **failure** (earliest run, since fixed) |

All runs from 2026-11-07T03:41 onward are green, including this audit's own run
`43453185979` on `pal/audit-2026-11-13`. The workflow runs the test suite, the
safety-invariant suite, `verify_platform.py`, and a CLI smoke test; a
live-yfinance step is `continue-on-error` so it never gates the build.

### Uncommitted changes

The working tree was **clean** on `pal/phase2-data-foundation` at audit start.
Nothing was staged or modified before this audit's own edits, which are now
committed on `pal/audit-2026-11-13` (PR #6).

---

## 2. Application verification (run on 2026-11-13)

### Test suite

```
python -m pytest tests/ -q
240 passed in 49.74s
```

240 = the 238 that existed at PR #5 plus 2 regression tests added by this audit
(§7). 20 test files, ~2971 lines. No mocks of the components under test
(`tests/conftest.py` uses a real temporary SQLite DB and real code paths).

### Platform verification (hard invariants)

```
python scripts/verify_platform.py     # exit 0
```

Confirms: research-only guard passes (no broker SDK importable); adapters
`synthetic/stooq/csv/yfinance` available and 6 paid providers blocked; equities
and futures campaigns run; historical replay and forward observation both
produce labelled records; ranking runs; provider budget is $0 with paid data
disabled; look-ahead audit is clean on 33 features; append-only triggers present
on 5 tables; scipy exact t-tails; HTTP security headers present.

### Smoke test

```
python scripts/smoke_test.py          # exit 0
{"dataset_rows": 17281, "candidates_evaluated": 16, "experiments_stored": 16,
 "paper_closed_trades": 218, "ranked": 16, "validated": 0, "live_trading": false}
```

### Dashboard and API

- `python -m pal.cli serve` starts a Flask app. **23 routes** verified by reading
  `pal/api/app.py`.
- **Auth is enforced**: `GET /api/dashboard` without a token returns **401**;
  `POST /api/login` returns a 43-char session token; authenticated
  `GET /api/dashboard` returns 200 with all sections.
- Dashboard snapshot sections: `market_overview`, `discovery`,
  `active_experiments`, `best_strategies`, `paper_trading`, `risk`,
  `data_status`, `search_history`. `data_status` additionally carries
  `connections`, `coverage`, `datasets`, `identity`, `ingestion`,
  `ingestion_failures`, `provider_budget`, `universe_coverage`, `universe_note`,
  `unsatisfied_capabilities` (6 entries). `risk.live_trading_enabled` is `False`.
- **Security headers** on every response: CSP (`default-src 'self'`),
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy`; HSTS added when TLS is
  detected. `POST /api/login` rejects cross-origin requests.
- `GET /api/health` is unauthenticated and reveals only
  `{status, auth_required, users, live_trading: false, version}`.

### Scanner

**There is no scanner/screener module.** `grep -rni 'scan' pal/` returns a single
unrelated comment; `grep -rni 'screen' pal/` returns nothing; no `scan` CLI
subcommand exists. The audit brief lists a "Scanner" under §2 — it is **not
implemented**. The nearest component is `pal/ranking`, which ranks *strategies*,
not *stocks*.

### Market data adapters

| Adapter | Status | Live result (2026-11-13) |
|---------|--------|--------------------------|
| `synthetic` | available | deterministic demo data |
| `csv` | available | ingests a user-supplied OHLCV file (`fetch --path`) |
| `stooq` | available | raw endpoint blocked on this egress; kept for other egresses |
| `yfinance` | available | **works live**: SPY daily 2019-01-01→2024-12-31 → 1509 rows, completeness 1.0 |
| `polygon`, `alpha_vantage`, `finnhub`, `alpaca`, `databento`, `massive` | blocked (paid) | require explicit operator approval; budget is $0 |

### Database integrity

- 23 tables; 13 append-only triggers on `experiments`, `experiment_events`,
  `trades`, `provider_usage`, `event_log`, `forward_observations`,
  `dataset_versions`.
- `python -m pal.cli backup` writes a timestamped copy and reports
  `integrity: ok`, `tables: 23`; `verify` re-checks it.
- Every dataset row carries provenance: `source`, `provider`,
  `adapter_version`, `retrieved_at`, `source_timestamp`, `coverage_start/end`,
  `completeness`, `raw_hash`, `normalized_hash`, `content_hash`, `license`,
  `limitations`, `warnings`, `corporate_action`.

### Authentication and security

- Passwords: PBKDF2-HMAC-SHA256 (`pal/security/__init__.py`), stdlib only.
- Sessions: random tokens stored **only as SHA-256 hashes**
  (`sessions.token_hash`); logout deletes the row; lockout via `login_attempts`.
- No secret is committed: `.gitignore` excludes `.env*` (except `.env.example`),
  `*.pem`, `*.key`, `var/`, `*.sqlite3`; a scan of tracked files for
  `key/secret/token/password = "<16+ chars>"` returns nothing.

---

## 3. Modules 1–8 — status summary

| Module | Status | Notes |
|--------|--------|-------|
| 1 Research dashboard | **Completed & verified** | 23 routes, auth, all sections, security headers |
| 2 Market data | **Partially implemented** | 4 free adapters real; delisted prices, individual futures, PIT float, long intraday, news **unavailable free** |
| 3 Strategy discovery | **Completed & verified** | bounded search, pairs-only in practice |
| 4 Backtesting | **Completed & verified** | chronological split, walk-forward, DSR/Bonferroni, holdout |
| 5 Pattern discovery | **Completed & verified** | single vs pair comparison, Bonferroni-adjusted |
| 6 Paper trading | **Partially implemented** | replay + forward observation real; **no live feed, no scheduler, no broker** |
| 7 Strategy ranking | **Completed & verified** | multi-factor; **defect fixed by this audit (§7)** |
| 8 Security & reliability | **Completed & verified** | auth, hashing, backups, append-only triggers, safety invariants |

---

## 4. Continuous futures splice

Verified in the previous session and unchanged: `pal continuous` splices
per-contract CSV datasets with `back_ratio` (2 contracts, 1 roll, 80 rows) and
**rejects overlapping contracts** rather than silently producing an ambiguous
series. Covered by `tests/test_continuous.py` (12 tests). The limitation is that
no free source provides the *per-contract* inputs, so the operator must supply
them (see `DATA_REQUIREMENTS.md`).

---

## 5. Honest data reality (re-verified live 2026-11-13)

| Probe | Result |
|-------|--------|
| `yfinance` SPY daily 2019–2024 | **1509 rows, completeness 1.0** |
| `yfinance` TWTR (delisted 2022) | **fails**: "possibly delisted; no timezone found" |
| `yfinance` LEHMQ (Lehman, 2008) | **fails**: no data |
| `yfinance` MNQZ24.CME (individual contract) | **fails**: no data |
| SEC EDGAR ticker→CIK map | **10,405 securities written**, live |
| SEC EDGAR delisted filer (Twitter, CIK 1418091) | **identity + last_filing 2022-12-02** returned |
| Float (`--float`) | fetched, but recorded as *"CURRENT value… not point-in-time and wrong for historical bars"* |
| Intraday 1m, 59-day request | flagged unsatisfiable; earliest free date returned (30-day cap) |

Failed ingests are **not hidden**: `pal ingest-history` reports
`by_status: {failed: 3, success: 1}` after the probes above, with the exact
provider error on each row.

---

## 6. What is *not* proven

- **No strategy is claimed to have an edge.** The largest real run (SPY, 23
  candidates, 2026-11-07) yielded one `robust_out_of_sample` candidate and 18
  robustness-disqualified; deflated Sharpe values are near zero. One symbol, one
  interval — not evidence of an edge.
- Everything in §2 proves the *platform* works. It does not prove a strategy.

---

## 7. Defects found and fixed during this audit

Two **research-integrity** defects were found and fixed. Both contradicted the
project's own documentation.

1. **`validated()` counted robustness-disqualified strategies as validated.**
   `pal/ranking/__init__.py` excluded `fails_out_of_sample`,
   `unprofitable_after_costs`, `insufficient_sample`, `thin_oos` — but **not**
   `robustness_disqualified`. On the real SPY run this made `pal rank` report
   "validated: 1" for a strategy the adversarial battery had disqualified
   (`not_profitable_in_base`, expectancy −0.74 over 70 trades). Docs
   (`EXPERIMENTS.md`, `CAPABILITY_MAP.md`) state the opposite. Fixed by adding
   `robustness_disqualified` to the disqualifying set.

2. **The robustness probe consumed the locked holdout.**
   `pal/discovery/engine.py` passed the **full** frame to `run_perturbations`,
   while `robustness.py` and `engine.py` both documented "never touches the
   locked holdout". Demonstrated: on real SPY, base trades were 48 with the
   holdout included vs 44 without. Fixed by restricting the probe to the
   pre-holdout prefix `frame.iloc[:split.holdout[0]]`.

Both fixes carry regression tests
(`test_ranking_does_not_validate_a_robustness_disqualified_strategy`,
`test_robustness_probe_never_consumes_the_locked_holdout`) which were confirmed
to **fail** on the pre-fix code and **pass** after. Suite: 238 → **240 passing**.

---

## 8. Safety invariants (unchanged, verified)

- **No live trading.** No order router, no broker client, no switch that enables
  one. `pal/config.py` carries a tripwire that aborts if a broker SDK becomes
  importable; `assert_research_only()` passes.
- Paper trading is simulation only; forward records are labelled
  *"hypothetical — forward observation, not a real trade"*.
- No paid data is enabled; budget is $0.
- No other project was read, imported, configured, or deployed from this repository.

---

## 9. Correctness pass (2026-11-15)

Verified on this tree: `python -m pytest tests/ -q` → **377 passed, 1 skipped**
(360 collected before this pass, of which 359 passed and 1 skipped).
`scripts/verify_platform.py` and `scripts/smoke_test.py` both exit 0. The
look-ahead audit in `verify_platform.py` checked 78 features and stayed clean.

What changed:

- `pal/data/sessions.py` is the America/New_York clock for the cash session
  (premarket, regular, after-hours, 15-minute open, 30-minute close, 13:00
  early closes), the CME equity-index session (18:00–17:00 ET, Sunday open),
  and ICT killzones (Asia, London, NY AM, NY PM). `exchange_calendars` supplies
  XNYS and CMES when installed; a bounded holiday and early-close list is the
  fallback. `pal/data/calendar.py`, feature flags, the strategy morning filter,
  and LDMS session levels all call it.
- Prior-session high/low, liquidity sweeps, and failed breakouts use the
  previous completed session. `opening_range_high` / `opening_range_low` are the
  first 15 cash minutes, known only after that window closes.
  `opening_range_breakout` is the cross of that high. Session VWAP and float
  rotation reset on the CME session date, so a Globex session is not split at
  00:00 UTC.
- `ResearchService.run_campaign` fits generated quantiles on the training rows.
  Sparse binary flags enter on `== 1` and exit on `== 0`.
  `run_single_experiment` sets `n_trials` to the number of distinct strategy
  keys already stored for that dataset, including the run. A first
  pre-specified run stays at 1.
- Premarket volume exposed to features is the causal session cumulative.
  The stored per-bar column is unchanged.
- `equity_cost_model` keeps the 2 bp / 3 bp large-cap default at or above $5
  and uses a 10 bp / 25 bp per-side floor below $5. The service selects the
  tier from the training-sample median price and dollar volume.
- A backtest or paper run that reads `float` without `float_point_in_time`
  records `float not point-in-time`.
- `pyproject.toml` runtime dependencies now include scipy, yfinance, gunicorn,
  and exchange_calendars, aligned with `requirements.txt`. The explicit package
  list already contained `pal.scanner`, `pal.catalyst`, and `pal.ldms`.
