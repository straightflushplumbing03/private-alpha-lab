"""Timestamp-safe multi-timeframe (MTF) reference.

The original methodology reads liquidity and structure on a higher timeframe
(15-minute primary) and enters on a lower one. This module aggregates
lower-timeframe bars into higher-timeframe bars and exposes the higher
timeframe's state to each lower-timeframe bar **without look-ahead**: a
higher-timeframe bar only becomes usable once it has fully closed, so a
lower-timeframe bar inside the current, still-forming higher-timeframe bar sees
the *previous* completed bar.

The 15-minute timeframe is the default reference. Cycle lengths are configurable
and are meant to be tested, not assumed.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_HTF_MINUTES = 15


def htf_bars(frame: pd.DataFrame, *, minutes: int = DEFAULT_HTF_MINUTES) -> pd.DataFrame:
    """Aggregate ``frame`` into ``minutes``-minute bars (UTC, bucket-aligned)."""
    t = pd.to_datetime(frame["ts"], utc=True)
    bucket = t.dt.floor(f"{minutes}min")
    g = frame.assign(_bucket=bucket).groupby("_bucket", sort=True)
    agg = g.agg(open=("open", "first"), high=("high", "max"),
                low=("low", "min"), close=("close", "last"),
                volume=("volume", "sum"))
    agg = agg.reset_index().rename(columns={"_bucket": "ts"})
    agg["ts"] = pd.to_datetime(agg["ts"], utc=True)
    return agg


def _htf_trend(htf: pd.DataFrame, *, span: int = 20) -> pd.Series:
    """Trend state of each HTF bar: 1 up, -1 down, 0 unclear."""
    close = htf["close"].astype(float)
    ema = close.ewm(span=span, min_periods=1).mean()
    state = np.where(close > ema, 1, np.where(close < ema, -1, 0))
    return pd.Series(state, index=htf.index)


def htf_trend_flags(frame: pd.DataFrame, *, minutes: int = DEFAULT_HTF_MINUTES,
                    span: int = 20) -> tuple[pd.Series, pd.Series]:
    """Causal (up, down) HTF-trend flags aligned to every bar of ``frame``.

    Each bar sees the trend of the last *completed* HTF bar. A bar in the first
    HTF bucket (no completed HTF bar yet) sees 0/0.
    """
    htf = htf_bars(frame, minutes=minutes)
    state = _htf_trend(htf, span=span)
    # shift(1): a bucket's trend is only known once the next bucket starts.
    known = state.shift(1)
    t = pd.to_datetime(frame["ts"], utc=True)
    bucket = t.dt.floor(f"{minutes}min")
    lookup = pd.Series(known.to_numpy(), index=pd.to_datetime(htf["ts"], utc=True))
    mapped = bucket.map(lookup).fillna(0).astype(int)
    mapped.index = frame.index
    return (mapped == 1).astype(int), (mapped == -1).astype(int)


def htf_context(frame: pd.DataFrame, *, minutes: int = DEFAULT_HTF_MINUTES,
                span: int = 20) -> dict:
    """Summary of the current HTF context for reporting."""
    htf = htf_bars(frame, minutes=minutes)
    state = _htf_trend(htf, span=span)
    last_completed = int(state.shift(1).dropna().iloc[-1]) if len(state) > 1 else 0
    return {
        "htf_minutes": minutes,
        "htf_bars": int(len(htf)),
        "last_completed_state": {1: "up", -1: "down", 0: "unclear"}[last_completed],
        "note": ("HTF trend is read from completed higher-timeframe bars only; "
                 "the still-forming bar is not used."),
    }
