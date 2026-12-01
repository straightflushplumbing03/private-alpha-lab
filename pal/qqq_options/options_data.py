"""QQQ option data: what is real, what is stale, and what is missing.

This module is the only place that touches an option chain. Its job is to say
the truth about that chain. Every contract carries:

* its quoted bid and ask, exactly as received, with no filling-in of zeros,
* a quote-quality verdict (``quoted`` / ``zero_bid`` / ``no_quote``),
* the age of the last trade, so staleness is visible,
* the spread in dollars and in percent of mid.

A contract whose bid and ask are both zero is *unquotable*. It is kept in the
record and flagged, never priced, never filled. A mid computed from 0/0 is not a
price and this module will not produce one.

Historical chains
-----------------
None are available. Yahoo serves a current snapshot only. There is no free
archive of historical option quotes, so a historical option backtest is
impossible here and the gap is reported rather than worked around.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from pal.qqq_options import UNDERLYING

# A quote older than this many minutes is flagged stale for intraday use.
STALE_QUOTE_MINUTES = 15
# A spread wider than this fraction of mid is considered untradeable.
MAX_SPREAD_PCT_OF_MID = 0.25
# Minimum open interest for a contract to be considered liquid.
MIN_OPEN_INTEREST = 100
# Minimum contract volume for the session.
MIN_CONTRACT_VOLUME = 10

DATA_GAPS = (
    "No historical option chain archive is available from any free source, so a "
    "historical option backtest cannot be run here.",
    "The current snapshot's bid and ask are mostly zero; a zero bid or zero ask "
    "is recorded as unquotable and is never filled.",
    "Open interest is frequently zero in the free snapshot, so contract "
    "liquidity cannot be confirmed from it.",
    "Implied volatility from the free snapshot is frequently a placeholder "
    "(0.00001), so it is not used as a filter input.",
    "Per-contract historical greeks (delta, gamma, theta, vega) are not "
    "available; greeks are not fabricated.",
    "Intraday option bid/ask time series do not exist here; quote staleness can "
    "only be judged from the last-trade timestamp of a single snapshot.",
)


@dataclass
class Contract:
    """One option contract, with its quote quality made explicit."""

    symbol: str
    expiry: str
    strike: float
    right: str                    # "call" or "put"
    bid: float
    ask: float
    last_price: float
    volume: float
    open_interest: float
    implied_volatility: float
    last_trade_utc: str | None
    dte: int | None = None
    quality: str = "no_quote"
    spread: float | None = None
    spread_pct: float | None = None
    mid: float | None = None
    stale_minutes: float | None = None
    tradable: bool = False
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _quality(bid: float, ask: float) -> str:
    if bid > 0 and ask > 0 and ask >= bid:
        return "quoted"
    if bid == 0 and ask > 0:
        return "zero_bid"
    if ask == 0 and bid > 0:
        return "zero_ask"
    return "no_quote"


def _minutes_since(ts: str | None, now: datetime) -> float | None:
    if not ts:
        return None
    try:
        t = pd.to_datetime(ts, utc=True).to_pydatetime()
    except Exception:  # noqa: BLE001
        return None
    return round((now - t).total_seconds() / 60.0, 1)


def classify_contract(
    symbol: str, expiry: str, strike: float, right: str, row: dict,
    *,
    now: datetime | None = None,
    dte: int | None = None,
) -> Contract:
    """Turn a raw chain row into a Contract with an explicit tradability verdict.

    The only inputs are the raw fields. Nothing is imputed. A row with no bid and
    no ask becomes ``quality='no_quote'`` with ``tradable=False``, and any code
    that tries to fill it will be refused by ``fills``.
    """
    now = now or datetime.now(timezone.utc)
    bid = float(row.get("bid") or 0.0)
    ask = float(row.get("ask") or 0.0)
    last = float(row.get("lastPrice") or 0.0)
    vol = float(row.get("volume") or 0.0)
    oi = float(row.get("openInterest") or 0.0)
    iv = float(row.get("impliedVolatility") or 0.0)
    last_trade = row.get("lastTradeDate")
    last_trade_str = None
    if last_trade is not None and not pd.isna(last_trade):
        try:
            last_trade_str = pd.to_datetime(last_trade, utc=True).isoformat()
        except Exception:  # noqa: BLE001
            last_trade_str = None

    q = _quality(bid, ask)
    mid = round((bid + ask) / 2.0, 4) if q == "quoted" else None
    spread = round(ask - bid, 4) if q == "quoted" else None
    spread_pct = round((ask - bid) / mid, 4) if (mid and mid > 0) else None
    stale = _minutes_since(last_trade_str, now)

    reasons: list[str] = []
    tradable = True
    if q != "quoted":
        tradable = False
        reasons.append(f"quote quality is {q}: no usable two-sided market")
    if stale is not None and stale > STALE_QUOTE_MINUTES:
        reasons.append(f"last trade {stale:.0f} minutes ago (stale)")
        tradable = False
    if spread_pct is not None and spread_pct > MAX_SPREAD_PCT_OF_MID:
        reasons.append(f"spread is {spread_pct*100:.0f}% of mid (too wide)")
        tradable = False
    if oi < MIN_OPEN_INTEREST:
        reasons.append(f"open interest {oi:.0f} below {MIN_OPEN_INTEREST}")
        tradable = False
    if vol < MIN_CONTRACT_VOLUME:
        reasons.append(f"volume {vol:.0f} below {MIN_CONTRACT_VOLUME}")
        tradable = False

    return Contract(
        symbol=symbol, expiry=expiry, strike=float(strike), right=right,
        bid=bid, ask=ask, last_price=last, volume=vol, open_interest=oi,
        implied_volatility=iv, last_trade_utc=last_trade_str, dte=dte,
        quality=q, spread=spread, spread_pct=spread_pct, mid=mid,
        stale_minutes=stale, tradable=tradable, reasons=reasons,
    )


@dataclass
class ChainSnapshot:
    underlying: str
    expiry: str
    retrieved_utc: str
    contracts: list[Contract] = field(default_factory=list)
    spot: float | None = None
    error: str | None = None

    def quoted(self) -> list[Contract]:
        return [c for c in self.contracts if c.quality == "quoted"]

    def tradable(self) -> list[Contract]:
        return [c for c in self.contracts if c.tradable]

    def to_dict(self) -> dict:
        return {
            "underlying": self.underlying, "expiry": self.expiry,
            "retrieved_utc": self.retrieved_utc, "spot": self.spot,
            "contracts": len(self.contracts),
            "quoted": len(self.quoted()),
            "tradable": len(self.tradable()),
            "error": self.error,
            "quality_counts": _counts(self.contracts),
        }


def _counts(contracts: list[Contract]) -> dict:
    out: dict[str, int] = {}
    for c in contracts:
        out[c.quality] = out.get(c.quality, 0) + 1
    return out


def fetch_chain(expiry: str, *, underlying: str = UNDERLYING,
                now: datetime | None = None) -> ChainSnapshot:
    """Fetch one expiry's chain and classify every contract.

    Never raises for a provider failure: the failure is returned as an error on
    the snapshot, so a caller can report the gap instead of crashing.
    """
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat()
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover
        return ChainSnapshot(underlying, expiry, stamp, error=f"yfinance missing: {exc}")

    try:
        tk = yf.Ticker(underlying)
        chain = tk.option_chain(expiry)
        spot = None
        try:
            spot = float(tk.fast_info.get("lastPrice") or 0) or None
        except Exception:  # noqa: BLE001
            spot = None
    except Exception as exc:  # noqa: BLE001
        return ChainSnapshot(underlying, expiry, stamp,
                             error=f"{type(exc).__name__}: {exc}"[:200])

    contracts: list[Contract] = []
    for right, frame in (("call", chain.calls), ("put", chain.puts)):
        for _, row in frame.iterrows():
            contracts.append(classify_contract(
                symbol=row.get("contractSymbol", ""), expiry=expiry,
                strike=row.get("strike", 0.0), right=right,
                row=row.to_dict(), now=now))
    return ChainSnapshot(underlying, expiry, stamp, contracts=contracts, spot=spot)


def fetch_expiries(*, underlying: str = UNDERLYING) -> list[str]:
    try:
        import yfinance as yf
        return list(yf.Ticker(underlying).options)
    except Exception:  # noqa: BLE001
        return []


def select_expiries(session: str, *, underlying: str = UNDERLYING) -> dict:
    """Pick the 0DTE and 1-3 DTE expiries available on ``session``.

    Returns what was found and what was missing. A missing 0DTE expiry on a
    non-expiry day is a normal result, not an error.
    """
    all_exps = fetch_expiries(underlying=underlying)
    same_day = [e for e in all_exps if e == session]
    session_dt = pd.to_datetime(session)
    near = []
    for e in all_exps:
        try:
            delta = (pd.to_datetime(e) - session_dt).days
        except Exception:  # noqa: BLE001
            continue
        if 1 <= delta <= 3:
            near.append(e)
    return {
        "underlying": underlying,
        "session": session,
        "all_expiries": all_exps,
        "zero_dte": same_day,
        "one_to_three_dte": near,
        "has_zero_dte": bool(same_day),
        "notes": ([] if same_day else
                  [f"{session} is not an available 0DTE expiry for {underlying}"]),
    }


def quote_readiness(snapshots: list[ChainSnapshot]) -> dict:
    """Summarise whether the available quotes can support a real fill study."""
    total = sum(len(s.contracts) for s in snapshots)
    quoted = sum(len(s.quoted()) for s in snapshots)
    tradable = sum(len(s.tradable()) for s in snapshots)
    return {
        "expiries_checked": len(snapshots),
        "contracts": total,
        "quoted": quoted,
        "tradable": tradable,
        "can_price_a_trade": tradable > 0,
        "verdict": ("quoted contracts exist; a live paper fill is possible"
                    if tradable > 0 else
                    "no tradable contract: option P&L cannot be measured; "
                    "shadow monitoring only"),
        "gaps": list(DATA_GAPS),
    }
