"""Alpaca free IEX market data over HTTP.

``requests`` only. The feed is locked to IEX. Keys are empty unless
``ALPACA_API_KEY_ID`` and ``ALPACA_API_SECRET_KEY`` are both set. Trading and
brokerage hosts are refused. The Alpaca SDK is not imported.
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
_MAX_PAGES = 25

TRADING_HOSTS = (
    "api.alpaca.markets",
    "paper-api.alpaca.markets",
    "broker-api.alpaca.markets",
)

_TIMEFRAMES = {
    "1m": "1Min", "5m": "5Min", "15m": "15Min", "30m": "30Min",
    "1h": "1Hour", "60m": "1Hour", "1d": "1Day", "1day": "1Day",
}


def credentials() -> tuple[str, str]:
    key = (os.environ.get("ALPACA_API_KEY_ID") or "").strip()
    secret = (os.environ.get("ALPACA_API_SECRET_KEY") or "").strip()
    return key, secret


def configured() -> bool:
    key, secret = credentials()
    return bool(key and secret)


def assert_market_data_url(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host in TRADING_HOSTS or host != DATA_HOST:
        raise ValueError(
            "Alpaca access is market-data only "
            f"({DATA_HOST}, feed={FEED}). Trading and brokerage hosts are refused."
        )
    path = (urlparse(url).path or "").lower()
    if any(part in path for part in ("/orders", "/account", "/positions")):
        raise ValueError("Alpaca trading paths are refused")


def _require_keys() -> tuple[str, str]:
    key, secret = credentials()
    if not key or not secret:
        raise ValueError(
            "Alpaca IEX market data is not configured. Set ALPACA_API_KEY_ID and "
            "ALPACA_API_SECRET_KEY. Both are empty by default. This client does not trade."
        )
    return key, secret


def _get(url: str, params: dict, *, timeout: float = 20.0) -> dict:
    assert_market_data_url(url)
    key, secret = _require_keys()
    import requests
    response = requests.get(
        url, params=params,
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("Alpaca market-data response was not an object")
    return body


@dataclass
class Quote:
    symbol: str
    bid: float
    ask: float
    bid_size: float | None = None
    ask_size: float | None = None
    timestamp: str | None = None

    @property
    def spread(self) -> float:
        return self.ask - self.bid


@dataclass
class Trade:
    symbol: str
    price: float
    size: float
    timestamp: str | None = None


@dataclass
class AlpacaIexAdapter:
    name: str = "alpaca"
    timeout: float = 20.0
    feed: str = FEED

    def fetch(self, symbol: str, *, interval: str = "1d",
              start: str = "2024-01-01", end: str = "2024-03-01") -> MarketData:
        bars = self.bars(symbol, interval=interval, start=start, end=end)
        frame = _bars_frame(bars)
        daily = interval in {"1d", "1day"}
        rep = validate(frame, interval="1d" if daily else interval)
        prov = Provenance(
            source="alpaca", symbol=symbol.strip().upper(), asset_class="equity",
            interval=interval, provider="alpaca", adapter_version="alpaca-iex-1",
            source_timestamp=str(frame["ts"].iloc[-1]),
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=str(frame["ts"].iloc[0]),
            coverage_end=str(frame["ts"].iloc[-1]),
            requested_start=start, requested_end=end,
            session="equity_regular", exchange_tz="UTC",
            row_count=len(frame), missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license="Alpaca Market Data, free IEX feed. Not the paid SIP feed.",
            limitations=(
                "Free IEX feed only. Not the consolidated tape. No float and no "
                "premarket volume on the bar request. Market data only, never a "
                "trading connection."
            ),
            warnings="; ".join(rep.warnings),
            corporate_action="raw (adjustment=raw)",
            version="alpaca-iex-1",
        )
        return MarketData(frame=frame, provenance=prov, extras={"quality": rep.to_dict()})

    def bars(self, symbol: str, *, interval: str = "1m",
             start: str = "2024-01-01", end: str = "2024-01-02") -> list[dict]:
        self._lock_feed()
        timeframe = _TIMEFRAMES.get(interval)
        if timeframe is None:
            raise ValueError(f"unsupported Alpaca IEX interval: {interval}")
        symbol = _symbol(symbol)
        url = f"https://{DATA_HOST}/v2/stocks/bars"
        params = {
            "symbols": symbol, "timeframe": timeframe, "start": start, "end": end,
            "feed": FEED, "adjustment": "raw", "limit": 10000,
        }
        collected: list[dict] = []
        token = None
        for _ in range(_MAX_PAGES):
            if token:
                params["page_token"] = token
            payload = _get(url, params, timeout=self.timeout)
            page = (payload.get("bars") or {}).get(symbol) or []
            if not isinstance(page, list):
                raise ValueError("Alpaca bars payload was not a list")
            collected.extend(page)
            token = payload.get("next_page_token")
            if not token:
                break
        else:
            raise ValueError(f"Alpaca IEX pagination exceeded {_MAX_PAGES} pages")
        if not collected:
            raise ValueError(f"Alpaca IEX returned no bars for {symbol}")
        return collected

    def latest_quote(self, symbol: str) -> Quote:
        self._lock_feed()
        symbol = _symbol(symbol)
        payload = _get(
            f"https://{DATA_HOST}/v2/stocks/{symbol}/quotes/latest",
            {"feed": FEED}, timeout=self.timeout)
        quote = payload.get("quote") or {}
        bid, ask = _num(quote.get("bp")), _num(quote.get("ap"))
        if bid is None or ask is None or bid <= 0 or ask < bid:
            raise ValueError(f"Alpaca IEX quote for {symbol} was missing or crossed")
        return Quote(symbol, bid, ask, _num(quote.get("bs")), _num(quote.get("as")),
                     quote.get("t"))

    def latest_trade(self, symbol: str) -> Trade:
        self._lock_feed()
        symbol = _symbol(symbol)
        payload = _get(
            f"https://{DATA_HOST}/v2/stocks/{symbol}/trades/latest",
            {"feed": FEED}, timeout=self.timeout)
        trade = payload.get("trade") or {}
        price, size = _num(trade.get("p")), _num(trade.get("s"))
        if price is None or size is None:
            raise ValueError(f"Alpaca IEX trade for {symbol} was incomplete")
        return Trade(symbol, price, size, trade.get("t"))

    def snapshot(self, symbol: str) -> dict:
        self._lock_feed()
        symbol = _symbol(symbol)
        payload = _get(
            f"https://{DATA_HOST}/v2/stocks/snapshots",
            {"symbols": symbol, "feed": FEED}, timeout=self.timeout)
        row = payload.get(symbol)
        if not isinstance(row, dict):
            nested = (payload.get("snapshots") or {}).get(symbol)
            row = nested if isinstance(nested, dict) else None
        if not isinstance(row, dict):
            raise ValueError(f"Alpaca IEX snapshot for {symbol} was empty")
        return {"symbol": symbol, "feed": FEED, **row}

    def news(self, symbols: list[str], *, start: str | None = None,
             end: str | None = None, limit: int = 50) -> list[dict]:
        self._lock_feed()
        cleaned = [_symbol(s) for s in symbols]
        params = {"symbols": ",".join(cleaned), "limit": min(int(limit), 50)}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        payload = _get(f"https://{DATA_HOST}/v1beta1/news", params, timeout=self.timeout)
        items = payload.get("news") or []
        if not isinstance(items, list):
            raise ValueError("Alpaca news payload was not a list")
        return items

    def _lock_feed(self) -> None:
        if self.feed != FEED:
            raise ValueError(f"Alpaca feed is locked to {FEED} (free). SIP is not used.")


def _symbol(symbol: str) -> str:
    text = symbol.strip().upper()
    if not text or any(ch in text for ch in " /\\"):
        raise ValueError(f"invalid symbol for Alpaca IEX: {symbol!r}")
    return text


def _num(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _bars_frame(bars: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame({
        "ts": pd.to_datetime([b["t"] for b in bars], utc=True).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": [float(b["o"]) for b in bars],
        "high": [float(b["h"]) for b in bars],
        "low": [float(b["l"]) for b in bars],
        "close": [float(b["c"]) for b in bars],
        "volume": [float(b.get("v") or 0) for b in bars],
    })
    if any(b.get("vw") is not None for b in bars):
        frame["vwap"] = [None if b.get("vw") is None else float(b["vw"]) for b in bars]
    return frame
