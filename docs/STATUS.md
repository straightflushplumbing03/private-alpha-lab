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
7. **Automated tests** — **170 passing** locally and in CI
   (`.github/workflows/verify.yml`). The workflow runs on pull requests and on
   pushes to **both** `main` and `Main` (see the branch note below).
8. **Setup and deployment instructions** — `docs/DEPLOYMENT.md`, `README.md`.
9. **Provider spend protection** — paid providers disabled and capped at zero by
   default; verified by `tests/test_hardening.py` and `scripts/verify_platform.py`.
10. **Equities and futures tested independently** — `run_campaign` selects
    hypotheses by asset class; verified on synthetic datasets for both.
11. **Futures contract realism** — `pal/data/futures.py` records standard CME
    specs (multiplier, tick size/value, roll schedule) for MNQ/MES/NQ/ES and
    others. Backtests and paper runs apply the **contract multiplier**, so a
    1-point MNQ move is \$2, not \$1. The multiplier and the contract spec are
    recorded in every experiment's execution assumptions. Exposed via
    `pal.cli futures` and `GET /api/futures`.
12. **Look-ahead guard** — `pal/backtest/lookahead.py` recomputes each feature on
    the full frame and on the frame truncated at bar *t* and compares the value
    at *t*. All 33 library features are verified causal; a planted leak is
    caught. A guard-rail test fails the build if a leaky feature is added.
    Exposed via `pal.cli lookahead`.
13. **Regime attribution** — `pal/backtest/regimes.py` labels every bar with a
    causal regime (trend up/down, range low/high vol) and attributes
    train+validation trades to the regime in force at entry. A strategy whose
    trades concentrate in one regime is flagged `regime_concentrated` in ranking.
14. **Exact statistics backend** — `pal/stats.py` uses `scipy` when present for
    exact Student-t p-values and precise normal CDF/PPF, and falls back to the
    platform's own approximations otherwise. The two-sided p-value now uses the
    **t** distribution (df = trades - 1), which is strictly more conservative
    than the normal approximation on small samples — where a strategy is easiest
    to fool. The live backend is recorded on every metrics object and reported by
    `scripts/verify_platform.py`. New dependency: `scipy` (optional; listed in
    `requirements.txt`).
15. **Point-in-time universe loading** — `Universe.load_csv()` imports genuine
    membership from a CSV (`symbol,effective_from[,effective_to,reason]`),
    `Universe.load_current_symbols()` records a current listing list **labelled
    as survivorship-biased**, and `python -m pal.cli universe --csv FILE` /
    `--as-of DATE` drives both. Malformed files are rejected with a clear error
    rather than partially imported. This is the mechanism that removes the
    survivorship-bias blocker; it still needs a real membership file supplied.

## Built but not proven on real data

- **All strategy results.** Every strategy campaign in this environment has run
  on **synthetic** data or on a small real sample, so the results prove the
  platform works, not that any strategy has an edge. No historical result is
  claimed as a finding.
- **Point-in-time float and historical catalysts.** `yfinance` provides the
  current float and recent headlines, but neither is point-in-time, so neither is
  used as a historical signal here.

## Blockers (external, not code)

1. **~~Free market-data egress blocked.~~ RESOLVED (2026-11-07).** The
   `yfinance` package reaches Yahoo through a session-based path and **works from
   this box**: real equity (`AAPL`, `SOFI`) and index-futures (`MNQ`, `MES`, `NQ`,
   `ES`) data was fetched, stored and backtested successfully, including float and
   extended-hours bars. The raw `stooq.com` CSV endpoint and Yahoo's REST endpoint
   remain blocked, so `stooq` is left in place for other egresses.
   Caveat: `yfinance` is unofficial — no SLA, terms ambiguous, not for
   redistribution; intraday history is short (1m ≈ 7 days, 5m ≈ 60 days).
2. **No point-in-time universe is *loaded* by default.** Results are
   survivorship-biased until a membership file is supplied. The platform states
   this plainly (`Universe.coverage_note()`) and now provides the loading path
   (`pal.cli universe --csv`). Supplying a genuine point-in-time membership list
   is a **data** task, not a code task; the code no longer blocks it.
3. **~~`scipy` is not installed.~~ RESOLVED (2026-11-07).** `scipy` is now a
   listed (optional) dependency. When present, p-values use the exact Student-t
   tail and normal CDF/PPF are exact; without it the platform falls back to its
   own approximations. `scripts/verify_platform.py` reports the live backend, so
   a result is never silently labelled exact when it is not.
4. **The exchange calendar is small and bounded** (`pal/data/calendar.py`). It is
   not a licensed trading calendar.
5. **Float is not point-in-time.** `yfinance` returns the current float only.
6. **Futures prices are a continuous front-month series, not roll-stitched.**
   The adapter records the roll schedule but does not apply it, so small
   discontinuities remain at each roll. Contract specs are the standard CME
   values recorded in code, not a live exchange rulebook.

## Explicitly out of scope (by directive)

- Live order routing. It does not exist and must not be added.
- Paid data subscriptions or paid services without approval.

## Next steps

1. Fetch genuine data with the `yfinance` adapter (free, no key) and re-run the
   campaigns to replace synthetic results with real ones:
   `python -m pal.cli fetch --adapter yfinance --symbol MNQ --interval 5m ...`
2. Load a point-in-time universe to remove survivorship bias:
   `python -m pal.cli universe --csv membership.csv` (then re-run campaigns).
3. ~~If desired, install `scipy` for exact multiple-testing statistics.~~ Done;
   `scipy` is listed in `requirements.txt`.
4. Add a second GitHub collaborator so the review gate on PRs is enforceable.
5. **Consolidate the default branch.** The repository currently has two branches
   with identical content, `Main` (the default) and `main`. Branch names are
   case-sensitive, so CI and docs can drift between them. Pick one (lowercase
   `main` matches every doc and the workflow) and delete the other. The workflow
   now lists both so CI runs either way in the meantime.
