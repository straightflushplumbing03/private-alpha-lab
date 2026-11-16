"""Options notes for QQQ.

Historical option chains and quotes are not available from the free sources
this project uses. A current chain, when a caller supplies one, is a snapshot
of spreads and open interest. It is not a backtest and it is not a profit number.
"""
from __future__ import annotations

from typing import Callable


def options_report(snapshot: dict | None = None, *, error: str | None = None) -> dict:
    return {
        "underlying": "QQQ",
        "historical_chains_available": False,
        "profitability": None,
        "profitability_claimed": False,
        "reason": (
            "No free historical options chain or quote archive is wired in. "
            "Share-price paths are not converted into option returns."
        ),
        "snapshot": snapshot,
        "snapshot_error": error,
        "what_a_snapshot_can_show": [
            "current expirations", "bid-ask spreads", "open interest", "volume",
            "implied volatility if the vendor included it",
        ],
        "what_would_be_required_to_claim_a_result": (
            "A historical chain with bids, asks, and greeks, joined without look-ahead "
            "to the underlying signal, with fills at the ask for buys and the bid for sells."
        ),
    }


def try_yahoo_snapshot(fetcher: Callable[[], dict] | None = None) -> dict:
    """Call ``fetcher`` if provided. Never invent a chain."""
    if fetcher is None:
        return options_report(error="no options snapshot was requested")
    try:
        snap = fetcher()
    except Exception as exc:  # a failed free fetch is a data result
        return options_report(error=f"{type(exc).__name__}: {exc}")
    if not isinstance(snap, dict):
        return options_report(error="snapshot was not a dict")
    return options_report(snapshot=snap)
