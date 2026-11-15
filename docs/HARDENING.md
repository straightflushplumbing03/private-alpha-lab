# Hardening pass — what changed and what is verified

This document records the hardening pass over the working Phase-1 platform. It
is deliberately blunt about what is verified with real evidence and what is
implemented but not yet exercised against genuine market data.

Nothing in this pass enables live trading, and nothing spends money.

## Why the pass happened

Phase 1 delivered a working platform. A review of the actual code found places
where the platform could *claim* more than it could *prove*, and a few where an
honest result could be lost or misrepresented. The pass fixed those.

## Contradictions corrected

| Was | Problem | Now |
|---|---|---|
| A configuration switch + `guard_live_trading()` | A switch implied live trading could be turned on. | Switch removed. `assert_research_only()` only ever aborts; it cannot grant permission. Live routing is impossible by construction. |
| Docs described the old guard | Documentation contradicted the code. | `SECURITY.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, `.env.example` updated. |
| A failed candidate could abort a campaign | A failed experiment could be lost instead of recorded. | Failures are caught and stored with `status='failed'` and the error text. |
| `status='no_oos_trades'` rejected by the store | A real outcome was rejected by a validator. | The status set now includes `no_oos_trades`. |

## Research-integrity safeguards added

- **Locked final holdout.** The split is now train / validation / test / holdout.
  The holdout is evaluated once and never used to choose, tune or reject a
  strategy.
- **Purge and embargo.** Overlapping labels (a forward-return horizon) can leak
  from train into test. `chronological_split(..., purge=n)` and
  `walk_forward_folds(..., embargo=n)` remove the overlap.
- **Parameter sensitivity.** Each entry threshold is perturbed and re-run on the
  training segment only. A result that depends on one exact threshold is flagged
  `robust: false`.
- **Block bootstrap.** A moving-block bootstrap confidence interval is reported
  alongside the i.i.d. interval, because trade P&L is serially correlated.
- **Minimum sample gate.** `MIN_TRADES_FOR_VALIDATION = 30`; the metrics record
  whether a result meets it.
- **Full search history.** `search_history()` groups every experiment ever run
  by strategy, version and status, including invalidated ones.

## Experiment lifecycle (append-only)

Statuses: `running`, `completed`, `no_trades`, `no_oos_trades`, `failed`,
`cancelled`, `invalidated`. Every transition is written to `experiment_events`.
Database triggers make the record immutable:

- `experiments` rows cannot be `DELETE`d.
- Identity, dataset, split, cost, metric and hash columns cannot be `UPDATE`d.
- Only lifecycle columns (`status`, `termination_reason`, `completed_at`) advance.
- `experiment_events` is append-only.

Each experiment records strategy version, parameter hash, dataset and its
normalized hash, git commit, software version, split, costs, validation config,
execution assumptions and timestamps.

## Provider spending control

`pal/data/budget.py` refuses every paid provider call unless the operator has
both enabled paid data **and** set a positive cap, and then stops the call at the
cap. Defaults: paid disabled, monthly cap 0. Every paid call is recorded in
`provider_usage`. Paid bar adapters (`polygon`, `alpha_vantage`, `finnhub`,
`databento`, `massive`) are not implemented and are refused at the registry.
Alpaca's free IEX feed is a separate market-data client and is not in that list.

## Data hardening

- **Session-aware completeness** (`pal/data/calendar.py`) — completeness is
  computed against declared trading sessions, not a naive 24/7 grid.
- **Zero volume vs missing bar** — a zero-volume bar is a real observation and is
  counted separately from a missing bar.
- **Stale-price and suspicious-volume detection** in `pal/data/quality.py`.
- **Point-in-time universes** (`pal/data/universe.py`) — membership by date, so
  delisted and renamed symbols drop out. With no membership loaded the platform
  states plainly that the universe is survivorship-biased.
- **Provenance expanded** — provider, adapter version, retrieved-at, requested
  range, session, exchange timezone, quality JSON, warnings, corporate-action
  status, raw and normalized hashes.

## Paper trading: two separated workflows

- **Historical replay** (`pal/paper/simulator.py`) — replays recorded bars,
  simulates fills, no network. Stored in `paper_runs` with
  `mode='historical_replay'`.
- **Forward observation** (`pal/paper/forward.py`) — consumes a feed and records
  *hypothetical* signals, labelled as such. Stored separately in
  `forward_observations`. Never places an order.

## Tests

`tests/test_hardening.py` adds 30 targeted tests: append-only enforcement,
lifecycle, budget enforcement, forward-observation isolation, session-aware
quality, point-in-time universe (including CSV import and malformed-file
rejection), purge/embargo, sensitivity, block bootstrap and asset-class
separation. `tests/test_hardening_security.py` adds the security hardening tests.
`tests/test_futures_regimes.py` adds futures-spec, multiplier, look-ahead and
regime tests. `tests/test_stats.py` adds statistics-backend tests. Full suite:
**212 passing**.

## Second hardening pass (data realism, look-ahead, regimes)

- **Futures P&L correctness.** Futures prices are quoted in points; a 1-point
  move is worth the contract multiplier. The engine and the paper simulator now
  apply it (MNQ = \$2/point, ES = \$50/point); equities are unscaled. Previously
  every futures result was understated by the multiplier. `pal/data/futures.py`
  holds the standard CME specs and the roll schedule.
- **Continuous-series honesty.** Yahoo serves a continuous front-month series
  that is not roll-stitched. The adapter records this as a limitation and never
  claims the rolls were applied.
- **Look-ahead detection.** `pal/backtest/lookahead.py` is a behavioural check,
  not a code review: it recomputes a feature on the full frame and on the frame
  truncated at bar *t*. Any difference means the feature saw the future.
- **Regime attribution.** A single aggregate expectancy can hide the fact that
  all profit came from one regime. `pal/backtest/regimes.py` attributes trades to
  causal regimes and ranking flags a strategy that leans on one.

## Third hardening pass (exact statistics, universe loading)

- **Exact statistics.** `pal/stats.py` is the single statistics layer. It uses
  `scipy` when present and falls back to the platform's own approximations when
  it is not, so the platform still installs on a bare box. The important fix:
  the two-sided p-value now uses the **Student-t** tail with `df = trades - 1`
  instead of the normal approximation. The normal tail is too light on small
  samples, so the old p-values were optimistic — exactly where a strategy is
  easiest to fool. `metrics.extra["p_value_backend"]` and
  `scripts/verify_platform.py` record which backend produced a number.
- **Point-in-time universe loading.** `Universe.load_csv()` imports membership
  from `symbol,effective_from[,effective_to,reason]`; `load_current_symbols()`
  records a current listing list but labels it survivorship-biased; and
  `python -m pal.cli universe --csv FILE | --as-of DATE` drives both. A malformed
  file raises rather than importing partial data.
- **CI branch fix.** The default branch became `Main` (capital M) while the
  workflow triggered only on `main`. Branch names are case-sensitive, so
  post-merge CI was silently skipping the default branch. The workflow now
  triggers on `Main`, and the duplicate `main` was deleted (2026-11-07) so the
  two can no longer drift.

## Verification

`scripts/verify_platform.py` exercises the real code paths and reports honestly.
Run it with `python scripts/verify_platform.py`. It exits non-zero if a hard
invariant breaks (a live-trading path appears, a paid provider is reachable
without approval, a feature leaks the future, an append-only trigger is missing,
or the dashboard's security headers are relaxed). It is wired into CI.

## Known limitations (not fixed here)

- No genuine market data is present. Equities and futures campaigns ran against
  **synthetic** data, so every result is a platform test, not a finding.
- No point-in-time universe is loaded by default; results are survivorship-biased
  until a membership file is supplied. The loading path now exists
  (`python -m pal.cli universe --csv`), so this is a data task, not a code gap.
- `scipy` is now a listed dependency; when installed, p-values are exact. Without
  it the platform falls back to its own approximations (and says so).
- The exchange calendar is small and bounded; it is not a licensed calendar.
- Free intraday sources (float, premarket volume, news) are not integrated; the
  CSV adapter accepts user-supplied data for these.
