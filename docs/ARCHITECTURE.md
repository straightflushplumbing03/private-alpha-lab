# Architecture

Private Alpha Lab is a Python package (`pal`) with one subpackage per module.
The web dashboard and the command-line interface both call the same
`ResearchService`, so the two entry points cannot drift apart.

```
pal/
  config.py            environment-driven settings + live-trading guard
  logging_setup.py     structured logging to file and stderr
  cli.py               command-line entry point

  db/                  SQLite storage, schema, backups, event log
  security/            password hashing, sessions, lockout

  data/                market-data adapters + provenance + quality checks
                       identity: security_master (CIK), ingest (manifest),
                       coverage (capability report), intraday (session plan),
                       edgar_universe, continuous (roll-aware futures)
  catalyst/            filing, headline, and halt catalyst detection
                       (reuses the EDGAR client; sources are injectable)
  features/            feature library (registered, testable)

  strategies/          strategy spec, built-in library, versioned registry
  backtest/            costs, engine, metrics, validation (splits, DSR)
  discovery/           campaign engine + pattern discovery
  experiments/         experiment/trade persistence
  paper/               paper-trading simulator
  ranking/             multi-measure scoring
  scanner/             US equities screen (research only; no orders)

  api/                 ResearchService, DashboardService, Flask app
  web/                 dashboard HTML/CSS/JS
```

## Data flow

```
        adapter (synthetic | stooq | csv)
                  │  MarketData + Provenance + quality report
                  ▼
        MarketDataService ──stores──▶ datasets table (SQLite)
                  │
                  ▼
            features.compute(frame, names) ──▶ feature frame
                  │
                  ▼
   DiscoveryEngine.run_experiment(spec, frame, split, cost)
        │            │                │
        │            │                └── metrics (win rate, PF, expectancy,
        │            │                     max DD, trade count, bootstrap CI)
        │            ├── validation (chronological split, walk-forward,
        │            │   Bonferroni, deflated Sharpe ratio)
        │            ▼
        ExperimentStore ──▶ experiments + experiment_trades tables
                  │
                  ├──▶ ranking.score_experiment ──▶ /api/ranking
                  └──▶ DashboardService ──▶ /api/dashboard
```

## Key design decisions

- **One service layer.** `ResearchService` owns the "what the platform does"
  logic. The CLI and the HTTP API are thin wrappers. There is a single place to
  audit behaviour.
- **Provenance is mandatory.** Every dataset carries source, coverage,
  completeness, license and limitations. A synthetic dataset says so loudly in
  its `limitations` field; the dashboard shows that text.
- **Strategy versions are immutable.** The registry stores each distinct
  configuration once and assigns a version number. An experiment records the
  exact version it ran, so results are reproducible.
- **Nothing is deleted.** No-trade and losing experiments are stored and shown.
- **Live trading is impossible by construction.** There is no broker SDK, no
  order router and no configuration switch. `config.assert_research_only()`
  aborts startup if a broker SDK ever appears.

- **SQLite + stdlib.** The only third-party runtime dependencies are numpy,
  pandas, Flask and requests. Storage is a single SQLite file with WAL mode.

## Storage schema (SQLite)

| Table | Purpose |
|---|---|
| `datasets` | one row per stored dataset, with provenance columns |
| `bars` | OHLCV rows keyed by dataset |
| `strategy_versions` | immutable strategy configurations |
| `experiments` | one row per backtest, with metrics/OOS/deflated JSON |
| `experiment_trades` | individual trades tagged train/validation/test |
| `paper_runs`, `paper_orders`, `paper_positions`, `paper_equity` | paper trading |
| `users`, `sessions` | accounts and hashed session tokens |
| `event_log` | audit trail of security and lifecycle events |
