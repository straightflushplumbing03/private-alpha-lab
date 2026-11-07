"""Data quality validation.

Checks that run before any dataset is admitted to the platform. The point is to
surface problems (gaps, bad OHLC relationships, duplicates, stale prices,
suspicious volume, timezone errors) rather than to silently repair them.

Session-aware completeness
--------------------------
A simple "expected bars = elapsed minutes / interval" estimate is wrong for any
market with a session: an equities feed has no bars overnight, and a futures
feed has a Sunday open and a daily maintenance break. ``validate`` therefore
accepts an optional list of trading-session windows (in UTC) and only counts
missing bars *inside* those windows. When no calendar is supplied the gap count
is reported as an estimate and the report says so.

Distinguishing zero volume from missing bars
--------------------------------------------
A bar with volume 0 is a real observation (no trade printed). A missing bar is
an absence of an observation. The report counts them separately so a quiet name
is never mistaken for a broken feed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from pal.data.base import REQUIRED_COLUMNS


@dataclass
class QualityReport:
    ok: bool = True
    rows: int = 0
    missing_bars: int = 0
    duplicate_ts: int = 0
    null_cells: int = 0
    bad_ohlc: int = 0
    non_positive_prices: int = 0
    negative_volume: int = 0
    zero_volume_bars: int = 0
    stale_prices: int = 0
    suspicious_volume: int = 0
    out_of_session_bars: int = 0
    calendar_used: bool = False
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "rows": self.rows,
            "missing_bars": self.missing_bars,
            "duplicate_ts": self.duplicate_ts,
            "null_cells": self.null_cells,
            "bad_ohlc": self.bad_ohlc,
            "non_positive_prices": self.non_positive_prices,
            "negative_volume": self.negative_volume,
            "zero_volume_bars": self.zero_volume_bars,
            "stale_prices": self.stale_prices,
            "suspicious_volume": self.suspicious_volume,
            "out_of_session_bars": self.out_of_session_bars,
            "calendar_used": self.calendar_used,
            "issues": self.issues,
            "warnings": self.warnings,
        }


def validate(frame: pd.DataFrame, *, interval: str,
             sessions: list[tuple[str, str]] | None = None) -> QualityReport:
    """Validate a bar frame.

    ``sessions`` is an optional list of (start_iso, end_iso) UTC windows that
    define when the market is open. When supplied, missing-bar counting and the
    out-of-session check use it.
    """
    rep = QualityReport(rows=len(frame))
    if frame.empty:
        rep.ok = False
        rep.issues.append("empty dataset")
        return rep

    for col in REQUIRED_COLUMNS:
        if col not in frame.columns:
            rep.ok = False
            rep.issues.append(f"missing column {col}")
    if not rep.ok:
        return rep

    rep.null_cells = int(frame[REQUIRED_COLUMNS].isna().sum().sum())
    if rep.null_cells:
        rep.issues.append(f"{rep.null_cells} null cells in OHLCV")

    ts = pd.to_datetime(frame["ts"], utc=True, errors="coerce")
    if ts.isna().any():
        rep.issues.append("unparseable timestamps")
        rep.ok = False
    rep.duplicate_ts = int(ts.duplicated().sum())
    if rep.duplicate_ts:
        rep.issues.append(f"{rep.duplicate_ts} duplicate timestamps")

    hi, lo, op, cl = frame["high"], frame["low"], frame["open"], frame["close"]
    bad = (hi < lo) | (hi < op) | (hi < cl) | (lo > op) | (lo > cl)
    rep.bad_ohlc = int(bad.sum())
    if rep.bad_ohlc:
        rep.issues.append(f"{rep.bad_ohlc} bars violate OHLC ordering")

    rep.non_positive_prices = int((frame[["open", "high", "low", "close"]] <= 0).any(axis=1).sum())
    if rep.non_positive_prices:
        rep.issues.append(f"{rep.non_positive_prices} bars with non-positive price")

    rep.negative_volume = int((frame["volume"] < 0).sum())
    if rep.negative_volume:
        rep.issues.append(f"{rep.negative_volume} bars with negative volume")

    # Zero volume is a real observation (no trade), not a gap. Count it but do
    # not fail the dataset for it.
    rep.zero_volume_bars = int((frame["volume"] == 0).sum())
    if rep.zero_volume_bars:
        rep.warnings.append(f"{rep.zero_volume_bars} bars with zero volume (no trade printed)")

    # Stale prices: an unchanged close for many consecutive bars usually means a
    # stalled feed or a non-trading name, not a real market.
    unchanged = (cl.diff() == 0)
    run = unchanged.astype(int).groupby((~unchanged).cumsum()).cumsum()
    rep.stale_prices = int((run >= 5).sum())
    if rep.stale_prices:
        rep.warnings.append(f"{rep.stale_prices} bars in runs of >=5 identical closes (possible stale feed)")

    # Suspicious volume: an extreme outlier versus the rolling median.
    vol = frame["volume"].astype(float)
    med = vol.rolling(20, min_periods=5).median()
    rep.suspicious_volume = int(((med > 0) & (vol > med * 100)).sum())
    if rep.suspicious_volume:
        rep.warnings.append(f"{rep.suspicious_volume} bars with volume >100x the rolling median")

    # Session awareness.
    if sessions:
        rep.calendar_used = True
        in_session = _in_sessions(ts, sessions)
        rep.out_of_session_bars = int((~in_session & ts.notna()).sum())
        if rep.out_of_session_bars:
            rep.warnings.append(f"{rep.out_of_session_bars} bars outside declared sessions")
        rep.missing_bars = _count_gaps_in_sessions(ts, interval, sessions)
    else:
        rep.missing_bars = _count_gaps(ts, interval)

    if rep.duplicate_ts or rep.null_cells or rep.bad_ohlc or rep.non_positive_prices:
        rep.ok = False
    return rep


_INTERVAL_MINUTES = {
    "1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60, "1h": 60,
    "1d": 1440, "1day": 1440,
}


def _count_gaps(ts: pd.Series, interval: str) -> int:
    """Count missing bars assuming a regular grid (estimate without a calendar)."""
    minutes = _INTERVAL_MINUTES.get(interval)
    if minutes is None or len(ts) < 2:
        return 0
    ordered = ts.dropna().sort_values()
    if minutes >= 1440:
        # Daily bars: count missing US business days in the covered span,
        # excluding weekends and known holidays, rather than every calendar day.
        from pal.data.calendar import is_us_market_holiday
        span = pd.bdate_range(ordered.iloc[0].normalize(), ordered.iloc[-1].normalize())
        expected = sum(1 for d in span if not is_us_market_holiday(d.date()))
        present = ordered.dt.normalize().nunique()
        return max(0, expected - present)
    deltas = ordered.diff().dropna().dt.total_seconds() / 60.0
    gaps = (deltas / minutes).round() - 1
    gaps = gaps[gaps > 0]
    return int(gaps.sum())


def _in_sessions(ts: pd.Series, sessions: list[tuple[str, str]]) -> pd.Series:
    mask = pd.Series(False, index=ts.index)
    for start, end in sessions:
        s = pd.Timestamp(start, tz="UTC")
        e = pd.Timestamp(end, tz="UTC")
        mask |= (ts >= s) & (ts <= e)
    return mask


def _count_gaps_in_sessions(ts: pd.Series, interval: str,
                            sessions: list[tuple[str, str]]) -> int:
    """Count expected-but-absent bars inside declared sessions only."""
    minutes = _INTERVAL_MINUTES.get(interval)
    if minutes is None:
        return 0
    present = set(ts.dropna())
    expected = 0
    for start, end in sessions:
        grid = pd.date_range(start=start, end=end, freq=f"{minutes}min", tz="UTC")
        expected += sum(1 for t in grid if t not in present)
    return int(expected)


def completeness(rows: int, missing: int) -> float:
    denom = rows + missing
    if denom <= 0:
        return 0.0
    return round(rows / denom, 6)
