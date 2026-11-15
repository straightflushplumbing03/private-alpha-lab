"""Finnhub free-tier company news and share count.

Optional. Off unless ``FINNHUB_API_KEY`` is set. Uses ``requests`` only.
This is not the unimplemented paid OHLCV adapter named ``finnhub`` in the
adapter registry; that name stays blocked.
"""
from __future__ import annotations

import os

_HOST = "finnhub.io"


def api_key() -> str:
    return (os.environ.get("FINNHUB_API_KEY") or "").strip()


def configured() -> bool:
    return bool(api_key())


def company_news(symbol: str, *, start: str, end: str, timeout: float = 20.0) -> list[dict]:
    payload = _get("/api/v1/company-news", {
        "symbol": symbol.strip().upper(), "from": start, "to": end,
    }, timeout=timeout)
    if not isinstance(payload, list):
        raise ValueError("Finnhub company-news response was not a list")
    return payload


def share_count(symbol: str, *, timeout: float = 20.0) -> dict:
    """Shares from the free profile.

    ``shareOutstanding`` on this endpoint is millions of shares. A separate
    float field is used when the payload actually contains one. Otherwise the
    returned ``shares`` value is outstanding shares, and ``kind`` says so.
    """
    profile = _get("/api/v1/stock/profile2", {"symbol": symbol.strip().upper()},
                   timeout=timeout)
    if not isinstance(profile, dict) or not profile:
        raise ValueError(f"Finnhub returned no profile for {symbol}")
    floated = _millions(profile.get("floatingShare"))
    if floated is None:
        floated = _millions(profile.get("shareFloat"))
    outstanding = _millions(profile.get("shareOutstanding"))
    if floated is not None:
        return {"symbol": symbol.strip().upper(), "shares": floated,
                "kind": "float", "source": "finnhub"}
    if outstanding is None:
        raise ValueError(f"Finnhub profile for {symbol} had no share count")
    return {"symbol": symbol.strip().upper(), "shares": outstanding,
            "kind": "shares_outstanding", "source": "finnhub"}


def _get(path: str, params: dict, *, timeout: float) -> list | dict:
    key = api_key()
    if not key:
        raise ValueError(
            "Finnhub is not configured. Set FINNHUB_API_KEY to use the free tier. "
            "It is empty by default."
        )
    import requests
    query = dict(params)
    query["token"] = key
    response = requests.get(f"https://{_HOST}{path}", params=query, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _millions(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number * 1_000_000.0
