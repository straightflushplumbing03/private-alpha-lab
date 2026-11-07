"""Data quality validation.

Checks that run before any dataset is admitted to the platform. The point is
to surface problems (gaps, bad OHLC relationships, duplicates) rather than to
silently repair them.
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
    issues: list[str] = field(default_factory=list)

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
            "issues": self.issues,
        }


def validate(frame: pd.DataFrame, *, interval: str) -> QualityReport:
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

    # OHLC sanity: high >= max(open,close,low) and low <= min(open,close,high)
    hi = frame["high"]
    lo = frame["low"]
    op = frame["open"]
    cl = frame["close"]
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

    rep.missing_bars = _count_gaps(ts, interval)

    if rep.duplicate_ts or rep.null_cells or rep.bad_ohlc or rep.non_positive_prices:
        rep.ok = False
    return rep


_INTERVAL_MINUTES = {
    "1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60, "1h": 60,
    "1d": 1440, "1day": 1440,
}


def _count_gaps(ts: pd.Series, interval: str) -> int:
    """Count missing bars assuming a regular grid for the interval."""
    minutes = _INTERVAL_MINUTES.get(interval)
    if minutes is None or len(ts) < 2:
        return 0
    ordered = ts.dropna().sort_values()
    deltas = ordered.diff().dropna().dt.total_seconds() / 60.0
    expected = minutes
    gaps = (deltas / expected).round() - 1
    gaps = gaps[gaps > 0]
    return int(gaps.sum())


def completeness(rows: int, missing: int) -> float:
    denom = rows + missing
    if denom <= 0:
        return 0.0
    return round(rows / denom, 6)
