"""Free Alpaca IEX and Finnhub clients. HTTP is mocked. No trading client."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from pal.catalyst.alpaca_news import AlpacaNewsSource
from pal.catalyst.finnhub_source import FinnhubNewsSource
from pal.data.alpaca_adapter import (
    DATA_HOST, FEED, TRADING_HOSTS, AlpacaIexAdapter, assert_market_data_url, configured,
)
from pal.data.budget import PAID_PROVIDERS
from pal.data.finnhub_free import share_count
from pal.data.service import FREE_ADAPTERS, PAID_ADAPTERS, get_adapter, is_paid_adapter
from pal.scanner import ScannerConfig, ScannerEngine

NOW = datetime(2024, 6, 4, 16, 0, tzinfo=timezone.utc)


def _install_requests(monkeypatch, routes: dict):
    calls = []

    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {})})
        key = url.split("?", 1)[0]
        payload = routes.get(key)
        if payload is None:
            raise AssertionError(f"unexpected URL {url}")
        return _Resp(payload)

    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    return calls


def test_alpaca_adapter_is_free_and_off_by_default(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    assert "alpaca" in FREE_ADAPTERS
    assert "alpaca" not in PAID_ADAPTERS
    assert "alpaca" not in PAID_PROVIDERS
    assert not is_paid_adapter("alpaca")
    assert is_paid_adapter("finnhub")
    with pytest.raises(ValueError):
        get_adapter("finnhub")
    assert configured() is False
    with pytest.raises(ValueError, match="not configured"):
        AlpacaIexAdapter().latest_quote("AAPL")


def test_trading_hosts_are_refused_and_feed_is_iex():
    assert_market_data_url(f"https://{DATA_HOST}/v2/stocks/AAPL/quotes/latest")
    for host in TRADING_HOSTS:
        with pytest.raises(ValueError, match="market-data only"):
            assert_market_data_url(f"https://{host}/v2/orders")
    with pytest.raises(ValueError, match="locked to iex"):
        AlpacaIexAdapter(feed="sip").latest_quote("AAPL")


def test_quote_trade_bars_and_snapshot_stay_on_the_data_host(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    symbol = "AAPL"
    routes = {
        f"https://{DATA_HOST}/v2/stocks/{symbol}/quotes/latest": {
            "quote": {"bp": 10.0, "ap": 10.04, "bs": 100, "as": 200, "t": "2024-06-04T14:00:00Z"},
        },
        f"https://{DATA_HOST}/v2/stocks/{symbol}/trades/latest": {
            "trade": {"p": 10.02, "s": 50, "t": "2024-06-04T14:00:01Z"},
        },
        f"https://{DATA_HOST}/v2/stocks/bars": {
            "bars": {symbol: [{
                "t": "2024-06-04T14:00:00Z", "o": 10, "h": 10.2, "l": 9.9, "c": 10.1,
                "v": 1000, "vw": 10.05,
            }]},
            "next_page_token": None,
        },
        f"https://{DATA_HOST}/v2/stocks/snapshots": {
            symbol: {"latestQuote": {"bp": 10.0, "ap": 10.04}, "minuteBar": {"c": 10.1}},
        },
    }
    calls = _install_requests(monkeypatch, routes)
    client = AlpacaIexAdapter()
    quote = client.latest_quote(symbol)
    trade = client.latest_trade(symbol)
    bars = client.bars(symbol, interval="1m", start="2024-06-04", end="2024-06-05")
    snap = client.snapshot(symbol)
    assert quote.bid == 10.0 and quote.ask == 10.04
    assert trade.price == 10.02
    assert bars[0]["c"] == 10.1
    assert snap["feed"] == FEED
    md = client.fetch(symbol, interval="1m", start="2024-06-04", end="2024-06-05")
    assert isinstance(md.frame, pd.DataFrame)
    assert len(md.frame) == 1
    for call in calls:
        assert call["url"].startswith(f"https://{DATA_HOST}/")
        assert call["params"].get("feed") == FEED
        assert "paper-api" not in call["url"]
        assert "api.alpaca.markets" not in call["url"].replace(DATA_HOST, "")


def test_alpaca_news_headline_becomes_a_catalyst_without_network():
    items = {
        "ABCD": [{
            "headline": "ABCD receives FDA approval for its therapy",
            "summary": "The agency cleared the treatment.",
            "source": "benzinga",
            "url": "https://example.test/abcd-fda",
            "created_at": "2024-06-04T15:00:00Z",
            "symbols": ["ABCD"],
        }],
    }
    batch = AlpacaNewsSource(items).fetch(
        ["ABCD"], start=datetime(2024, 6, 1, tzinfo=timezone.utc),
        end=NOW, now=NOW)
    assert batch.catalysts
    assert batch.catalysts[0].source == "alpaca_news"
    assert batch.catalysts[0].type == "fda"
    assert batch.catalysts[0].status == "unverified"


def test_finnhub_news_and_share_count(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "free-token")
    calls = _install_requests(monkeypatch, {
        "https://finnhub.io/api/v1/stock/profile2": {
            "ticker": "ABCD", "shareOutstanding": 12.5,
        },
        "https://finnhub.io/api/v1/company-news": [{
            "headline": "ABCD wins FDA approval",
            "summary": "",
            "url": "https://example.test/fh",
            "datetime": 1717513200,
            "source": "Finnhub",
        }],
    })
    counted = share_count("ABCD")
    assert counted["kind"] == "shares_outstanding"
    assert counted["shares"] == pytest.approx(12_500_000)
    batch = FinnhubNewsSource().fetch(
        ["ABCD"], start=datetime(2024, 6, 1, tzinfo=timezone.utc),
        end=NOW, now=NOW)
    assert batch.catalysts[0].source == "finnhub_news"
    assert batch.catalysts[0].type == "fda"
    assert all("token" in call["params"] for call in calls)
    assert all(call["url"].startswith("https://finnhub.io/") for call in calls)


def test_scanner_uses_quote_and_float_only_when_keys_exist(monkeypatch):
    import pandas as pd
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo
    et = dt(2024, 6, 4, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    ts = et.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    frame = pd.DataFrame([{
        "ts": ts, "open": 2, "high": 2, "low": 2, "close": 2, "volume": 1000,
    }])
    cfg = ScannerConfig.from_mapping({
        "price": {"enabled": True},
        "float_shares": {"enabled": True},
        "spread": {"enabled": True},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "freshness": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    bare = ScannerEngine(cfg).scan(frames={"ABCD": frame}).results[0]
    assert bare.snapshot["spread_source"] == "missing"
    assert bare.snapshot["float_shares"] is None

    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    monkeypatch.setenv("FINNHUB_API_KEY", "t")

    class _Quote:
        bid, ask, spread = 1.99, 2.01, 0.02

    monkeypatch.setattr(
        "pal.data.alpaca_adapter.AlpacaIexAdapter.latest_quote",
        lambda self, symbol: _Quote())
    monkeypatch.setattr(
        "pal.data.finnhub_free.share_count",
        lambda symbol, timeout=20.0: {
            "symbol": symbol, "shares": 8_000_000, "kind": "float", "source": "finnhub",
        })
    filled = ScannerEngine(cfg).scan(frames={"ABCD": frame}).results[0]
    assert filled.snapshot["spread_source"] == "alpaca_iex"
    assert filled.snapshot["bid"] == pytest.approx(1.99)
    assert filled.snapshot["ask"] == pytest.approx(2.01)
    assert filled.snapshot["float_shares"] == pytest.approx(8_000_000)
    assert filled.snapshot["float_source"] == "float"
    spread = next(c for c in filled.checks if c.name == "spread")
    float_check = next(c for c in filled.checks if c.name == "float")
    assert spread.status == "pass"
    assert float_check.status == "pass"
