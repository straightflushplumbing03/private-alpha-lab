"""Shared pytest fixtures.

Tests use a real temporary SQLite database and real data/backtest code paths.
There are no mocks of the components under test.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pal.data.service import MarketDataService  # noqa: E402
from pal.db import Database  # noqa: E402


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test.sqlite3")
    database.initialize()
    return database


@pytest.fixture()
def market(db: Database) -> MarketDataService:
    return MarketDataService(db)


@pytest.fixture()
def futures_frame(market: MarketDataService):
    dataset_id, md = market.fetch_and_store(
        "synthetic", "MNQ", interval="5m",
        start="2024-01-01", end="2024-03-01")
    return dataset_id, md.frame


@pytest.fixture()
def small_frame(market: MarketDataService):
    _, md = market.fetch_and_store(
        "synthetic", "MNQ", interval="5m",
        start="2024-01-01", end="2024-01-15")
    return md.frame
