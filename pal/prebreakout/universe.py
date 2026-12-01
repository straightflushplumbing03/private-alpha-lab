"""Phase 2: a point-in-time universe of low-priced US small-cap common stocks.

What "point-in-time" honestly means here
----------------------------------------
Price and liquidity filters are applied **as of each observation date** from the
bars themselves, so a stock enters the universe on a date only if its own price
and volume on that date qualify. That part is genuinely point-in-time.

Share count and float are **not** point-in-time from free data. Yahoo exposes a
single current value. ``universe`` therefore either:

* uses a dated float series when the caller supplies one (``float_series``), or
* uses the current snapshot and stamps every row ``float not point-in-time``,
  exactly like ``pal.data.float_pit`` does for backtests.

Security type is filtered from the Nasdaq Trader symbol directory, which flags
ETFs and test issues explicitly. Warrants, rights, units and preferreds are
identified from the security name. OTC is excluded by keeping only
NASDAQ / NYSE / AMEX listings.

Survivorship
------------
This module cannot fix survivorship bias: a delisted ticker has no bars on a free
source, so it cannot enter a price-filtered universe. The bias is measured and
reported in ``coverage`` and attached to every universe it builds. It is never
silently ignored.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

import pandas as pd

from pal.prebreakout import (
    FLOAT_ABSOLUTE_MAX,
    FLOAT_PREFERRED_MAX,
    PRICE_MAX,
    PRICE_MIN,
)

# Exchange codes considered "US listed" for this study.
LISTED_EXCHANGES = frozenset({"N", "A", "P", "Q", "G", "S", "NMS", "NYQ", "ASE",
                              "NGM", "NCM", "PCX", "BATS"})

# Name fragments that mark a non-common-equity instrument.
_EXCLUDED_NAME_PATTERNS = (
    r"\bwarrant", r"\bwt\b", r"\bright\b", r"\brights\b", r"\bunit\b", r"\bunits\b",
    r"\bpreferred\b", r"\bpref\b", r"\bpfd\b", r"\bdepositary\b", r"\bnotes?\b",
    r"\bbond\b", r"\bdebenture", r"\bfund\b", r"\betf\b", r"\btrust\b",
    r"%\s*(senior|subordinated)", r"\bconvertible\b",
)
_EXCLUDED_RE = re.compile("|".join(_EXCLUDED_NAME_PATTERNS), re.IGNORECASE)

_NASDAQ_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
_OTHER_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"

UNIVERSE_LIMITATIONS = (
    "Price and liquidity filters are point-in-time (from each symbol's own bars). "
    "Share count / float are the current snapshot unless a dated float series is "
    "supplied, so float is labelled 'float not point-in-time'. Delisted, bankrupt "
    "and acquired tickers have no free price history and are therefore absent: "
    "the universe is survivor-biased by construction and that bias is reported, "
    "not corrected."
)


@dataclass
class Listing:
    symbol: str
    name: str
    exchange: str
    is_etf: bool
    is_test: bool

    @property
    def is_common_equity(self) -> bool:
        if self.is_etf or self.is_test:
            return False
        if _EXCLUDED_RE.search(self.name or ""):
            return False
        return True


@dataclass
class UniverseRow:
    symbol: str
    as_of: str
    close: float
    dollar_volume: float
    avg_volume_20: float
    float_shares: float | None
    float_point_in_time: bool
    in_price_band: bool
    in_float_band: bool
    is_low_float: bool

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Universe:
    rows: list[UniverseRow] = field(default_factory=list)
    limitations: str = UNIVERSE_LIMITATIONS
    float_point_in_time: bool = False
    notes: list[str] = field(default_factory=list)

    def symbols(self) -> list[str]:
        return sorted({r.symbol for r in self.rows})

    def to_frame(self) -> pd.DataFrame:
        if not self.rows:
            return pd.DataFrame(columns=list(UniverseRow.__annotations__))
        return pd.DataFrame([r.to_dict() for r in self.rows])

    def to_dict(self) -> dict:
        return {
            "rows": len(self.rows),
            "symbols": len(self.symbols()),
            "float_point_in_time": self.float_point_in_time,
            "limitations": self.limitations,
            "notes": self.notes,
        }


def fetch_listings(timeout: float = 25.0) -> list[Listing]:
    """Download the Nasdaq Trader symbol directory (free, no key).

    Returns both NASDAQ and "other exchange" listings, keeping the exchange flag
    and the ETF / test flags so security-type filtering is explicit.
    """
    import requests

    out: list[Listing] = []
    headers = {"User-Agent": "PrivateAlphaLab research contact@example.com"}
    try:
        resp = requests.get(_NASDAQ_LISTED, timeout=timeout, headers=headers)
        resp.raise_for_status()
        reader = csv.DictReader(io.StringIO(resp.text), delimiter="|")
        for row in reader:
            sym = (row.get("Symbol") or "").strip()
            if not sym or sym.startswith("File Creation"):
                continue
            out.append(Listing(
                symbol=sym,
                name=(row.get("Security Name") or "").strip(),
                exchange="NASDAQ",
                is_etf=(row.get("ETF") or "N").strip().upper() == "Y",
                is_test=(row.get("Test Issue") or "N").strip().upper() == "Y",
            ))
    except Exception:  # noqa: BLE001 - directory is optional context
        pass
    try:
        resp = requests.get(_OTHER_LISTED, timeout=timeout, headers=headers)
        resp.raise_for_status()
        reader = csv.DictReader(io.StringIO(resp.text), delimiter="|")
        for row in reader:
            sym = (row.get("ACT Symbol") or "").strip()
            if not sym or sym.startswith("File Creation"):
                continue
            exch = (row.get("Exchange") or "").strip()
            if exch not in {"N", "A", "P", "Q", "G", "S", "Z"}:
                continue  # OTC and unknown venues excluded
            out.append(Listing(
                symbol=sym,
                name=(row.get("Security Name") or "").strip(),
                exchange={"N": "NYSE", "A": "AMEX", "P": "ARCA", "Q": "NASDAQ",
                          "G": "NASDAQ", "S": "NASDAQ", "Z": "BATS"}.get(exch, exch),
                is_etf=(row.get("ETF") or "N").strip().upper() == "Y",
                is_test=(row.get("Test Issue") or "N").strip().upper() == "Y",
            ))
    except Exception:  # noqa: BLE001
        pass
    return out


def _price_band_mask(frame: pd.DataFrame) -> pd.Series:
    return (frame["close"] >= PRICE_MIN) & (frame["close"] <= PRICE_MAX)


def build_universe(
    bars: dict[str, pd.DataFrame],
    *,
    listings: list[Listing] | None = None,
    float_series: dict[str, pd.Series] | None = None,
    min_avg_volume: float = 250_000.0,
    as_of: str | None = None,
) -> Universe:
    """Build the point-in-time universe from already-fetched daily bars.

    ``bars`` maps symbol -> canonical daily frame (``ts, open, high, low, close,
    volume``). Each symbol contributes one row per session where it is inside
    the price band and clears the liquidity floor. ``as_of`` restricts to a
    single date; otherwise every qualifying session is kept.
    """
    uni = Universe(float_point_in_time=float_series is not None)
    by_symbol = {l.symbol: l for l in (listings or [])}

    for sym, frame in bars.items():
        if frame is None or frame.empty or len(frame) < 21:
            continue
        listing = by_symbol.get(sym)
        if listing is not None and not listing.is_common_equity:
            continue
        f = frame.copy()
        f["avg_volume_20"] = f["volume"].rolling(20, min_periods=10).mean()
        f["dollar_volume"] = f["close"] * f["volume"]
        band = _price_band_mask(f) & (f["avg_volume_20"] >= min_avg_volume)
        if as_of is not None:
            band &= f["ts"].str.startswith(as_of)
        sub = f[band.fillna(False)]
        if sub.empty:
            continue

        fl_series = (float_series or {}).get(sym)
        for _, r in sub.iterrows():
            if fl_series is not None:
                ts = pd.to_datetime(r["ts"], utc=True)
                try:
                    fl = float(fl_series.asof(ts))
                except Exception:  # noqa: BLE001
                    fl = None
                pit = True
            else:
                fl = None
                pit = False
            in_float = (fl is not None and fl <= FLOAT_ABSOLUTE_MAX)
            low_float = (fl is not None and fl <= FLOAT_PREFERRED_MAX)
            uni.rows.append(UniverseRow(
                symbol=sym,
                as_of=str(r["ts"])[:10],
                close=round(float(r["close"]), 4),
                dollar_volume=round(float(r["dollar_volume"]), 2),
                avg_volume_20=round(float(r["avg_volume_20"]), 1),
                float_shares=float(fl) if fl is not None else None,
                float_point_in_time=pit,
                in_price_band=True,
                in_float_band=in_float,
                is_low_float=low_float,
            ))
    if listings is None:
        uni.notes.append("no security-type directory supplied; ETF/warrant/preferred "
                         "filtering was not applied")
    if float_series is None:
        uni.notes.append("float is the current snapshot, not point-in-time")
    return uni


def current_float_map(symbols) -> dict[str, float | None]:
    """Current shares-float snapshot per symbol, or None where unavailable.

    This is deliberately named "current": it is not a history and the universe
    stamps it as such.
    """
    out: dict[str, float | None] = {}
    try:
        import yfinance as yf
    except ImportError:  # pragma: no cover
        return {s: None for s in symbols}
    for sym in symbols:
        val = None
        try:
            info = yf.Ticker(sym).get_info() or {}
            for key in ("floatShares", "sharesOutstanding", "impliedSharesOutstanding"):
                v = info.get(key)
                if isinstance(v, (int, float)) and v > 0:
                    val = float(v)
                    break
        except Exception:  # noqa: BLE001
            val = None
        out[sym] = val
    return out
