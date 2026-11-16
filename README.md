# Private Alpha Lab

A private quantitative trading **research** platform for US equities and futures.
It discovers candidate strategies, backtests them with realistic costs, validates
them out of sample, discovers statistical patterns, ranks them on multiple
measures, and **paper-trades** the survivors.

> **Research only. No live trading.**
> There is no broker connection and no order-routing code anywhere in this
> repository. The paper-trading module simulates fills against recorded data.
> Nothing here is investment advice and no historical result is guaranteed.

---

## What is built

| Module | Status | Location |
|---|---|---|
| 1. Research dashboard (web UI + JSON API) | working | `pal/api/`, `pal/web/` |
| 2. Market data adapters + provenance | working | `pal/data/` |
| 3. Strategy discovery engine | working | `pal/discovery/`, `pal/strategies/` |
| 4. Backtesting + costs + validation | working | `pal/backtest/` |
| 5. Pattern discovery + experiment store | working | `pal/discovery/patterns.py`, `pal/experiments/` |
| 6. Paper trading simulator | working | `pal/paper/` |
| 7. Strategy ranking | working | `pal/ranking/` |
| 8. Security, auth, backups, logging | working | `pal/security/`, `pal/db/`, `pal/logging_setup.py` |
| 9. US equities scanner | working | `pal/scanner/` |
| 10. LDMS master strategy (3 families, scoring, risk, journal) | working | `pal/ldms/` (see [`docs/LDMS.md`](docs/LDMS.md)) |
| 11. PAL Quantum edge discovery, FDR/DSR, forward paper window | working | `pal/quantum/` (see [`docs/PAL_QUANTUM.md`](docs/PAL_QUANTUM.md)) |

Every experiment is stored, including ones that produced no trades or lost
money. Nothing is deleted, and in-sample results are never presented as
out-of-sample results.

---

## Quick start

Requires Python 3.11+.

```bash
git clone https://github.com/straightflushplumbing03/private-alpha-lab.git
cd private-alpha-lab
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Initialize the database (default location ./var/pal.sqlite3)
python -m pal.cli init

# 2. Create a researcher account (there is no public sign-up)
python -m pal.cli create-user --email you@example.com

# 3. Load demo data so the dashboard is not empty
python -m pal.cli seed

# 4. Run a discovery campaign against dataset 1
python -m pal.cli campaign --dataset 1

# 5. Start the dashboard, the scanner, or a paper-trading replay
./scripts/start.sh dashboard   # http://127.0.0.1:12000
./scripts/start.sh scan        # New York session clock, then a research scan
./scripts/start.sh paper       # one simulated replay; no live orders
./scripts/start.sh check       # scan, paper, and a dashboard health check
```

`python -m pal.cli serve`, `scan`, and `paper` are the same commands the
script calls. `python -m pal.cli session` prints whether the cash market is
in premarket (04:00–09:30 America/New_York), the regular session (09:30 until
the close), or closed. `python -m pal.cli sources` names any unset optional
data credentials and does not print secret values. No brokerage key is
required.

Run the tests:

```bash
python -m pytest tests/ -q          # 425 passed, 1 skipped (live catalyst)
python scripts/smoke_test.py        # end-to-end sanity check
python scripts/verify_platform.py   # safety invariants + HTTP headers
```

---

## Command-line reference

```
python -m pal.cli init                      # create the database
python -m pal.cli create-user --email E      # create an account (prompts for password)
python -m pal.cli fetch --adapter A --symbol S --interval I --start D --end D
#   free adapters: synthetic | csv | stooq | yfinance | alpaca (IEX, key off by default)
#   yfinance extras: --float --premarket --benchmark SPY
python -m pal.cli campaign --dataset N       # run all strategies + generated combinations
python -m pal.cli experiment --dataset N --strategy KEY
python -m pal.cli patterns --dataset N       # single-feature vs combination search
python -m pal.cli paper --dataset N --strategy KEY     # historical replay
python -m pal.cli forward --dataset N --strategy KEY   # forward observation (hypothetical)
python -m pal.cli history                    # experiment counts + full search history
python -m pal.cli invalidate --run-id R --reason "..." # invalidate (keeps the record)
python -m pal.cli budget                     # provider spend and caps
python -m pal.cli rank                       # rank all stored experiments
python -m pal.cli session                   # premarket / regular / closed, New York
python -m pal.cli sources                   # which optional data credentials are unset
python -m pal.cli scan                       # rank stored equities (no orders)
python -m pal.cli scan --as-of now           # align the scan to the current clock
python -m pal.cli scan --save                # append the run to scan history
python -m pal.cli scan --preset equity-smallcap  # strict: missing float/premarket is not a match
python -m pal.cli scan-history               # list saved scans
python -m pal.cli futures --root MNQ --start 2024-01-01 --end 2024-12-31  # contract specs + rolls
python -m pal.cli lookahead --dataset N      # audit features for look-ahead leakage
python -m pal.cli universe --csv file.csv    # load point-in-time universe membership
python -m pal.cli universe --as-of 2024-06-01  # who is a member on a date
python -m pal.cli continuous --name MNQ_cont --contract 1:MNQH24 --contract 2:MNQM24  # roll-adjusted series
python -m pal.cli identity --build-ticker-map --as-of 2026-01-01  # security master from EDGAR
python -m pal.cli identity --resolve AAPL --as-of 2024-06-01       # which company held a symbol
python -m pal.cli identity --cik 320193                            # symbol + name history
python -m pal.cli catalysts --ticker ABCD --start 2024-03-01 --end 2024-04-01
python -m pal.cli coverage --text                                  # loaded data + unmet capabilities
python -m pal.cli ingest-history                                   # ingestion manifest (incl. failures)
python -m pal.cli intraday-plan --symbol AAPL --interval 5m --start 2024-01-01 --end 2024-02-01
python -m pal.cli ldms --variants            # LDMS families: liquidity sweep, continuation, compression
python -m pal.cli ldms --dataset N --map     # live liquidity map (sweeps, FVGs, order blocks)
python -m pal.cli ldms --dataset N --environment  # market-regime classification + family selection
python -m pal.cli ldms --dataset N --score   # 100-point setup score with per-component reasons
python -m pal.cli ldms --dataset N --run     # run LDMS families through the discovery engine
python -m pal.cli ldms --dataset N --run --ablations  # with/without each component
python -m pal.cli ldms --dataset N --journal # record every setup (taken and skipped)
python -m pal.cli backup --keep 10           # snapshot + integrity verification
python -m pal.cli verify                     # platform readiness report
python -m pal.cli seed                       # load demo datasets
python -m pal.cli serve                      # run the dashboard
```

## Research universes

**Equities (small-cap momentum / reversal):** price $0.50–$5, float under
25M, relative volume ≥ 2x, premarket volume ≥ 1M, news catalysts, tight
spreads. Larger-cap stocks are also researched for alternative setups.

**Futures:** MNQ, MES, NQ, ES — intraday and swing opportunities studied
separately.

These are **screening criteria**, not proven edges. The platform is built to
test hypotheses like these honestly, not to assume they work.

Backtests are survivorship-biased unless a point-in-time universe is loaded.
Load a membership CSV (columns `symbol,effective_from[,effective_to,reason]`)
with `python -m pal.cli universe --csv file.csv`; the platform then restricts
universes to the members as of each date and drops delisted or renamed symbols at
the right time.

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how the modules fit together
- [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md) — experiment methodology and the fields recorded
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — running, configuring and operating the platform
- [`docs/SECURITY.md`](docs/SECURITY.md) — security model and the no-live-trading guarantee
- [`docs/DATA.md`](docs/DATA.md) — data sources, provenance and licensing limits
- [`docs/DATA_PROVIDERS.md`](docs/DATA_PROVIDERS.md) — free vs paid providers, verified live, and the capability gaps
- [`docs/HARDENING.md`](docs/HARDENING.md) — hardening pass: what changed, what is verified, what is not
- [`docs/CAPABILITY_MAP.md`](docs/CAPABILITY_MAP.md) — every requested capability mapped to code and evidence
- [`docs/STATUS.md`](docs/STATUS.md) — completed work and remaining blockers
- [`docs/CURRENT_STATUS.md`](docs/CURRENT_STATUS.md) — 2026-11-13 audit: verified GitHub, application and data state
- [`docs/REMAINING_WORK.md`](docs/REMAINING_WORK.md) — every unfinished feature, classified
- [`docs/DATA_REQUIREMENTS.md`](docs/DATA_REQUIREMENTS.md) — per-capability data needs, gaps and cheapest sources
- [`docs/NEXT_PHASE_ROADMAP.md`](docs/NEXT_PHASE_ROADMAP.md) — the next development milestone, in priority order
- [`docs/LDMS.md`](docs/LDMS.md) — the Liquidity-to-Displacement Master Strategy module

## Configuration

All settings come from environment variables (see `.env.example`). Safe
defaults apply when unset: authentication **on**, live trading **off**, the
server bound to `127.0.0.1`, data under `./var/`. No secret is ever committed.

## License

Private and proprietary. Not for redistribution.
