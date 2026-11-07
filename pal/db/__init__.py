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
    source_timestamp TEXT,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    coverage_start TEXT,
    coverage_end TEXT,
    interval TEXT,
    row_count INTEGER NOT NULL DEFAULT 0,
    missing_bars INTEGER NOT NULL DEFAULT 0,
    completeness REAL NOT NULL DEFAULT 0.0,
    license TEXT,
    limitations TEXT,
    version TEXT NOT NULL DEFAULT '1',
    content_hash TEXT
);

CREATE TABLE IF NOT EXISTS bars (
    dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    vwap REAL, transactions INTEGER,
    PRIMARY KEY (dataset_id, ts)
);

CREATE TABLE IF NOT EXISTS strategy_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (strategy_key, version)
);

-- One row per backtest. Failed and inconclusive experiments are preserved.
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
    status TEXT NOT NULL DEFAULT 'completed',
    notes TEXT,
    code_version TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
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

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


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
