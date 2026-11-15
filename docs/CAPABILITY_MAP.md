# Capability map — requirement to code to evidence

Every requested capability mapped to the file that implements it, the test that
exercises it, and the honest verification status. **Verified** means exercised
by a passing test or the verification script. **Implemented, unverified** means
the code path exists and runs, but it has not been exercised against genuine
market data or a live provider — so no claim is made that it works end to end on
real data.

Repository: `github.com/straightflushplumbing03/private-alpha-lab` (private).
Test suite on 2026-11-15: **377 passed, 1 skipped**. CI: `.github/workflows/verify.yml`.

## Phase 2 — data foundation

| # | Module | Code | Evidence | Status |
|---|---|---|---|---|
| 1 | Security master (CIK identity, ticker/name history) | `pal/data/security_master.py` | `tests/test_data_foundation.py`; live EDGAR ticker map wrote 10,419 symbols / 8,009 CIKs | Verified |
| 2 | EDGAR identity + delisting-aware ingestion | `pal/data/edgar_universe.py`, `pal/data/ingest.py` | `tests/test_data_foundation.py`; live on Bed Bath & Beyond and Twitter | Verified |
| 3 | Ingestion manifest (success and failure) | `pal/data/ingest.py`, `pal/cli.py ingest-history` | `tests/test_data_foundation.py` | Verified |
| 4 | Coverage + capability report | `pal/data/coverage.py`, `pal/cli.py coverage` | `tests/test_data_foundation.py` | Verified |
| 5 | Intraday ingestion plan (session grid + free cap) | `pal/data/intraday.py`, `pal/cli.py intraday-plan` | `tests/test_intraday.py` | Verified |
| 6 | Provider research (free vs paid, gaps) | `docs/DATA_PROVIDERS.md` | live endpoint probes recorded 2026-11-07 | Verified |
| 7 | Continuous futures splice (roll-aware) | `pal/data/continuous.py`, `pal/cli.py continuous` | `tests/test_continuous.py`; live 2-contract splice (1 roll, 80 rows) | Verified |

## Phase 4 — free point-in-time universe

| # | Module | Code | Evidence | Status |
|---|---|---|---|---|
| 1 | Free PIT source registry (licence-gated) | `pal/data/pit_sources.py` (`PIT_SOURCES`) | `tests/test_pit_sources.py` | Verified; unlicensed sources refused by default |
| 2 | Ticker-window + daily-snapshot parsers | `pal/data/pit_sources.py` | `tests/test_pit_sources.py` | Verified on real MIT sources (1,262 + 1,221 windows) |
| 3 | Survivorship-bias-free universe build | `pal/cli.py pit`, `build_pit_universe` | live build: **1,352 merged rows, 1,218 symbols, 789 delisted windows** | Verified; MIT sources only |
| 4 | SEC CIK enrichment (permanent id) | `enrich_with_cik` | live: 830 / 1,352 rows linked | Verified; current tickers only (522 unmatched) |
| 5 | Documented dataset + limitations | `data/pit/universe_pit.csv`, `docs/PIT_DATASET.md` | reproduced via `python -m pal.cli pit` | Verified |

## Phase 3 — data integrity & robustness modules

| # | Module | Code | Evidence | Status |
|---|---|---|---|---|
| 1 | SEC EDGAR point-in-time universe | `pal/data/edgar_universe.py` | `tests/test_edgar_universe.py`; validated against real `company.idx` (370,235 rows) | Verified |
| 2 | Roll-aware continuous futures | `pal/data/continuous.py`, `pal/data/service.py`, `pal/cli.py continuous` | `tests/test_continuous.py` | Verified |
| 3 | Adversarial robustness battery | `pal/backtest/robustness.py`, `pal/discovery/engine.py` | `tests/test_robustness.py` | Verified |
| 4 | Evidence levels + robustness in ranking | `pal/ranking/__init__.py` | `tests/test_paper_ranking.py` | Verified |
| 5 | Forward paper observation (MAE/MFE, missed fills) | `pal/paper/forward.py` | `tests/test_hardening.py` | Verified |
| 6 | Dashboard surfacing of evidence/robustness | `pal/api/dashboard.py`, `pal/web/app.js` | `tests/test_paper_ranking.py`; live API pull on real data | Verified |

## Modules 1–8

| # | Requirement | Code | Evidence | Status |
|---|---|---|---|---|
| 1 | Research dashboard (web UI + JSON API) | `pal/web/index.html`, `pal/web/app.js`, `pal/api/app.py`, `pal/api/dashboard.py` | `tests/test_api.py`; `DashboardService.full_snapshot()` | Verified (UI renders stored data; no data is fabricated) |
| 2 | Market data adapters + provenance | `pal/data/{service,base,synthetic,stooq,csv_adapter,yfinance_adapter,quality,calendar,universe,budget}.py` | `tests/test_data.py`, `tests/test_hardening.py`, `tests/test_yfinance.py` | Verified; real data fetched live via `yfinance` (equities + index futures) |
| 3 | Strategy discovery engine | `pal/discovery/engine.py`, `pal/strategies/{library,spec,registry}.py`, `pal/features/__init__.py` | `tests/test_discovery.py`, `tests/test_features.py` | Verified on synthetic data |
| 4 | Backtesting + costs + validation | `pal/backtest/{engine,metrics,validation,costs}.py` | `tests/test_backtest.py`, `tests/test_hardening.py` | Verified on synthetic data |
| 5 | Pattern discovery + experiment store | `pal/discovery/patterns.py`, `pal/experiments/store.py` | `tests/test_discovery.py`, `tests/test_hardening.py` | Verified on synthetic data |
| 6 | Paper trading (replay + forward) | `pal/paper/{simulator,forward}.py` | `tests/test_paper_ranking.py`, `tests/test_hardening.py` | Verified; never places an order |
| 7 | Strategy ranking (multi-measure) | `pal/ranking/__init__.py` | `tests/test_paper_ranking.py` | Verified |
| 8 | Security, auth, backups, logging | `pal/security/*`, `pal/db/backup.py`, `pal/logging_setup.py`, `pal/config.py` | `tests/test_security.py`, `tests/test_backup.py`, `tests/test_safety_invariants.py` | Verified |
| — | US equities scanner | `pal/scanner/{engine,checks,config,session,snapshot}.py`, `pal/cli.py scan` | `tests/test_scanner.py` | Ranks stored bars; does not place orders. `scan` without `--preset` or `--criteria` |
| — | Bar screener (universe pre-filter) | `pal/scanner/{screener,screen_store}.py`, `pal/cli.py screen` | `tests/test_scan.py` | Verified on synthetic data; missing float/premarket is `degraded`, never a false match. `screen --preset` or `--criteria` |

## Module-by-module detail

### Module 1 — Research dashboard
- Market overview, discovery stats, active experiments, best validated
  strategies, paper performance, risk/drawdown, data quality/connection status:
  `DashboardService` in `pal/api/dashboard.py`; rendered by `pal/web/`.
- Auth required by default (`PAL_AUTH_REQUIRED=true`); login page
  `pal/web/login.html`; session tokens hashed server-side.
- Every figure is read from stored records. Missing data is reported as missing,
  not as zero.

### Module 2 — Market data
- Independent adapters: synthetic (default, offline), **yfinance (free, no key;
  US equities + index futures, daily and intraday)**, Stooq (free daily), CSV
  (user-supplied intraday/float/premarket/news columns).
- Historical OHLCV and intraday: synthetic + yfinance + CSV. Float, premarket
  volume, benchmark series: yfinance flags (`--float`, `--premarket`,
  `--benchmark`) or CSV columns (`benchmark_close`, `sector_close`, `float`,
  `premarket_volume`).
- Provenance records source, provider, adapter version, retrieved-at, requested
  vs actual coverage, session, exchange timezone, row count, missing bars,
  completeness, warnings, corporate-action status, raw and normalized hashes,
  and a `limitations` string. Incomplete data is labelled incomplete.
- Paid providers are refused (see safety below).
- Live-verified: real `AAPL`/`SOFI` equities and `MNQ`/`MES`/`NQ`/`ES` futures
  were fetched, stored and backtested on 2026-11-07.

### Module 3 — Strategy discovery
- Feature families in `pal/features/__init__.py`: relative volume, float, float
  rotation, premarket volume, VWAP (+ reclaim/rejection), opening-range breakout,
  failed breakout, volume exhaustion, volume absorption, momentum, volatility
  (+ contraction), liquidity (+ sweep), time of day, market regime,
  relative strength, sector-relative.
- Predefined hypotheses in `pal/strategies/library.py`, grouped by `family` and
  `asset_class`. Configurable combinations generated by
  `generate_combination_candidates` in `pal/discovery/engine.py`.
- The engine does not optimise indicators until a winner appears: every candidate
  is stored with its full metric set, and multiple-testing adjustments
  (deflated Sharpe, Bonferroni) are reported.

### Module 4 — Backtesting
- Recorded per experiment: strategy id + version, parameter hash, dataset id +
  normalized hash, git commit, software version, entry/exit rules, cost model
  (commission, spread, slippage), win rate, average winner/loser, profit factor,
  expectancy, max drawdown, trade count, out-of-sample metrics, confidence
  intervals, validation config, execution assumptions.
- Chronological train/validation/test/**locked holdout**, walk-forward folds with
  **embargo**, **purge** for label overlap, and a **minimum-sample gate**.
- Moving-**block bootstrap** CI (serially correlated P&L) alongside the i.i.d. CI.

### Module 5 — Pattern discovery
- `discover_single_features` and `discover_combinations` with multiple-testing
  adjustment; `compare_single_vs_combo` compares singles against combinations.
- Failed and no-trade experiments are retained (`status` in
  `{no_trades, no_oos_trades, failed}`); nothing is deleted (append-only triggers).

### Module 6 — Paper trading
- Historical replay (`pal/paper/simulator.py`): simulated entries/exits, slippage,
  spread, commission, realized P&L, `mode='historical_replay'`.
- Forward observation (`pal/paper/forward.py`): consumes a feed, records
  hypothetical signals labelled "not a real trade", stored separately in
  `forward_observations`. No brokerage order is ever sent.

### Module 7 — Strategy ranking
- `pal/ranking/__init__.py` scores on net expectancy, profit factor, drawdown,
  sample size, statistical confidence, out-of-sample consistency, paper
  performance and execution feasibility — never win rate alone. `validated()`
  lists only OOS-supported strategies with no disqualifying flag.

### Module 8 — Security and reliability
- Authentication + lockout (`pal/security/auth.py`), PBKDF2-HMAC-SHA256
  passwords, hashed session tokens (`pal/security/__init__.py`).
- Secrets only from the environment; never committed (`.gitignore`, `.env.example`).
- Backups with integrity verification (`pal/db/backup.py`: `backup`, `verify_backup`).
- Structured error logging (`pal/logging_setup.py`).
- Data validation (`pal/data/quality.py`).
- Reproducible experiments (deterministic synthetic seed; recorded hashes).
- Version-controlled strategy configs (`strategy_versions` table + registry).
- Safe defaults (auth on, paid off, server on 127.0.0.1, no live routing).

## Safety invariants (enforced by tests)

- **No live order routing exists.** No broker SDK, no order router, no config
  switch. `assert_research_only()` (`pal/config.py`) can only abort startup.
  Enforced by `tests/test_safety_invariants.py`.
- **No unapproved paid usage.** `pal/data/budget.py` refuses paid providers
  unless enabled *and* capped; defaults are disabled + zero cap. Paid adapters
  raise at the registry. Verified by `tests/test_hardening.py` and
  `scripts/verify_platform.py`.
- **Append-only history.** `experiments` rows cannot be deleted or have their
  metrics changed; only lifecycle columns advance. Verified by triggers +
  `tests/test_hardening.py`.

## Initial research universes

- Equities (small-cap momentum/reversal): price, float, relative volume,
  premarket volume and catalyst screens encoded as hypotheses in
  `pal/strategies/library.py` (`asset_class='equity'`), plus a large-cap
  hypothesis. Screening criteria are not assumed edges.
- Futures: MNQ, MES, NQ, ES hypotheses (`asset_class='futures'`); intraday and
  swing studied separately via distinct strategies and intervals.
- `ResearchService.run_campaign` selects hypotheses **by asset class**, so
  equities and futures are researched independently.
- Point-in-time membership can be loaded (`pal.cli universe --csv`), so a
  backtest can be restricted to the members as of each date instead of the
  survivorship-biased set of symbols that still exist today.

## Session clock and research-integrity fixes (2026-11-15)

| # | Fix | Code | Evidence | Status |
|---|---|---|---|---|
| 1 | New York session clock, DST, early closes, CME Sunday open, ICT killzones | `pal/data/sessions.py`, `pal/data/calendar.py` | `tests/test_session_correctness.py` | Verified. `exchange_calendars` when installed; bounded fallback otherwise |
| 2 | Prior-session levels and a 15-minute opening range | `pal/features/__init__.py`, `pal/ldms/concepts.py` | `tests/test_session_correctness.py`; look-ahead audit clean (78 features) | Verified |
| 3 | Campaign quantiles from training rows; single-run trial count includes prior dataset trials | `pal/api/services.py`, `pal/discovery/engine.py` | `tests/test_session_correctness.py` | Verified |
| 4 | Binary flags are `== 1` / `== 0`, not a vacuous quantile | `pal/discovery/thresholds.py` | `tests/test_session_correctness.py` | Verified |
| 5 | Cumulative premarket volume, causal; per-bar column kept | `pal/data/yfinance_adapter.py`, `premarket_volume` feature | `tests/test_session_correctness.py` | Verified |
| 6 | Sub-$5 cost floor (10 bp spread + 25 bp slippage); large-cap default unchanged | `pal/backtest/costs.py` | `tests/test_session_correctness.py` | Verified |
| 7 | Backtests that read float record `float not point-in-time` unless opted in | `pal/data/float_pit.py` | `tests/test_session_correctness.py` | Verified |
| 8 | Runtime deps in `pyproject.toml` match `requirements.txt`; `pip install .` imports every subpackage | `pyproject.toml`, `requirements.txt` | `tests/test_session_correctness.py` | Verified |

## How to reproduce the evidence

```bash
python -m pytest tests/ -q                 # 377 passed, 1 skipped (2026-11-15)
python scripts/verify_platform.py          # hard invariants; exits non-zero on breach
python scripts/smoke_test.py               # end-to-end sanity check
python -m pal.cli verify                   # readiness report
python -m pal.cli coverage --text          # loaded data + unmet capabilities
python -m pal.cli ingest-history           # every ingestion attempt, incl. failures
```
