"""SQLite storage layer.

A single-file SQLite database keeps the platform dependency-free and portable.
Connections are opened per operation (SQLite is not thread-safe across
connections by default) with WAL enabled for concurrent readers.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable, Sequence


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'researcher',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    disabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS login_attempts (
    email TEXT NOT NULL,
    attempted_at REAL NOT NULL,
    success INTEGER NOT NULL DEFAULT 0
);

-- Dataset provenance: every dataset records where it came from, its coverage,
-- and its licensing limitations. We never present partial data as complete.
CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL,
    asset_class TEXT NOT NULL,
    source TEXT NOT NULL,
    provider TEXT,
    adapter_version TEXT,
    source_timestamp TEXT,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    retrieved_at TEXT,
    coverage_start TEXT,
    coverage_end TEXT,
    requested_start TEXT,
    requested_end TEXT,
    interval TEXT,
    session TEXT,
    exchange_tz TEXT,
    row_count INTEGER NOT NULL DEFAULT 0,
    missing_bars INTEGER NOT NULL DEFAULT 0,
    completeness REAL NOT NULL DEFAULT 0.0,
    quality_json TEXT,
    license TEXT,
    limitations TEXT,
    warnings TEXT,
    corporate_action TEXT,
    raw_hash TEXT,
    normalized_hash TEXT,
    version TEXT NOT NULL DEFAULT '1',
    content_hash TEXT
);


-- Append-only history of dataset provenance. ``datasets`` holds the current
-- row per name; this table keeps every prior provenance snapshot so re-fetching
-- a dataset name never destroys the earlier record of what was downloaded.
CREATE TABLE IF NOT EXISTS dataset_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id INTEGER NOT NULL REFERENCES datasets(id),
    version TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    content_hash TEXT,
    archived_at TEXT NOT NULL DEFAULT (datetime('now'))
);


CREATE TABLE IF NOT EXISTS bars (
    dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    vwap REAL, transactions INTEGER,
    benchmark_close REAL, sector_close REAL, float REAL, premarket_volume REAL,
    PRIMARY KEY (dataset_id, ts)
);


CREATE TABLE IF NOT EXISTS strategy_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    family TEXT,
    config_json TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (strategy_key, version)
);

-- One row per backtest. Failed and inconclusive experiments are preserved.
-- This table is append-only (enforced by triggers below): rows are never
-- deleted and their identity/metric columns can never be rewritten. Only the
-- lifecycle columns (status, termination_reason, completed_at) may advance.
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL UNIQUE,
    strategy_key TEXT NOT NULL,
    strategy_version INTEGER NOT NULL,
    dataset_id INTEGER REFERENCES datasets(id),
    params_json TEXT NOT NULL,
    split_json TEXT NOT NULL,
    costs_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    oos_metrics_json TEXT,
    fold_metrics_json TEXT,
    deflated_json TEXT,
    validation_json TEXT,
    execution_json TEXT,
    status TEXT NOT NULL DEFAULT 'completed',
    termination_reason TEXT,
    notes TEXT,
    code_version TEXT,
    software_version TEXT,
    git_commit TEXT,
    data_provider TEXT,
    dataset_hash TEXT,
    param_hash TEXT,
    started_at TEXT,
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Append-only lifecycle event stream for experiments (status transitions,
-- invalidation reasons, termination). Never updated or deleted.
CREATE TABLE IF NOT EXISTS experiment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER NOT NULL REFERENCES experiments(id),
    event TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Provider usage ledger for the strict data budget. Every outbound provider
-- call is recorded so usage and estimated cost are visible and can be capped.
CREATE TABLE IF NOT EXISTS provider_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    endpoint TEXT,
    requests INTEGER NOT NULL DEFAULT 0,
    rows_returned INTEGER NOT NULL DEFAULT 0,
    credits_used REAL NOT NULL DEFAULT 0.0,
    estimated_cost REAL NOT NULL DEFAULT 0.0,
    note TEXT
);

-- Forward paper observation runs are kept distinct from historical replay.
CREATE TABLE IF NOT EXISTS forward_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL UNIQUE,
    strategy_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    feed TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    observation_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);


CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    segment TEXT NOT NULL,
    symbol TEXT NOT NULL,
    entry_ts TEXT NOT NULL,
    exit_ts TEXT NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL NOT NULL,
    quantity REAL NOT NULL,
    direction INTEGER NOT NULL,
    gross_pnl REAL NOT NULL,
    net_pnl REAL NOT NULL,
    cost REAL NOT NULL,
    return_pct REAL NOT NULL,
    bars_held INTEGER,
    exit_reason TEXT
);

-- Paper trading. Simulated only; there is no broker connection.
CREATE TABLE IF NOT EXISTS paper_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL UNIQUE,
    strategy_key TEXT NOT NULL,
    strategy_version INTEGER NOT NULL,
    dataset_id INTEGER REFERENCES datasets(id),
    starting_equity REAL NOT NULL,
    equity_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'running',
    execution_json TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS paper_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_run_id INTEGER NOT NULL REFERENCES paper_runs(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    signal_ts TEXT NOT NULL,
    fill_ts TEXT,
    signal_price REAL,
    fill_price REAL,
    slippage REAL,
    commission REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    reason TEXT
);

CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    level TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT
);

-- One row per saved scanner run. Research record only: nothing here is an
-- order. Rows are append-only (see TRIGGERS).
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id TEXT NOT NULL UNIQUE,
    scanned_at TEXT NOT NULL,
    as_of TEXT,
    preset TEXT,
    status TEXT NOT NULL,
    strict_missing INTEGER NOT NULL DEFAULT 0,
    n_symbols INTEGER NOT NULL,
    n_eligible INTEGER NOT NULL,
    n_degraded INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    universe_note TEXT,
    git_commit TEXT,
    software_version TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Per-symbol outcome of a saved scan. Append-only with the parent run.
CREATE TABLE IF NOT EXISTS scan_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    rank INTEGER,
    eligible INTEGER NOT NULL,
    degraded INTEGER NOT NULL,
    score REAL NOT NULL,
    missing_inputs_json TEXT NOT NULL,
    blockers_json TEXT NOT NULL,
    checks_json TEXT NOT NULL,
    dataset_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_scan_results_scan ON scan_results (scan_id);

-- LDMS signal journal. Append-only record of every LDMS setup the detectors
-- produced, whether or not a trade was taken, so "no trade" decisions and
-- skipped setups are preserved as research evidence rather than discarded.
CREATE TABLE IF NOT EXISTS ldms_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    dataset_id INTEGER REFERENCES datasets(id),
    symbol TEXT,
    strategy_key TEXT,
    family TEXT,
    direction INTEGER,
    environment TEXT,
    score REAL,
    classification TEXT,
    decision TEXT,
    entry_price REAL,
    stop_price REAL,
    target_price REAL,
    planned_rr REAL,
    detail_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Point-in-time universe membership. A symbol is a member as of a date when
-- effective_from <= date <= effective_to (or effective_to is null). Delisted
-- and renamed symbols drop out at the right time, so the universe is not
-- survivorship-biased.
CREATE TABLE IF NOT EXISTS universe_membership (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    reason TEXT NOT NULL DEFAULT 'listed',
    source TEXT,
    cik INTEGER,
    exchange TEXT,
    entity_name TEXT,
    security_type TEXT
);

-- Security master: one row per distinct security identity. CIK-anchored where
-- known, because a ticker is a label that changes and gets reused while the
-- CIK is the regulator's stable identifier for the issuing company.
CREATE TABLE IF NOT EXISTS securities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik INTEGER,
    entity_name TEXT,
    security_type TEXT NOT NULL DEFAULT 'equity',
    exchange TEXT,
    first_seen TEXT,
    last_seen TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    source TEXT,
    UNIQUE (cik)
);

-- Historical ticker mapping. A symbol belongs to a security over
-- [effective_from, effective_to]. Ticker changes, reuse and delistings are
-- separate rows, so a backtest can resolve the correct symbol as of a date and
-- can see that a symbol once belonged to a different company.
CREATE TABLE IF NOT EXISTS security_symbols (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    security_id INTEGER NOT NULL REFERENCES securities(id),
    symbol TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    exchange TEXT,
    source TEXT,
    UNIQUE (security_id, symbol, effective_from)
);
CREATE INDEX IF NOT EXISTS idx_security_symbols_symbol ON security_symbols (symbol);

-- Legal-name history for a security. EDGAR exposes former names with effective
-- dates; recording them lets a report show that "the company called X" is the
-- same CIK as today's "Y", without inventing a ticker for the old name.
CREATE TABLE IF NOT EXISTS security_names (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    security_id INTEGER NOT NULL REFERENCES securities(id),
    name TEXT NOT NULL,
    effective_from TEXT,
    effective_to TEXT,
    source TEXT,
    UNIQUE (security_id, name, effective_from)
);

-- Ingestion manifest. One row per ingestion attempt, success or failure.
-- Failed attempts are kept so missing data is visible rather than silent.
CREATE TABLE IF NOT EXISTS ingestion_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    source TEXT NOT NULL,
    operation TEXT NOT NULL,
    request_json TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    rows_written INTEGER NOT NULL DEFAULT 0,
    dataset_id INTEGER,
    checksum TEXT,
    coverage_start TEXT,
    coverage_end TEXT,
    error TEXT,
    notes TEXT
);

-- Corporate actions (splits, dividends). The schema is present so a licensed
-- or exchange feed can populate it; the free feeds used here do not expose
-- reliable history, so the platform records the gap instead of inventing
-- adjustments. A dataset's ``corporate_action`` provenance field states whether
-- prices are adjusted and by whom.
CREATE TABLE IF NOT EXISTS corporate_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    action_date TEXT NOT NULL,
    action_type TEXT NOT NULL,
    ratio REAL,
    amount REAL,
    source TEXT,
    note TEXT,
    UNIQUE (symbol, action_date, action_type)
);

-- PAL Quantum / Edge Discovery. Every generated hypothesis that is attempted
-- is stored, including skips, so the trial count used for FDR and deflated
-- Sharpe is the count that was actually tested.
CREATE TABLE IF NOT EXISTS quantum_searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    search_id TEXT NOT NULL UNIQUE,
    dataset_id INTEGER,
    symbol TEXT,
    interval TEXT,
    source TEXT,
    n_definitions INTEGER,
    n_tested INTEGER,
    n_skipped INTEGER,
    n_selected INTEGER,
    fdr_alpha REAL,
    permutations INTEGER,
    shuffled_fdr_passes REAL,
    data_report_json TEXT,
    top_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS quantum_trials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    search_id TEXT NOT NULL,
    hypothesis_key TEXT NOT NULL,
    expression TEXT NOT NULL,
    side TEXT NOT NULL,
    horizon TEXT NOT NULL,
    horizon_bars INTEGER,
    status TEXT NOT NULL,
    train_trades INTEGER,
    train_expectancy REAL,
    train_t REAL,
    p_value REAL,
    q_value REAL,
    bh_reject INTEGER,
    permutation_p REAL,
    dsr REAL,
    validation_trades INTEGER,
    validation_expectancy REAL,
    oos_trades INTEGER,
    oos_expectancy REAL,
    oos_profit_factor REAL,
    oos_win_rate REAL,
    oos_max_drawdown REAL,
    holdout_trades INTEGER,
    holdout_expectancy REAL,
    holdout_profit_factor REAL,
    holdout_win_rate REAL,
    holdout_max_drawdown REAL,
    walk_forward_fraction REAL,
    selected INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    n_trials INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS quantum_lifecycle (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_key TEXT NOT NULL,
    program_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    dataset_id INTEGER,
    run_id TEXT,
    state TEXT NOT NULL,
    forward_after_ts TEXT,
    trading_days_elapsed INTEGER NOT NULL DEFAULT 0,
    window_min_days INTEGER NOT NULL DEFAULT 60,
    window_target_days INTEGER NOT NULL DEFAULT 90,
    research_validated INTEGER NOT NULL DEFAULT 0,
    backtest_expectancy REAL,
    backtest_win_rate REAL,
    backtest_profit_factor REAL,
    backtest_max_drawdown REAL,
    forward_trades INTEGER NOT NULL DEFAULT 0,
    forward_expectancy REAL,
    forward_win_rate REAL,
    forward_profit_factor REAL,
    forward_pnl REAL,
    forward_max_drawdown REAL,
    decay_reason TEXT,
    reasons_json TEXT,
    notes TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS quantum_schedule_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    summary_json TEXT
);
"""


# Triggers are created after migrations so column references always resolve.
# They enforce append-only audit behaviour at the database level.
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS experiments_no_delete
BEFORE DELETE ON experiments
BEGIN
    SELECT RAISE(ABORT, 'experiments are append-only and cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS experiments_no_identity_update
BEFORE UPDATE ON experiments
WHEN OLD.run_id IS NOT NEW.run_id
  OR OLD.strategy_key IS NOT NEW.strategy_key
  OR OLD.strategy_version IS NOT NEW.strategy_version
  OR OLD.dataset_id IS NOT NEW.dataset_id
  OR OLD.params_json IS NOT NEW.params_json
  OR OLD.split_json IS NOT NEW.split_json
  OR OLD.costs_json IS NOT NEW.costs_json
  OR OLD.metrics_json IS NOT NEW.metrics_json
  OR OLD.dataset_hash IS NOT NEW.dataset_hash
  OR OLD.param_hash IS NOT NEW.param_hash
  OR OLD.git_commit IS NOT NEW.git_commit
  OR OLD.created_at IS NOT NEW.created_at
BEGIN
    SELECT RAISE(ABORT, 'experiment identity and metric columns are immutable');
END;

CREATE TRIGGER IF NOT EXISTS experiment_events_no_update
BEFORE UPDATE ON experiment_events
BEGIN
    SELECT RAISE(ABORT, 'experiment_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS experiment_events_no_delete
BEFORE DELETE ON experiment_events
BEGIN
    SELECT RAISE(ABORT, 'experiment_events is append-only');
END;

-- The audit trail is append-only at the database level, not only in code.
-- Experiment results (trades), the provider spending ledger, the security event
-- log and forward observations can never be deleted or rewritten.

CREATE TRIGGER IF NOT EXISTS trades_no_delete
BEFORE DELETE ON trades
BEGIN
    SELECT RAISE(ABORT, 'trades are an append-only research record and cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS trades_no_update
BEFORE UPDATE ON trades
BEGIN
    SELECT RAISE(ABORT, 'trades are an append-only research record and cannot be modified');
END;

CREATE TRIGGER IF NOT EXISTS provider_usage_no_delete
BEFORE DELETE ON provider_usage
BEGIN
    SELECT RAISE(ABORT, 'the provider usage ledger is append-only');
END;

CREATE TRIGGER IF NOT EXISTS provider_usage_no_update
BEFORE UPDATE ON provider_usage
BEGIN
    SELECT RAISE(ABORT, 'the provider usage ledger is append-only');
END;

CREATE TRIGGER IF NOT EXISTS event_log_no_delete
BEFORE DELETE ON event_log
BEGIN
    SELECT RAISE(ABORT, 'the security event log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS event_log_no_update
BEFORE UPDATE ON event_log
BEGIN
    SELECT RAISE(ABORT, 'the security event log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS forward_observations_no_delete
BEFORE DELETE ON forward_observations
BEGIN
    SELECT RAISE(ABORT, 'forward observations are append-only');
END;

CREATE TRIGGER IF NOT EXISTS dataset_versions_no_delete
BEFORE DELETE ON dataset_versions
BEGIN
    SELECT RAISE(ABORT, 'dataset provenance history is append-only');
END;

CREATE TRIGGER IF NOT EXISTS dataset_versions_no_update
BEFORE UPDATE ON dataset_versions
BEGIN
    SELECT RAISE(ABORT, 'dataset provenance history is append-only');
END;

CREATE TRIGGER IF NOT EXISTS ldms_signals_no_delete
BEFORE DELETE ON ldms_signals
BEGIN
    SELECT RAISE(ABORT, 'the LDMS signal journal is append-only');
END;

CREATE TRIGGER IF NOT EXISTS ldms_signals_no_update
BEFORE UPDATE ON ldms_signals
BEGIN
    SELECT RAISE(ABORT, 'the LDMS signal journal is append-only');
END;

CREATE TRIGGER IF NOT EXISTS scans_no_delete
BEFORE DELETE ON scans
BEGIN
    SELECT RAISE(ABORT, 'scan history is append-only');
END;

CREATE TRIGGER IF NOT EXISTS scans_no_update
BEFORE UPDATE ON scans
BEGIN
    SELECT RAISE(ABORT, 'scan history is append-only');
END;

CREATE TRIGGER IF NOT EXISTS scan_results_no_delete
BEFORE DELETE ON scan_results
BEGIN
    SELECT RAISE(ABORT, 'scan results are append-only');
END;

CREATE TRIGGER IF NOT EXISTS scan_results_no_update
BEFORE UPDATE ON scan_results
BEGIN
    SELECT RAISE(ABORT, 'scan results are append-only');
END;
"""


# Additive migrations for databases created by an earlier schema version.
# Each entry adds a column to an existing table when it is absent. Adding a
# column never rewrites existing rows, so historical records are preserved.
_COLUMN_MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "experiments": [
        ("validation_json", "TEXT"),
        ("execution_json", "TEXT"),
        ("termination_reason", "TEXT"),
        ("software_version", "TEXT"),
        ("git_commit", "TEXT"),
        ("data_provider", "TEXT"),
        ("dataset_hash", "TEXT"),
        ("param_hash", "TEXT"),
        ("started_at", "TEXT"),
        ("completed_at", "TEXT"),
    ],
    "strategy_versions": [
        ("family", "TEXT"),
    ],
    "datasets": [
        ("provider", "TEXT"),
        ("adapter_version", "TEXT"),
        ("retrieved_at", "TEXT"),
        ("session", "TEXT"),
        ("exchange_tz", "TEXT"),
        ("requested_start", "TEXT"),
        ("requested_end", "TEXT"),
        ("quality_json", "TEXT"),
        ("raw_hash", "TEXT"),
        ("normalized_hash", "TEXT"),
        ("corporate_action", "TEXT"),
        ("warnings", "TEXT"),
        ("provenance_json", "TEXT"),
    ],
    # Point-in-time identity columns. ``reason`` already existed; these record
    # the security identifier (CIK), the exchange, the legal entity name and the
    # data source, so a membership row can be audited back to EDGAR or a vendor
    # file without a separate join.
    "universe_membership": [
        ("source", "TEXT"),
        ("cik", "INTEGER"),
        ("exchange", "TEXT"),
        ("entity_name", "TEXT"),
        ("security_type", "TEXT"),
    ],
}



class Database:
    """Thin wrapper around a SQLite file."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.executescript(TRIGGERS)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Add missing columns to tables created by an earlier schema version.

        Only additive changes are made, so historical rows are never rewritten
        or lost. Columns that already exist are skipped.
        """
        for table, columns in _COLUMN_MIGRATIONS.items():
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if not existing:
                continue
            for name, decl in columns:
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def execute(self, sql: str, params: Sequence = ()) -> None:
        with self.connect() as conn:
            conn.execute(sql, params)


    def executemany(self, sql: str, rows: Iterable[Sequence]) -> None:
        with self.connect() as conn:
            conn.executemany(sql, rows)

    def query(self, sql: str, params: Sequence = ()) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return list(conn.execute(sql, params))

    def query_one(self, sql: str, params: Sequence = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None
