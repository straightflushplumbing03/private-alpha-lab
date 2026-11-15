"""Alpaca free IEX market-data adapter.

Uses the public market-data HTTP API with ``requests``. The feed is locked to
IEX, which Alpaca serves without a market-data subscription. Keys are read
from the environment and are empty by default, so the adapter stays idle
until an operator sets them.

This is not a trading client. Requests to the trading or brokerage hosts are
refused before they are sent. The ``alpaca`` SDK is not imported; live order
routing stays impossible.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse

import pandas as pd

from pal.data.base import MarketData, Provenance
from pal.data.quality import completeness, validate

DATA_HOST = "data.alpaca.markets"
FEED = "iex"
_BARS_PATH = "/v2/stocks/bars"
_MAX_PAGES = 25

# Trading and brokerage hosts. A market-data request must never use these.
TRADING_HOSTS = (
    "api.alpaca.markets",
    "paper-api.alpaca.markets",
    "broker-api.alpaca.markets",
)

_TIMEFRAMES = {
    "1m": "1Min",
    "5m": "5Min",
    "15m": "15Min",
    "30m": "30Min",
    "1h": "1Hour",
    "60m": "1Hour",
    "1d": "1Day",
    "1day": "1Day",
}


def credentials() -> tuple[str, str]:
    """Return the market-data key pair. Both are empty when unset."""
    key = (os.environ.get("ALPACA_API_KEY_ID") or "").strip()
    secret = (os.environ.get("ALPACA_API_SECRET_KEY") or "").strip()
    return key, secret


def configured() -> bool:
    key, secret = credentials()
    return bool(key and secret)


def assert_market_data_url(url: str) -> None:
    """Refuse anything that is not the IEX market-data host."""
    host = (urlparse(url).hostname or "").lower()
    if host in TRADING_HOSTS or host != DATA_HOST:
        raise ValueError(
            "Alpaca access is market-data only "
            f"({DATA_HOST}, feed={FEED}). Trading and brokerage hosts are refused."
        )
    path = (urlparse(url).path or "").lower()
    if any(part in path for part in ("/orders", "/account", "/positions")):
        raise ValueError("Alpaca trading paths are refused")


@dataclass
class AlpacaIexAdapter:
    """Daily and intraday US equity bars from the free IEX feed."""

    name: str = "alpaca"
    timeout: float = 20.0
    feed: str = FEED

    def fetch(self, symbol: str, *, interval: str = "1d",
              start: str = "2024-01-01", end: str = "2024-03-01") -> MarketData:
        timeframe = _TIMEFRAMES.get(interval)
        if timeframe is None:
            raise ValueError(
                f"unsupported interval for Alpaca IEX: {interval}. "
                f"Use one of {', '.join(sorted(set(_TIMEFRAMES)))}."
            )
        if self.feed != FEED:
            raise ValueError(
                f"Alpaca feed is locked to {FEED} (free). "
                "The paid SIP feed is not used."
            )
        key, secret = credentials()
        if not key or not secret:
            raise ValueError(
                "Alpaca IEX market data is not configured. Set ALPACA_API_KEY_ID "
                "and ALPACA_API_SECRET_KEY to use the free feed. Both are empty "
                "by default, and this adapter does not trade."
            )
        symbol = symbol.strip().upper()
        if not symbol or any(ch in symbol for ch in " /\\"):
            raise ValueError(f"invalid symbol for Alpaca IEX: {symbol!r}")

        import requests

        url = f"https://{DATA_HOST}{_BARS_PATH}"
        assert_market_data_url(url)
        headers = {
            "APCA-API-KEY-ID": key,
            "APCA-API-SECRET-KEY": secret,
        }
        params = {
            "symbols": symbol,
            "timeframe": timeframe,
            "start": start,
            "end": end,
            "feed": FEED,
            "adjustment": "raw",
            "limit": 10000,
        }
        bars: list[dict] = []
        token = None
        for _ in range(_MAX_PAGES):
            if token:
                params["page_token"] = token
            resp = requests.get(url, params=params, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
            page = (payload.get("bars") or {}).get(symbol) or []
            bars.extend(page)
            token = payload.get("next_page_token")
            if not token:
                break
        else:
            raise ValueError(f"Alpaca IEX pagination exceeded {_MAX_PAGES} pages for {symbol}")
        if not bars:
            raise ValueError(f"Alpaca IEX returned no bars for {symbol} {interval} {start}..{end}")

        frame = _normalize(bars)
        daily = interval in {"1d", "1day"}
        rep = validate(frame, interval="1d" if daily else interval)
        prov = Provenance(
            source="alpaca",
            symbol=symbol,
            asset_class="equity",
            interval=interval,
            provider="alpaca",
            adapter_version="alpaca-iex-1",
            source_timestamp=str(frame["ts"].iloc[-1]),
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=str(frame["ts"].iloc[0]),
            coverage_end=str(frame["ts"].iloc[-1]),
            requested_start=start,
            requested_end=end,
            session="equity_regular",
            exchange_tz="UTC",
            row_count=len(frame),
            missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license=(
                "Alpaca Market Data, free IEX feed. Account required. "
                "Not the paid SIP feed. Research use; check Alpaca's current terms."
            ),
            limitations=(
                "Free IEX feed only. Not the full consolidated tape (SIP). "
                "No float, no premarket volume, no news, and no guarantee of "
                "long intraday history. Market data only: this adapter never "
                "calls a trading or brokerage endpoint."
            ),
            warnings="; ".join(rep.warnings),
            corporate_action="raw (adjustment=raw)",
            version="alpaca-iex-1",
        )
        return MarketData(frame=frame, provenance=prov, extras={"quality": rep.to_dict()})


def _normalize(bars: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame({
        "ts": pd.to_datetime([b["t"] for b in bars], utc=True).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": [float(b["o"]) for b in bars],
        "high": [float(b["h"]) for b in bars],
        "low": [float(b["l"]) for b in bars],
        "close": [float(b["c"]) for b in bars],
        "volume": [float(b.get("v") or 0) for b in bars],
    })
    if any("vw" in b and b["vw"] is not None for b in bars):
        frame["vwap"] = [None if b.get("vw") is None else float(b["vw"]) for b in bars]
    return frame
