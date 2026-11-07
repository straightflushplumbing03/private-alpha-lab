"""Data adapter, provenance and quality tests."""
import pandas as pd
import pytest

from pal.data.csv_adapter import CsvAdapter
from pal.data.quality import validate
from pal.data.service import MarketDataService, get_adapter
from pal.data.synthetic import SyntheticAdapter


def test_synthetic_is_deterministic():
    a = SyntheticAdapter()
    m1 = a.fetch("MNQ", interval="5m", start="2024-01-01", end="2024-01-10")
    m2 = a.fetch("MNQ", interval="5m", start="2024-01-01", end="2024-01-10")
    assert m1.frame.equals(m2.frame)


def test_synthetic_provenance_is_labelled_synthetic():
    md = SyntheticAdapter().fetch("MNQ", interval="5m",
                                  start="2024-01-01", end="2024-01-05")
    assert md.provenance.source == "synthetic"
    assert "NOT real market data" in md.provenance.limitations
    assert md.provenance.completeness == pytest.approx(1.0)
    assert md.provenance.row_count == len(md.frame)


def test_synthetic_passes_quality():
    md = SyntheticAdapter().fetch("MNQ", interval="1m",
                                  start="2024-01-01", end="2024-01-02")
    rep = validate(md.frame, interval="1m")
    assert rep.ok, rep.issues
    assert rep.bad_ohlc == 0
    assert rep.duplicate_ts == 0


def test_quality_detects_bad_ohlc():
    frame = pd.DataFrame({
        "ts": ["2024-01-01T00:00:00Z", "2024-01-01T00:01:00Z"],
        "open": [1.0, 1.0], "high": [0.5, 1.2],  # first bar high < low/open
        "low": [0.9, 0.8], "close": [1.0, 1.0], "volume": [100, 100],
    })
    rep = validate(frame, interval="1m")
    assert rep.bad_ohlc == 1
    assert rep.ok is False


def test_quality_detects_duplicate_timestamps():
    frame = pd.DataFrame({
        "ts": ["2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z"],
        "open": [1, 1], "high": [1.1, 1.1], "low": [0.9, 0.9],
        "close": [1, 1], "volume": [1, 1],
    })
    rep = validate(frame, interval="1m")
    assert rep.duplicate_ts == 1
    assert rep.ok is False


def test_stooq_refuses_intraday():
    adapter = get_adapter("stooq")
    with pytest.raises(ValueError, match="daily bars only"):
        adapter.fetch("AAPL", interval="1m", start="2024-01-01", end="2024-02-01")


def test_csv_adapter_roundtrip(tmp_path):
    p = tmp_path / "data.csv"
    p.write_text(
        "date,open,high,low,close,volume\n"
        "2024-01-01T13:30:00Z,1.0,1.2,0.9,1.1,1000\n"
        "2024-01-01T13:31:00Z,1.1,1.3,1.0,1.2,1200\n"
    )
    md = CsvAdapter(path=str(p), interval="1m").fetch("TEST")
    assert md.provenance.content_hash is not None
    assert len(md.frame) == 2
    assert "user-supplied" in md.provenance.license


def test_store_and_reload_roundtrip(market: MarketDataService):
    dataset_id, md = market.fetch_and_store(
        "synthetic", "ES", interval="5m", start="2024-01-01", end="2024-01-10")
    loaded = market.load_frame(dataset_id)
    assert len(loaded) == len(md.frame)
    ds = market.get_dataset(dataset_id)
    assert ds["symbol"] == "ES"
    assert ds["source"] == "synthetic"


def test_connection_status_reports_all_sources(market: MarketDataService):
    status = {s["source"]: s for s in market.connection_status()}
    assert "synthetic" in status and status["synthetic"]["available"]
    assert "csv" in status
    assert "stooq" in status
