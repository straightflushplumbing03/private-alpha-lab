"""Free 15-minute-delayed Alpaca SIP bars (historical endpoint).

Alpaca's free (Basic) market-data plan serves the consolidated SIP feed for
historical queries whose end is at least 15 minutes old. This module only ever
asks for data ending >= 16 minutes ago, so it stays inside the free tier. It
gives real consolidated premarket volume (the IEX feed sees ~2-3% of volume,
Yahoo reports 0 volume on extended-hours bars). Limitation: everything is
>= 16 minutes stale. Read-only data host; no trading endpoints.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

DATA_HOST = "https://data.alpaca.markets"
DELAY_MINUTES = 16
FEED = "sip"


def delayed_end(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now - timedelta(minutes=DELAY_MINUTES)


def _headers() -> dict:
    key = os.environ.get("ALPACA_API_KEY_ID", "")
    secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
    if not key or not secret:
        raise RuntimeError("Alpaca data keys are not set")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def bars(symbols: list[str], *, timeframe: str, start: str,
         end: datetime | None = None, timeout: float = 30.0) -> dict[str, pd.DataFrame]:
    """Return {symbol: frame[ts, open, high, low, close, volume]} (raw adj)."""
    cap = delayed_end()
    end = min(end or cap, cap)
    params = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start,
              "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "feed": FEED,
              "adjustment": "raw", "limit": 10000}
    out: dict[str, list] = {}
    token = None
    while True:
        if token:
            params["page_token"] = token
        r = requests.get(f"{DATA_HOST}/v2/stocks/bars", headers=_headers(),
                         params=params, timeout=timeout)
        r.raise_for_status()
        body = r.json()
        for sym, rows in (body.get("bars") or {}).items():
            out.setdefault(sym, []).extend(rows)
        token = body.get("next_page_token")
        if not token:
            break
    frames = {}
    for sym, rows in out.items():
        df = pd.DataFrame(rows).rename(columns={"t": "ts", "o": "open", "h": "high",
                                                "l": "low", "c": "close", "v": "volume"})
        frames[sym] = df[["ts", "open", "high", "low", "close", "volume"]]
    return frames
