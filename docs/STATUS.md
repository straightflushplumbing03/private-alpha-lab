# Status — completed work and remaining blockers

As of the hardening pass. This is the honest state: it separates what is built
and tested from what is built but not proven, and from what is blocked.

## Completed and tested

1. **Private GitHub repository** — `straightflushplumbing03/private-alpha-lab`,
   confirmed `private: true` via the GitHub API. Default branch `main` holds the
   scaffold; the full platform is on `pal/platform` under PR #1.
2. **Runnable application** — `python -m pal.cli serve` (dashboard + JSON API),
   `python -m pal.cli init|seed|fetch|campaign|experiment|patterns|paper|forward|
   history|invalidate|budget|rank|backup|verify`.
3. **Research dashboard** — market overview, discovery stats, active experiments,
   best validated strategies, paper performance, risk/drawdown, data quality and
   provider budget; auth on by default.
4. **Documented experiment system** — `docs/EXPERIMENTS.md`, append-only
   `experiments` + `experiment_events`, lifecycle statuses, hashes, full search
   history.
5. **Tested backtesting foundation** — costs, spread, slippage, win rate,
   expectancy, profit factor, drawdown, trade count, OOS metrics, confidence
   intervals, locked holdout, purge/embargo, walk-forward, sensitivity,
   multiple-testing safeguards.
6. **Paper-trading architecture** — historical replay and forward observation,
   separated and labelled; no live order routing.
7. **Automated tests** — **120 passing** locally and in CI
   (`.github/workflows/verify.yml`, green on `pal/platform`).
8. **Setup and deployment instructions** — `docs/DEPLOYMENT.md`, `README.md`.
9. **Provider spend protection** — paid providers disabled and capped at zero by
   default; verified by `tests/test_hardening.py` and `scripts/verify_platform.py`.
10. **Equities and futures tested independently** — `run_campaign` selects
    hypotheses by asset class; verified on synthetic datasets for both.

## Built but not proven on real data

- **Adapters for genuine market data.** The synthetic and CSV paths are verified.
  The Stooq path is implemented but could not be exercised from this environment
  (see blockers). No paid provider is implemented, by design.
- **All strategy results.** Every campaign in this environment ran on **synthetic**
  data, so the results prove the platform works, not that any strategy has an
  edge. No historical result is claimed as a finding.
- **Intraday-only inputs** (float, premarket volume, news/catalysts). The CSV
  adapter accepts them; no free source is integrated, so they are unverified
  against a real feed.

## Blockers (external, not code)

1. **Free market-data egress is blocked from this environment.** Stooq returns a
   JavaScript proof-of-work challenge (`HTTP 404` on the CSV endpoint, a
   `__verify` challenge page on the HTML endpoint); Yahoo Finance returns
   `HTTP 429`. So genuine equities/futures data could not be fetched here.
   Resolution: run the fetch from an allowed egress, or supply a licensed CSV.
2. **No point-in-time universe is loaded.** Results are survivorship-biased until
   a universe is supplied. The platform states this plainly
   (`Universe.coverage_note()`).
3. **`scipy` is not installed.** The platform uses its own normal approximations
   for the deflated Sharpe and p-values; they are approximations, not exact.
4. **The exchange calendar is small and bounded** (`pal/data/calendar.py`). It is
   not a licensed trading calendar.

## Explicitly out of scope (by directive)

- Live order routing. It does not exist and must not be added.
- Paid data subscriptions or paid services without approval.

## Next steps

1. Fetch genuine data through an allowed egress (or drop in a licensed CSV) and
   re-run the campaigns to replace synthetic results with real ones.
2. Load a point-in-time universe to remove survivorship bias.
3. If desired, install `scipy` for exact multiple-testing statistics.
4. Add a second GitHub collaborator so the review gate on PRs is enforceable.
