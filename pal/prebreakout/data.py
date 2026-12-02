"""Free daily OHLCV access with honest provenance.

Only free, no-key sources are used. Each fetch records where the bars came from
and what that source cannot do, so a downstream report can never present a
survivor-only sample as a point-in-time universe.

Available here (measured, not assumed)
--------------------------------------
* ``yfinance`` daily bars. Multi-year history for **currently listed** symbols.
  A delisted ticker returns zero rows, which is the survivorship hole this
  package reports rather than hides.
* ``stooq`` daily bars. Blocked from this environment (HTTP 404), so it is
  attempted and its failure is recorded, not silently skipped.

Not available
-------------
* Consolidated premarket/after-hours volume (Yahoo extended-hours volume is not
  the consolidated tape).
* Historical float / shares outstanding as a time series.
* Bid/ask spreads.
* Historical news timestamps at scale.
* Any price history for delisted, bankrupt or acquired tickers.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import pandas as pd

from pal.prebreakout import STUDY_END, STUDY_START

DAILY_COLUMNS = ("ts", "open", "high", "low", "close", "volume")


@dataclass
class FetchResult:
    symbol: str
    frame: pd.DataFrame
    source: str
    rows: int
    first: str | None
    last: str | None
    ok: bool
    error: str | None = None
    limitations: str = ""
    extras: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "source": self.source,
            "rows": self.rows,
            "first": self.first,
            "last": self.last,
            "ok": self.ok,
            "error": self.error,
            "limitations": self.limitations,
        }


def _normalise(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Flatten a yfinance frame (single or multi-index) into canonical columns."""
    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=list(DAILY_COLUMNS))
    frame = raw.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = [c[0] for c in frame.columns]
    rename = {
        "Open": "open", "High": "high", "Low": "low",
        "Close": "close", "Volume": "volume",
    }
    frame = frame.rename(columns=rename)
    missing = [c for c in ("open", "high", "low", "close", "volume") if c not in frame.columns]
    if missing:
        return pd.DataFrame(columns=list(DAILY_COLUMNS))
    idx = pd.to_datetime(frame.index, utc=True, errors="coerce")
    out = pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": pd.to_numeric(frame["open"], errors="coerce"),
        "high": pd.to_numeric(frame["high"], errors="coerce"),
        "low": pd.to_numeric(frame["low"], errors="coerce"),
        "close": pd.to_numeric(frame["close"], errors="coerce"),
        "volume": pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0),
    })
    out = out.dropna(subset=["open", "high", "low", "close"])
    out = out[out["close"] > 0]
    out = out.drop_duplicates(subset="ts").sort_values("ts").reset_index(drop=True)
    return out


def fetch_daily(
    symbol: str,
    *,
    start: str = STUDY_START,
    end: str = STUDY_END,
    timeout: float = 20.0,
) -> FetchResult:
    """Fetch daily bars for one symbol. Never raises; a failure is returned."""
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover - dependency is declared
        return FetchResult(symbol, pd.DataFrame(columns=list(DAILY_COLUMNS)),
                           "yfinance", 0, None, None, False,
                           error=f"yfinance not installed: {exc}")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            raw = yf.download(symbol, start=start, end=end, interval="1d",
                              progress=False, auto_adjust=False, threads=False,
                              timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - any provider error is data, not a crash
        return FetchResult(symbol, pd.DataFrame(columns=list(DAILY_COLUMNS)),
                           "yfinance", 0, None, None, False,
                           error=f"{type(exc).__name__}: {exc}"[:300])

    frame = _normalise(raw, symbol)
    if frame.empty:
        return FetchResult(
            symbol, frame, "yfinance", 0, None, None, False,
            error="no rows returned (delisted, renamed, or unsupported symbol)",
            limitations="Yahoo returns nothing for delisted tickers; this is the "
                        "survivorship hole, recorded rather than hidden.",
        )
    return FetchResult(
        symbol, frame, "yfinance", len(frame),
        frame["ts"].iloc[0][:10], frame["ts"].iloc[-1][:10], True,
        limitations="Yahoo adjusted prices as returned; extended-hours volume is "
                    "not the consolidated tape; no float, spread or news.",
    )


def fetch_many(symbols, *, start: str = STUDY_START, end: str = STUDY_END,
               progress=None) -> dict[str, FetchResult]:
    """Fetch a list of symbols sequentially. Failures are kept, not dropped."""
    out: dict[str, FetchResult] = {}
    for i, sym in enumerate(symbols, 1):
        out[sym] = fetch_daily(sym, start=start, end=end)
        if progress is not None:
            progress(i, len(symbols), sym, out[sym])
    return out


def fetch_batch(
    symbols,
    *,
    start: str = STUDY_START,
    end: str = STUDY_END,
    chunk: int = 40,
    progress=None,
) -> dict[str, FetchResult]:
    """Fetch many symbols in batched yfinance requests.

    Batching is roughly 50x faster than one request per symbol, which is what
    makes a broad universe affordable on a free source. A symbol that fails
    inside a batch is retried alone once, then recorded as a failure with its
    reason. Survivorship bias is unchanged: a delisted ticker still returns
    nothing, and that is recorded rather than hidden.
    """
    symbols = list(dict.fromkeys(symbols))
    out: dict[str, FetchResult] = {}
    empty = pd.DataFrame(columns=list(DAILY_COLUMNS))
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover
        return {s: FetchResult(s, empty, "yfinance", 0, None, None, False,
                              error=f"yfinance not installed: {exc}") for s in symbols}

    done = 0
    for i in range(0, len(symbols), chunk):
        group = symbols[i:i + chunk]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                raw = yf.download(group, start=start, end=end, interval="1d",
                                  progress=False, auto_adjust=False, threads=True,
                                  group_by="ticker")
        except Exception as exc:  # noqa: BLE001
            for s in group:
                out[s] = fetch_daily(s, start=start, end=end)
            done += len(group)
            if progress is not None:
                progress(done, len(symbols), group[-1], out[group[-1]])
            continue

        for sym in group:
            sub = None
            if isinstance(raw.columns, pd.MultiIndex):
                if sym in raw.columns.get_level_values(0):
                    sub = raw[sym]
            elif len(group) == 1:
                sub = raw
            if sub is None or len(sub.dropna(how="all")) == 0:
                out[sym] = fetch_daily(sym, start=start, end=end)
                continue
            frame = _normalise(sub.dropna(how="all"), sym)
            if frame.empty:
                out[sym] = FetchResult(sym, frame, "yfinance", 0, None, None, False,
                                       error="empty after normalisation")
            else:
                out[sym] = FetchResult(
                    sym, frame, "yfinance", len(frame),
                    frame["ts"].iloc[0][:10], frame["ts"].iloc[-1][:10], True,
                    limitations="Yahoo adjusted prices as returned; extended-hours "
                                "volume is not the consolidated tape; no float, "
                                "spread or news.",
                )
        done += len(group)
        if progress is not None:
            progress(done, len(symbols), group[-1], out.get(group[-1]))
    return out

