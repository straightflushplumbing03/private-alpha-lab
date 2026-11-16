"""Overnight versus cash-session return decomposition.

The generic backtest fills the next bar's open, so it cannot buy the close and
sell the next open as two different trades. This runner does that explicitly.

A decision at the close of day t uses only data through that close.
The overnight leg buys that close and sells the next open.
The day leg buys the next open and sells that day's close.
Costs are applied to both fills. One share.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.backtest.costs import CostModel, apply_fill


def _dates(frame: pd.DataFrame) -> pd.Series:
    ts = pd.to_datetime(frame["ts"], utc=True)
    return ts.dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")


def trend_gate_at_close(frame: pd.DataFrame) -> pd.Series:
    """1 when this close is above its 200-session mean and ahead of the benchmark over 20 sessions.

    Uses the row's own close. That is known at the close, which is when the
    overnight order would be sent. NaN until both lookbacks exist. Without
    ``benchmark_close`` the relative-strength half is missing and the gate is off.
    """
    close = pd.to_numeric(frame["close"], errors="coerce")
    ma = close.rolling(200).mean()
    above = close > ma
    if "benchmark_close" not in frame.columns:
        return pd.Series(np.nan, index=frame.index)
    bench = pd.to_numeric(frame["benchmark_close"], errors="coerce")
    rs = (close / close.shift(20) - 1.0) - (bench / bench.shift(20) - 1.0)
    ok = ma.notna() & rs.notna()
    return ((above) & (rs > 0) & ok).astype(float).where(ok, np.nan)


def vix_calm_at_close(frame: pd.DataFrame) -> pd.Series:
    """1 when this bar's VIX is below 20 and below VIX3M. NaN if the columns are absent."""
    if "vix_close" not in frame.columns or "vix3m_close" not in frame.columns:
        return pd.Series(np.nan, index=frame.index)
    vix = pd.to_numeric(frame["vix_close"], errors="coerce")
    vix3 = pd.to_numeric(frame["vix3m_close"], errors="coerce")
    ok = vix.notna() & vix3.notna()
    return ((vix < 20) & (vix < vix3) & ok).astype(float).where(ok, np.nan)


def run_leg(frame: pd.DataFrame, *, leg: str, gate: str, cost: CostModel) -> list[dict]:
    """One share per signal. ``leg`` is ``overnight`` or ``day``. ``gate`` is ``all``, ``trend``, or ``vix_calm``."""
    if leg not in {"overnight", "day"}:
        raise ValueError(f"unknown leg: {leg}")
    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy()
    open_ = pd.to_numeric(frame["open"], errors="coerce").to_numpy()
    if gate == "all":
        allow = np.ones(len(frame), dtype=bool)
    elif gate == "trend":
        allow = trend_gate_at_close(frame).fillna(0).to_numpy() == 1
    elif gate == "vix_calm":
        allow = vix_calm_at_close(frame).fillna(0).to_numpy() == 1
    else:
        raise ValueError(f"unknown gate: {gate}")
    dates = _dates(frame).tolist()
    trades = []
    for i in range(len(frame) - 1):
        if not allow[i]:
            continue
        if leg == "overnight":
            entry_raw, exit_raw = close[i], open_[i + 1]
            entry_ts, exit_ts = str(frame["ts"].iloc[i]), str(frame["ts"].iloc[i + 1])
        else:
            entry_raw, exit_raw = open_[i + 1], close[i + 1]
            entry_ts, exit_ts = str(frame["ts"].iloc[i + 1]), str(frame["ts"].iloc[i + 1])
        if not np.isfinite(entry_raw) or not np.isfinite(exit_raw) or entry_raw <= 0 or exit_raw <= 0:
            continue
        entry = apply_fill(float(entry_raw), 1, +1, cost)
        exit_ = apply_fill(float(exit_raw), 1, -1, cost)
        gross = exit_ - entry
        commission = cost.commission_per_unit * 2
        net = gross - commission
        trades.append({
            "index": i if leg == "overnight" else i + 1,
            "decision_index": i,
            "date": dates[i if leg == "overnight" else i + 1],
            "entry_ts": entry_ts, "exit_ts": exit_ts,
            "entry_price": entry, "exit_price": exit_,
            "net_pnl": net, "return_pct": exit_ / entry - 1.0,
            "leg": leg, "gate": gate,
        })
    return trades
