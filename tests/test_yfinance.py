"""Offline tests for the yfinance adapter.

The adapter talks to Yahoo at runtime, so these tests inject a fake ``yfinance``
module that returns frames shaped exactly like the real one (a DatetimeIndex
with a two-level column index). That exercises the normalization, provenance,
float/premarket/benchmark wiring and the budget/registry path without touching
the network.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pal.data import service as svc
from pal.data.yfinance_adapter import YfinanceAdapter, is_futures_symbol, map_symbol


class _FakeTicker:
    def __init__(self, info):
        self.info = info


class _FakeYF:
    """Minimal stand-in for the yfinance module."""

    def __init__(self, frame: pd.DataFrame, info: dict | None = None):
        self._frame = frame
        self._info = info or {}
        self.calls: list[dict] = []

    def download(self, ticker, **kwargs):
        self.calls.append({"ticker": ticker, **kwargs})
        if kwargs.get("start") is None and kwargs.get("period") is None:
            return pd.DataFrame()
        return self._frame.copy()

    def Ticker(self, ticker):  # noqa: N802 - mirrors the real API
        return _FakeTicker(self._info)


def _intraday_frame(start="2024-01-02 14:30", periods=6, freq="5min"):
    idx = pd.date_range(start, periods=periods, freq=freq, tz="UTC")
    cols = pd.MultiIndex.from_product(
        [["Open", "High", "Low", "Close", "Adj Close", "Volume"], ["TEST"]])
    data = np.tile(np.array([10.0, 10.5, 9.8, 10.2, 10.2, 1000.0]), (periods, 1))
    return pd.DataFrame(data, index=idx, columns=cols)


def _daily_frame(start="2024-01-02", periods=5):
    idx = pd.date_range(start, periods=periods, freq="1D")
    cols = pd.MultiIndex.from_product(
        [["Open", "High", "Low", "Close", "Adj Close", "Volume"], ["TEST"]])
    data = np.tile(np.array([10.0, 10.5, 9.8, 10.2, 10.2, 1000.0]), (periods, 1))
    return pd.DataFrame(data, index=idx, columns=cols)


def test_map_symbol_adds_futures_suffix():
    assert map_symbol("MNQ") == "MNQ=F"
    assert map_symbol("ES") == "ES=F"
    assert map_symbol("AAPL") == "AAPL"
    assert map_symbol("^GSPC") == "^GSPC"
    assert map_symbol("brk-b") == "BRK-B"
    assert is_futures_symbol("MNQ=F") and is_futures_symbol("ES")
    assert not is_futures_symbol("AAPL")


def test_normalize_flattens_multiindex_and_orders_columns():
    md = YfinanceAdapter(_yf=_FakeYF(_intraday_frame())).fetch(
        "AAPL", interval="5m", start="2024-01-02", end="2024-01-03")
    for col in ("ts", "open", "high", "low", "close", "volume"):
        assert col in md.frame.columns
    assert md.provenance.row_count == 6
    assert md.provenance.source == "yfinance"
    assert md.provenance.asset_class == "equity"
    assert md.provenance.completeness >= 0.0


def test_futures_symbol_is_classified_and_uses_futures_session():
    md = YfinanceAdapter(_yf=_FakeYF(_intraday_frame())).fetch(
        "MNQ", interval="5m", start="2024-01-02", end="2024-01-03")
    assert md.provenance.asset_class == "futures"
    assert md.provenance.session == "futures_cme"
    assert md.provenance.symbol == "MNQ"


def test_limitations_state_unofficial_and_no_redistribution():
    md = YfinanceAdapter(_yf=_FakeYF(_daily_frame())).fetch(
        "AAPL", interval="1d", start="2024-01-02", end="2024-01-10")
    low = (md.provenance.limitations + md.provenance.license).lower()
    assert "unofficial" in low
    assert "redistribut" in low
    assert "no sla" in low


def test_float_flag_attaches_current_float_and_warns_it_is_not_pit():
    fake = _FakeYF(_daily_frame(), info={"floatShares": 12_500_000})
    md = YfinanceAdapter(include_float=True, _yf=fake).fetch(
        "ABCD", interval="1d", start="2024-01-02", end="2024-01-10")
    assert "float" in md.frame.columns
    assert float(md.frame["float"].iloc[0]) == 12_500_000.0
    assert "not point-in-time" in md.provenance.limitations


def test_premarket_flag_tags_extended_hours_volume():
    fake = _FakeYF(_intraday_frame(start="2024-01-02 09:00", periods=4, freq="30min"))
    md = YfinanceAdapter(include_premarket=True, _yf=fake).fetch(
        "ABCD", interval="5m", start="2024-01-02", end="2024-01-03")
    assert "premarket_volume" in md.frame.columns
    # 09:00Z is premarket in New York (04:00 EST); 10:00Z+ is regular.
    assert float(md.frame["premarket_volume"].iloc[0]) > 0
    assert md.provenance.session == "equity_extended"


def test_benchmark_column_is_attached_when_available():
    fake = _FakeYF(_daily_frame())
    md = YfinanceAdapter(benchmark="SPY", _yf=fake).fetch(
        "ABCD", interval="1d", start="2024-01-02", end="2024-01-10")
    assert "benchmark_close" in md.frame.columns


def test_empty_response_raises_instead_of_faking_data():
    class _Empty:
        def download(self, ticker, **kwargs):
            return pd.DataFrame()

        def Ticker(self, ticker):  # noqa: N802
            return _FakeTicker({})

    with pytest.raises(ValueError):
        YfinanceAdapter(_yf=_Empty()).fetch(
            "NOPE", interval="1d", start="2024-01-02", end="2024-01-10")


def test_yfinance_is_a_free_adapter_not_paid():
    assert "yfinance" in svc.FREE_ADAPTERS
    assert not svc.is_paid_adapter("yfinance")
    adapter = svc.get_adapter("yfinance")
    assert isinstance(adapter, YfinanceAdapter)
