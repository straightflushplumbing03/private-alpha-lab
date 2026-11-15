"""Yahoo Finance adapter (via the free ``yfinance`` package).

Free, no API key. Covers US equities and index futures (MNQ, MES, NQ, ES, ...),
daily and intraday OHLCV, optional float, optional premarket/extended-hours bars
and an optional benchmark close for relative-strength features.

This source is **unofficial**: ``yfinance`` scrapes Yahoo's undocumented
endpoints. There is no SLA, the terms of use are ambiguous, and the format can
change without notice. It is suitable for private research only and must not be
redistributed or used commercially. The provenance says all of this explicitly,
and the adapter never claims more coverage than it actually returned.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from pal.data.base import MarketData, Provenance
from pal.data.calendar import sessions_for
from pal.data.futures import contract_for, roll_schedule
from pal.data.quality import completeness, validate

# Yahoo futures roots are addressed with a "=F" suffix.
_FUTURES_ROOTS = {
    "MNQ", "MES", "NQ", "ES", "YM", "RTY", "MYM", "M2K",
    "CL", "GC", "SI", "NG", "ZB", "ZN", "6E", "6J",
}

_INTERVAL_MAP = {
    "1m": "1m", "2m": "2m", "5m": "5m", "15m": "15m", "30m": "30m",
    "60m": "60m", "1h": "1h", "90m": "90m", "1d": "1d", "1day": "1d",
    "1wk": "1wk", "1w": "1wk",
}

# Yahoo caps intraday history. Used only as a fallback when a start/end request
# comes back empty.
_MAX_INTRADAY_PERIOD = {"1m": "7d", "2m": "60d", "5m": "60d", "15m": "60d",
                        "30m": "60d", "60m": "730d", "1h": "730d", "90m": "60d"}

_LICENSE = (
    "Yahoo Finance via the unofficial yfinance package — no API key, no SLA, "
    "ambiguous terms. Private research use only; NOT licensed for redistribution "
    "or commercial use. Verify Yahoo's terms before relying on it."
)


def map_symbol(symbol: str) -> str:
    """Map a platform symbol to Yahoo's ticker form."""
    s = symbol.strip().upper()
    if not s:
        raise ValueError("empty symbol")
    if s.endswith("=F") or s.startswith("^") or "." in s or "-" in s:
        return s
    if s in _FUTURES_ROOTS:
        return f"{s}=F"
    return s


def is_futures_symbol(symbol: str) -> bool:
    s = symbol.strip().upper()
    return s.endswith("=F") or s in _FUTURES_ROOTS


@dataclass
class YfinanceAdapter:
    """Free equities/futures data via Yahoo Finance."""

    name: str = "yfinance"
    include_float: bool = False
    include_premarket: bool = False
    benchmark: str | None = None
    timeout: float = 30.0
    _yf: object = field(default=None, repr=False, compare=False)

    def _module(self):
        if self._yf is not None:
            return self._yf
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "the yfinance adapter needs the 'yfinance' package; install it "
                "with `pip install yfinance`") from exc
        self._yf = yf
        return yf

    def fetch(self, symbol: str, *, interval: str = "1d",
              start: str = "2024-01-01", end: str = "2024-03-01") -> MarketData:
        yf = self._module()
        yf_interval = _INTERVAL_MAP.get(interval)
        if yf_interval is None:
            raise ValueError(f"unsupported interval for yfinance: {interval}")
        ticker = map_symbol(symbol)

        raw = self._download(yf, ticker, yf_interval, start, end)
        if raw is None or raw.empty:
            raise ValueError(
                f"yfinance returned no data for {symbol} ({ticker}) "
                f"{interval} {start}..{end}")
        frame = self._normalize(raw)
        if frame.empty:
            raise ValueError(f"no usable rows for {symbol} after normalization")

        asset_class = "futures" if is_futures_symbol(ticker) else "equity"
        limitations = [("Yahoo Finance via the unofficial yfinance package. "
                        "Unofficial, no SLA, ambiguous terms; private research "
                        "use only, not for redistribution.")]
        session_label = "futures_cme" if asset_class == "futures" else "equity_regular"

        # Extended-hours bars, when requested, break the regular-session grid.
        if self.include_premarket:
            frame = self._add_premarket_column(frame)
            session_label = ("futures_cme" if asset_class == "futures"
                             else "equity_extended")
            limitations.append(
                "Extended-hours (premarket/after-hours) bars are included; "
                "liquidity and spreads there differ materially from the regular "
                "session.")
        else:
            frame["premarket_volume"] = 0.0

        if self.include_float:
            flt = self._fetch_float(yf, ticker)
            if flt is not None:
                frame["float"] = float(flt)
                frame["float_point_in_time"] = 0
                limitations.append(
                    "Float is the CURRENT value from Yahoo, applied to every bar; "
                    "it is not point-in-time and is wrong for historical bars "
                    "after share-count changes.")
            else:
                limitations.append("Float was requested but Yahoo did not provide it.")

        if self.benchmark:
            frame = self._attach_benchmark(yf, frame, self.benchmark, yf_interval,
                                           start, end)
            if "benchmark_close" in frame.columns:
                limitations.append(
                    f"benchmark_close is {self.benchmark} aligned by timestamp; "
                    "it is a proxy, not a sector-matched index.")

        # Futures contract metadata: the tick size and multiplier that turn a
        # price move into currency, plus the approximate roll schedule. Yahoo
        # serves a continuous front-month series, so rolls are recorded here
        # rather than applied (the adapter never claims to have stitched them).
        contract_info = None
        if asset_class == "futures":
            c = contract_for(symbol)
            if c is not None:
                contract_info = c.to_dict()
                contract_info["roll_schedule"] = roll_schedule(
                    c.root, date.fromisoformat(start), date.fromisoformat(end))
                limitations.append(
                    "Prices are Yahoo's continuous front-month series; contract "
                    "rolls are NOT stitched or adjusted, so small discontinuities "
                    "appear at each roll. Contract specs are the standard CME "
                    "values recorded in pal/data/futures.py, not a live rulebook.")
            else:
                limitations.append(
                    f"No contract specification is recorded for futures root "
                    f"{symbol}; P&L is treated as 1 unit per point until one is added.")

        # Session-aware completeness only where the grid is well defined. Daily
        # and weekly bars are validated against a business-day calendar instead;
        # an intraday session window would wrongly flag each daily bar as a gap.
        daily = interval in {"1d", "1day", "1wk", "1w"}
        if daily or session_label == "equity_extended":
            rep = validate(frame, interval=interval)
        else:
            sessions = sessions_for(asset_class, session_label, start, end)
            rep = validate(frame, interval=interval, sessions=sessions)

        normalized_hash = hashlib.sha256(
            "\n".join(frame["ts"].astype(str) + frame["close"].astype(str))
            .encode()).hexdigest()

        if asset_class == "futures":
            corp_action = ("unadjusted_continuous: Yahoo front-month series, "
                           "contract rolls NOT stitched or adjusted")
        else:
            corp_action = "Yahoo-adjusted prices as returned (not verified)"

        prov = Provenance(
            source="yfinance",
            symbol=symbol.upper(),
            asset_class=asset_class,
            interval=interval,
            provider="yfinance",
            adapter_version="yfinance-1",
            source_timestamp=str(frame["ts"].iloc[-1]),
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=str(frame["ts"].iloc[0]),
            coverage_end=str(frame["ts"].iloc[-1]),
            requested_start=start, requested_end=end,
            session=session_label,
            exchange_tz="exchange local (converted to UTC)",
            row_count=len(frame),
            missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license=_LICENSE,
            limitations=" ".join(limitations),
            warnings="; ".join(rep.warnings),
            corporate_action=corp_action,
            normalized_hash=normalized_hash,
            version="yfinance-1",
        )
        return MarketData(frame=frame, provenance=prov,
                          extras={"quality": rep.to_dict(),
                                  "contract": contract_info})

    # -- internals -------------------------------------------------------
    def _download(self, yf, ticker: str, interval: str, start: str, end: str):
        kwargs = dict(interval=interval, auto_adjust=False, progress=False,
                      prepost=self.include_premarket, threads=False)
        try:
            raw = yf.download(ticker, start=start, end=end, **kwargs)
        except Exception:
            raw = None
        if raw is None or len(raw) == 0:
            period = _MAX_INTRADAY_PERIOD.get(interval)
            if period:
                try:
                    raw = yf.download(ticker, period=period, **kwargs)
                except Exception:
                    return None
        return raw

    @staticmethod
    def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
        df = raw.copy()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] for c in df.columns]
        df = df.reset_index()
        # Yahoo names the time column "Datetime" (intraday) or "Date" (daily).
        tcol = next((c for c in ("Datetime", "Date", "index") if c in df.columns),
                    df.columns[0])
        out = pd.DataFrame()
        out["ts"] = pd.to_datetime(df[tcol], utc=True).dt.strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        for col in ("open", "high", "low", "close", "volume"):
            src = next((c for c in df.columns if str(c).lower() == col), None)
            if src is None:
                raise ValueError(f"yfinance frame missing {col}")
            out[col] = pd.to_numeric(df[src], errors="coerce")
        out = out.dropna(subset=["ts", "open", "high", "low", "close"])
        out["volume"] = out["volume"].fillna(0.0)
        return out.reset_index(drop=True)

    @staticmethod
    def _add_premarket_column(frame: pd.DataFrame) -> pd.DataFrame:
        """Tag per-bar premarket volume and the causal session cumulative.

        ``premarket_volume`` stays the bar's own premarket volume (0 outside
        04:00–09:30 America/New_York) because callers sum that column.
        ``premarket_volume_cum`` is the running sum of those bars within the
        session as of this bar. Later premarket bars are not included.
        """
        from pal.data.sessions import PREMARKET_OPEN, REGULAR_OPEN, minute_et, session_id

        ts = pd.to_datetime(frame["ts"], utc=True)
        minutes = minute_et(ts)
        premarket = (minutes >= PREMARKET_OPEN) & (minutes < REGULAR_OPEN)
        frame = frame.copy()
        per_bar = np.where(premarket.to_numpy(), frame["volume"].to_numpy(dtype=float), 0.0)
        frame["premarket_volume"] = per_bar
        frame["premarket_volume_cum"] = (
            pd.Series(per_bar, index=frame.index)
            .groupby(session_id(ts).to_numpy())
            .cumsum()
            .to_numpy()
        )
        return frame

    @staticmethod
    def _fetch_float(yf, ticker: str):
        try:
            info = yf.Ticker(ticker).info
        except Exception:
            return None
        for key in ("floatShares", "sharesOutstanding"):
            val = info.get(key) if isinstance(info, dict) else None
            if val:
                return float(val)
        return None

    def _attach_benchmark(self, yf, frame: pd.DataFrame, benchmark: str,
                          interval: str, start: str, end: str) -> pd.DataFrame:
        raw = self._download(yf, map_symbol(benchmark), interval, start, end)
        if raw is None or raw.empty:
            return frame
        bench = self._normalize(raw)[["ts", "close"]].rename(
            columns={"close": "benchmark_close"})
        # merge_asof needs a numeric/datetime key; the stored ts is a string.
        left = frame.copy()
        left["_tsdt"] = pd.to_datetime(left["ts"], utc=True)
        bench["_tsdt"] = pd.to_datetime(bench["ts"], utc=True)
        merged = pd.merge_asof(
            left.sort_values("_tsdt"),
            bench[["_tsdt", "benchmark_close"]].sort_values("_tsdt"),
            on="_tsdt", direction="backward").drop(columns=["_tsdt"])
        return merged.reset_index(drop=True)
