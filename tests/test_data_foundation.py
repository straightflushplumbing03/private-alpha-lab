"""Data foundation: security master, ingestion manifest and coverage reporting.

All tests run offline against a real temporary SQLite database and the real code
paths. The EDGAR HTTP layer is replaced by canned payloads (the same technique
used in ``test_universe_pit.py``), so nothing here depends on sec.gov.
"""
from __future__ import annotations

import json

import pytest

from pal.data.coverage import CoverageReport, FREE_SOURCE_GAPS
from pal.data.edgar_universe import EdgarError, EdgarUniverseSource
from pal.data.ingest import DataIngestor, IngestionManifest
from pal.data.security_master import SecurityMaster
from pal.db import Database


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "p2.sqlite3")
    database.initialize()
    return database


@pytest.fixture()
def master(db):
    return SecurityMaster(db)


# -- security master ---------------------------------------------------------

def test_upsert_requires_a_cik():
    """No stable key => refuse, rather than mint an unstable identity."""
    db = Database(":memory:")
    db.initialize()
    with pytest.raises(ValueError):
        SecurityMaster(db).upsert_security(cik=None, entity_name="X")


def test_record_entity_writes_identity_symbol_and_names(master):
    sid = master.record_entity(
        cik=320193, entity_name="Apple Inc.", exchange="Nasdaq",
        ticker="AAPL", effective_from="1980-12-12",
        former_names=[{"name": "APPLE COMPUTER INC",
                       "from": "1977-01-03T00:00:00.000Z",
                       "to": "2007-01-09T00:00:00.000Z"}])
    assert sid > 0
    sec = master.lookup(320193)
    assert sec is not None and sec.is_active
    assert master.symbols_for(320193)[0]["symbol"] == "AAPL"
    names = {n["name"] for n in master.names_for(320193)}
    assert "Apple Inc." in names and "APPLE COMPUTER INC" in names


def test_inactive_entity_has_no_current_symbol_window(master):
    master.record_entity(cik=1418091, entity_name="TWITTER, INC.",
                         exchange="NYSE", ticker=None,
                         effective_from="2013-11-07", effective_to="2022-10-27")
    sec = master.lookup(1418091)
    assert sec is not None and not sec.is_active
    # No ticker was supplied, so no symbol row is written (never invent one).
    assert master.symbols_for(1418091) == []


def test_resolve_returns_binding_in_window(master):
    master.record_entity(cik=1, entity_name="Old Co", exchange="NYSE",
                         ticker="OLD", effective_from="2010-01-01",
                         effective_to="2015-01-01")
    master.record_entity(cik=2, entity_name="New Co", exchange="NYSE",
                         ticker="NEW", effective_from="2015-01-02")
    r = master.resolve("OLD", "2012-06-01")
    assert r["cik"] == 1 and r["in_window"] is True
    # After the window closes the caller is told the date is outside it.
    r2 = master.resolve("OLD", "2020-06-01")
    assert r2["cik"] == 1 and r2["in_window"] is False


def test_resolve_handles_symbol_reuse(master):
    """A reused ticker must resolve to the company that held it at the date."""
    master.record_entity(cik=11, entity_name="First User", ticker="XYZ",
                         effective_from="2000-01-01", effective_to="2005-01-01",
                         exchange="NYSE")
    master.record_entity(cik=22, entity_name="Second User", ticker="XYZ",
                         effective_from="2018-01-01", exchange="NYSE")
    assert master.resolve("XYZ", "2003-01-01")["cik"] == 11
    assert master.resolve("XYZ", "2020-01-01")["cik"] == 22


def test_master_stats_counts_reused_symbols(master):
    master.record_entity(cik=11, entity_name="A", ticker="XYZ",
                         effective_from="2000-01-01", effective_to="2005-01-01")
    master.record_entity(cik=22, entity_name="B", ticker="XYZ",
                         effective_from="2018-01-01")
    stats = master.stats()
    assert stats["securities"] == 2
    assert stats["inactive"] == 1
    assert any(r["symbol"] == "XYZ" for r in stats["reused_symbols"])


# -- ingestion manifest ------------------------------------------------------

def test_manifest_records_success(db):
    man = IngestionManifest(db)
    with man.run(source="synthetic", operation="ohlcv", request={"x": 1}) as run:
        run.rows_written = 42
        run.notes = "ok"
    recent = man.recent(limit=1)[0]
    assert recent["status"] == "success"
    assert recent["rows_written"] == 42
    assert recent["finished_at"]


def test_manifest_records_failure_and_reraises(db):
    man = IngestionManifest(db)
    with pytest.raises(RuntimeError):
        with man.run(source="yfinance", operation="ohlcv") as run:
            raise RuntimeError("provider returned nothing")
    fail = man.failures(limit=1)[0]
    assert fail["status"] == "failed"
    assert "provider returned nothing" in fail["error"]


def test_manifest_summary_separates_sources(db):
    man = IngestionManifest(db)
    with man.run(source="synthetic", operation="ohlcv") as r:
        r.rows_written = 1
    try:
        with man.run(source="yfinance", operation="ohlcv") as r:
            raise ValueError("empty")
    except ValueError:
        pass
    summary = man.summary()
    assert summary["by_status"] == {"success": 1, "failed": 1}
    assert summary["total"] == 2


# -- ingestor ----------------------------------------------------------------

def test_ingest_ohlcv_records_manifest(db):
    ing = DataIngestor(db)
    out = ing.ingest_ohlcv(adapter="synthetic", symbol="MNQ", interval="5m",
                           start="2024-01-01", end="2024-02-01", name="t_mnq")
    assert out["dataset_id"] > 0
    assert out["provenance"]["row_count"] > 0
    run = ing.manifest.recent(limit=1)[0]
    assert run["status"] == "success" and run["dataset_id"] == out["dataset_id"]
    assert run["checksum"]


def test_ingest_ohlcv_failure_is_manifested(db):
    ing = DataIngestor(db)
    # stooq for an impossible symbol over a tiny window should fail or be empty.
    with pytest.raises(Exception):
        ing.ingest_ohlcv(adapter="csv", symbol="X", interval="1d",
                         start="2024-01-01", end="2024-02-01",
                         path="/nonexistent/file.csv")
    fail = ing.manifest.failures(limit=1)[0]
    assert fail["status"] == "failed"
    assert "FileNotFoundError" in fail["error"]


def test_ingest_many_isolates_failures(db):
    ing = DataIngestor(db)
    specs = [
        {"adapter": "synthetic", "symbol": "MNQ", "interval": "5m",
         "start": "2024-01-01", "end": "2024-02-01", "name": "ok1"},
        {"adapter": "csv", "symbol": "BAD", "interval": "1d",
         "start": "2024-01-01", "end": "2024-02-01", "path": "/nope.csv"},
    ]
    res = ing.ingest_many(specs)
    assert res["succeeded"] == 1 and res["failed"] == 1
    assert res["failures"][0]["symbol"] == "BAD"


def test_ingest_edgar_ciks_mirrors_into_master(db):
    ing = DataIngestor(db)

    class _Fake(EdgarUniverseSource):
        def __init__(self):
            super().__init__(cache_dir=None)

        def _get(self, url, cache_name=None):
            if "submissions" in url and "320193" in url:
                return json.dumps({
                    "cik": 320193, "name": "Apple Inc.", "tickers": ["AAPL"],
                    "exchanges": ["Nasdaq"], "formerNames": [],
                    "filings": {"recent": {"filingDate": ["2020-01-02", "2026-11-06"]}},
                }).encode()
            if "submissions" in url and "886158" in url:
                return json.dumps({
                    "cik": 886158, "name": "20230930-DK-Butterfly-1, Inc.",
                    "tickers": [], "exchanges": [],
                    "formerNames": [{"name": "BED BATH & BEYOND INC",
                                     "from": "1992-01-01T00:00:00.000Z",
                                     "to": "2023-04-01T00:00:00.000Z"}],
                    "filings": {"recent": {"filingDate": ["2022-11-01", "2023-12-04"]}},
                }).encode()
            raise EdgarError(f"no fake payload for {url}")

    ing.edgar = _Fake()
    out = ing.ingest_edgar_ciks([320193, 886158])
    assert out["active_filers"] == 1 and out["inactive_filers"] == 1
    assert ing.master.lookup(320193).is_active
    assert not ing.master.lookup(886158).is_active
    assert ing.universe.has_membership()


# -- coverage ----------------------------------------------------------------

def test_coverage_lists_free_source_gaps(db):
    rep = CoverageReport(db)
    gaps = rep.gaps()
    assert any("Delisted" in g["capability"] for g in gaps)
    assert any("futures contract" in g["capability"].lower() for g in gaps)
    # Every gap states a status and at least one paid option.
    for g in gaps:
        assert g["status"] and g["paid_options"]


def test_coverage_build_and_text(db):
    ing = DataIngestor(db)
    ing.ingest_ohlcv(adapter="synthetic", symbol="MNQ", interval="5m",
                     start="2024-01-01", end="2024-02-01", name="cov")
    rep = CoverageReport(db)
    built = rep.build()
    assert built["datasets"]["count"] == 1
    assert built["ingestion"]["summary"]["by_status"]["success"] == 1
    text = rep.render_text()
    assert "dataset coverage" in text
    assert "unsatisfied capabilities" in text
    assert "Delisted" in text


def test_coverage_is_empty_safe(db):
    rep = CoverageReport(db)
    built = rep.build()
    assert built["datasets"]["count"] == 0
    assert built["universe"]["stats"]["membership_rows"] == 0
    assert built["identity"]["securities"] == 0
    assert "no datasets loaded" in rep.render_text()


def test_free_source_gaps_are_well_formed():
    for g in FREE_SOURCE_GAPS:
        assert set(g) >= {"capability", "status", "detail", "paid_options"}
        assert isinstance(g["paid_options"], list) and g["paid_options"]
