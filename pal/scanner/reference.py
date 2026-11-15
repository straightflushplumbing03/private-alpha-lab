"""Fill missing scanner inputs from free keyed sources.

Alpaca IEX supplies the bid/ask when the bar frame has none. Finnhub supplies
a share count when the frame has no float column. Both are no-ops when their
keys are unset, and a failed call leaves the check missing rather than raising.
"""
from __future__ import annotations

from pal.scanner.snapshot import SymbolSnapshot


def enrich_snapshot(snap: SymbolSnapshot) -> None:
    if snap.spread_source == "missing" and snap.symbol:
        _quote(snap)
    if snap.float_shares is None and snap.symbol:
        _shares(snap)


def _quote(snap: SymbolSnapshot) -> None:
    from pal.data.alpaca_adapter import configured
    if not configured():
        return
    try:
        from pal.data.alpaca_adapter import AlpacaIexAdapter
        quote = AlpacaIexAdapter().latest_quote(snap.symbol)
    except Exception as exc:
        snap.warnings.append(f"Alpaca IEX quote unavailable: {type(exc).__name__}")
        return
    mid = (quote.bid + quote.ask) / 2.0
    snap.bid = quote.bid
    snap.ask = quote.ask
    snap.spread_abs = quote.spread
    snap.spread_pct = (quote.spread / mid) if mid else None
    snap.spread_source = "alpaca_iex"


def _shares(snap: SymbolSnapshot) -> None:
    from pal.data.finnhub_free import configured
    if not configured():
        return
    try:
        from pal.data.finnhub_free import share_count
        row = share_count(snap.symbol)
    except Exception as exc:
        snap.warnings.append(f"Finnhub share count unavailable: {type(exc).__name__}")
        return
    snap.float_shares = float(row["shares"])
    snap.float_source = str(row["kind"])
    if row["kind"] != "float":
        snap.warnings.append(
            "Finnhub supplied shares outstanding, not free float; "
            "the float check uses that share count"
        )
