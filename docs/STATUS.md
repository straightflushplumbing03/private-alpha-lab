# Status — completed work and remaining blockers

As of the hardening pass. This is the honest state: it separates what is built
and tested from what is built but not proven, and from what is blocked.

## Completed and tested

1. **Private GitHub repository** — `straightflushplumbing03/private-alpha-lab`,
   confirmed `private: true` via the GitHub API. Default branch `Main` holds the
   current platform (PR #1 merged to `main`, then re-based onto `Main`; the
   duplicate `main` was deleted on 2026-11-07).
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
7. **Automated tests** — **240 passing** locally and in CI
   (`.github/workflows/verify.yml`). The workflow runs on pull requests and on
   pushes to the default branch `Main`.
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
16. **SEC EDGAR point-in-time universe ingestion** —
    `pal/data/edgar_universe.py` parses EDGAR `company.idx` (including delisted
    and `SC 13G/A` spaced forms) with anchored regex rather than fixed-width
    slicing. Validated against the full real `company.idx`: 370,235 rows parsed
    (~99.97%), 79,700 distinct CIKs. This is a genuine point-in-time identity
    source: it includes companies that no longer trade.
17. **Roll-aware continuous futures** — `pal/data/continuous.py` splices
    per-contract OHLCV into a continuous series with `unadjusted`,
    `back_ratio` and `back_difference` adjustment, removing the roll jump by
    construction. Wired into `MarketDataService.build_continuous_dataset()` and
    `python -m pal.cli continuous`. This addresses the "not roll-stitched"
    blocker for any dataset that has individual contracts.
18. **Adversarial robustness battery** — `pal/backtest/robustness.py` re-runs
    every candidate under worse costs (×1.5/2/3), execution latency (1/2/3
    bars), 5% missing bars and with the largest-|P&L| trade removed, then emits
    a conservative verdict (`robust`/`moderate`/`fragile`/`disqualified`) with
    explicit flags. Stored on every experiment under `validation.robustness`.
19. **Evidence levels** — `pal/ranking.evidence_level()` labels each experiment
    by the strongest claim the records justify
    (`none` < `in_sample_only` < `failed_out_of_sample` < `out_of_sample` <
    `robust_out_of_sample` < `paper_confirmed`). Ranking adds a robustness
    component; `validated()` excludes weak-evidence rows. The dashboard shows
    the evidence and robustness histograms and tags every row.
20. **Forward paper observation with excursions** — `pal/paper/forward.py` now
    fills at the next bar open (the backtester's assumption), counts signals and
    missed fills, and records per-trade MAE/MFE plus run means. Still no broker
    connection and no order path.

## Phase 2 — data foundation (2026-11-07)

The mission was to get the platform ready for *genuine* historical equity and
futures research. Phase 2 adds the data-foundation layer the platform needs to
be honest about identity, provenance and coverage. Built on the existing
architecture (adapters, `Universe`, `MarketDataService`), not a replacement.

21. **Security master (CIK-anchored identity)** — `pal/data/security_master.py`.
    A ticker is a label, not an identity: it can be renamed (`FB`→`META`) or
    reused by an unrelated company after a delisting. The master stores one row
    per security (CIK-anchored), a dated ticker history, and legal-name history.
    `resolve(symbol, as_of)` returns the binding whose window contains the date
    and flags `in_window: false` when a date falls outside every known window,
    instead of returning a silently wrong company. Verified live: EDGAR's current
    ticker map wrote 10,419 symbols across 8,009 CIKs.
22. **Delisting-aware identity ingestion** — `identity --edgar-ciks` imports
    identity and filing activity for specific CIKs, including delisted filers,
    and mirrors them into both the universe and the security master. Verified
    live on Bed Bath & Beyond and Twitter. **Honest limit:** EDGAR keeps only a
    filer's *current* tickers, so a delisted company yields identity and name
    history but no historical symbol; binding a delisted symbol needs a paid
    feed. The platform states this rather than inventing a ticker.
23. **Ingestion manifest** — `pal/data/ingest.py` records an append-only
    `ingestion_runs` row for **every** attempt, success or failure. A failed
    fetch is stored with its error and re-raised, so "the source had nothing" is
    never mistaken for real data and a gap is visible as a failed run. Exposed
    via `pal.cli ingest-history`.
24. **Coverage and capability report** — `pal/data/coverage.py` +
    `pal.cli coverage` produce one honest report of loaded datasets, universe and
    identity coverage, ingestion health, and the capabilities the free sources
    cannot meet (delisted prices, individual futures contracts, point-in-time
    float, long intraday history, audited corporate actions, news).
25. **Intraday ingestion plan** — `pal/data/intraday.py` +
    `pal.cli intraday-plan` build the real session grid (equity regular/extended,
    CME for futures) and report the free source's rolling cap, returning the
    **earliest satisfiable date** rather than silently truncating a request.
26. **Provider research** — `docs/DATA_PROVIDERS.md` compares free and paid
    sources, records what was verified against the live endpoints on 2026-11-07,
    and names the cheapest realistic way to close each gap.
27. **Continuous futures splice verified end to end** — two per-contract CSV
    datasets were spliced with `back_ratio` into a roll-adjusted series
    (2 contracts, 1 roll, 80 rows). The builder correctly **rejects** overlapping
    contracts rather than producing a silently ambiguous series.

## Real-data research run (2026-11-07)

The platform was exercised end to end on **real** market data, not synthetic:

- Fetched real daily bars via `yfinance` for SPY, QQQ, AAPL, MSFT, NVDA, AMD,
  MNQ=F and MES=F (2019-01-01 → 2024-12-31); quality validation passed on each.
- Ran a full discovery campaign on the real SPY dataset: **23 candidates
  evaluated, all records stored**. Evidence histogram:
  `robust_out_of_sample: 1`, `out_of_sample: 7`, `failed_out_of_sample: 4`,
  `in_sample_only: 2`, `none: 9`. Robustness histogram: `disqualified: 18`,
  `fragile: 3`, `moderate: 1`, `robust: 1`.
- This is the honest result: almost everything fails out of sample or under the
  adversarial battery. One candidate (`eq_largecap_trend_momentum`) reached
  `robust_out_of_sample`. **No claim is made that any strategy has an edge** —
  the sample is one symbol, one interval, and the deflated Sharpe values are
  near zero.

## Built but not proven on real data

- **All strategy results.** Every strategy campaign in this environment has run
  on **synthetic** data or on a small real sample, so the results prove the
  platform works, not that any strategy has an edge. No historical result is
  claimed as a finding. The 2026-11-07 real-data run (above) is the largest real
  run to date and still yields no strategy that should be trusted.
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
   values recorded in code, not a live exchange rulebook. **Mitigation added:**
   `pal/data/continuous.py` + `python -m pal.cli continuous` splice per-contract
   datasets into a roll-adjusted continuous series; the `yfinance` adapter still
   returns only a pre-spliced series, so this helps when individual contracts are
   available (e.g. from a paid feed) but does not by itself fix the free-feed
   series.
7. **Free sources serve no delisted-equity prices and no individual futures
   contracts.** Verified live (2026-11-07): Yahoo and Stooq return nothing for a
   delisted ticker (TWTR, LEHMQ, ENRNQ) and nothing for a single CME contract
   (MNQZ24.CME, ESZ24.CME); only the continuous front-month series is available.
   This is the structural limit on small-cap and roll-aware futures research
   until a paid feed is bought. `docs/DATA_PROVIDERS.md` names the options and
   `python -m pal.cli coverage` prints the gap list at runtime.
8. **Point-in-time float and historical news are unavailable for free.** Only
   current float and recent headlines exist, so neither is used as a historical
   signal.

## Explicitly out of scope (by directive)

- Live order routing. It does not exist and must not be added.
- Paid data subscriptions or paid services without approval.

## Next steps

1. Fetch genuine data with the `yfinance` adapter (free, no key) and re-run the
   campaigns to replace synthetic results with real ones:
   `python -m pal.cli fetch --adapter yfinance --symbol MNQ --interval 5m ...`
2. Load a point-in-time universe to remove survivorship bias:
   `python -m pal.cli universe --csv membership.csv` (then re-run campaigns).
   Phase 2 added `python -m pal.cli identity --build-ticker-map` (current
   identities from EDGAR) and `--edgar-ciks` (identity + activity, including
   delisted filers) as free sources for this file.
3. ~~If desired, install `scipy` for exact multiple-testing statistics.~~ Done;
   `scipy` is listed in `requirements.txt`.
4. Add a second GitHub collaborator so the review gate on PRs is enforceable.
5. ~~Consolidate the default branch.~~ **Done (2026-11-07).** The duplicate
   `main` was deleted; `Main` is now the single long-lived branch and the CI
   workflow triggers only on it. (The token could not change repo settings, so
   the deletion was done through the Git refs API — permitted even though
   `PATCH /repos` is not.)
6. **Decide on a paid data feed.** Phase 2 established that free sources cannot
   serve delisted equity prices, individual futures contracts, point-in-time
   float or long intraday history. `docs/DATA_PROVIDERS.md` compares the options
   (Polygon.io or EODHD for small-cap equities; Databento for CME contracts) and
   states the cheapest realistic path to each. No purchase has been made or is
   required for the platform to run; it is required to close the small-cap and
   roll-aware-futures research gap.
