"""Free Alpaca IEX market data. No network and no trading client."""
from __future__ import annotations

import pytest

from pal.data.alpaca_adapter import (
    DATA_HOST,
    FEED,
    TRADING_HOSTS,
    AlpacaIexAdapter,
    assert_market_data_url,
    configured,
)
from pal.data.budget import PAID_PROVIDERS, ProviderBudget
from pal.data.service import FREE_ADAPTERS, PAID_ADAPTERS, get_adapter, is_paid_adapter


def test_alpaca_is_a_free_adapter_and_not_a_paid_provider():
    assert "alpaca" in FREE_ADAPTERS
    assert "alpaca" not in PAID_ADAPTERS
    assert "alpaca" not in PAID_PROVIDERS
    assert not is_paid_adapter("alpaca")
    adapter = get_adapter("alpaca")
    assert isinstance(adapter, AlpacaIexAdapter)
    assert adapter.feed == "iex"
    decision = ProviderBudget().check("alpaca")
    assert decision.allowed
    assert decision.paid is False


def test_keys_are_off_by_default(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    assert configured() is False
    with pytest.raises(ValueError, match="not configured"):
        AlpacaIexAdapter().fetch("AAPL", interval="1d", start="2024-01-01", end="2024-01-05")


def test_sip_feed_is_refused():
    adapter = AlpacaIexAdapter(feed="sip")
    with pytest.raises(ValueError, match="locked to iex"):
        adapter.fetch("AAPL")


def test_trading_hosts_are_refused():
    assert_market_data_url(f"https://{DATA_HOST}/v2/stocks/bars")
    for host in TRADING_HOSTS:
        with pytest.raises(ValueError, match="market-data only"):
            assert_market_data_url(f"https://{host}/v2/orders")


def test_fetch_uses_iex_on_the_data_host_only(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
    calls = []

    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    pages = [
        {
            "bars": {"AAPL": [{
                "t": "2024-01-02T14:30:00Z", "o": 10, "h": 11, "l": 9, "c": 10.5,
                "v": 1000, "vw": 10.2,
            }]},
            "next_page_token": "page-2",
        },
        {
            "bars": {"AAPL": [{
                "t": "2024-01-03T14:30:00Z", "o": 10.5, "h": 12, "l": 10, "c": 11,
                "v": 1100, "vw": 11.0,
            }]},
            "next_page_token": None,
        },
    ]

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        return _Resp(pages[len(calls) - 1])

    import requests
    monkeypatch.setattr(requests, "get", fake_get)

    md = AlpacaIexAdapter().fetch(
        "aapl", interval="1d", start="2024-01-01", end="2024-01-10")
    assert len(md.frame) == 2
    assert md.frame["close"].tolist() == [10.5, 11.0]
    assert md.provenance.source == "alpaca"
    assert md.provenance.provider == "alpaca"
    assert "IEX" in md.provenance.limitations
    assert "trading" in md.provenance.limitations.lower()
    assert len(calls) == 2
    for call in calls:
        assert call["url"] == f"https://{DATA_HOST}/v2/stocks/bars"
        assert call["params"]["feed"] == FEED
        assert call["params"]["symbols"] == "AAPL"
        assert call["headers"]["APCA-API-KEY-ID"] == "test-key"
        assert "api.alpaca.markets" not in call["url"]
        assert "paper-api" not in call["url"]
    assert calls[1]["params"]["page_token"] == "page-2"


def test_sdk_name_stays_on_the_research_only_blocklist():
    from pal.config import FORBIDDEN_BROKER_MODULES, assert_research_only
    assert "alpaca" in FORBIDDEN_BROKER_MODULES
    assert "alpaca_trade_api" in FORBIDDEN_BROKER_MODULES
    assert_research_only()
