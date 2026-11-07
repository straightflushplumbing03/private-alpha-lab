"""Market-regime classification and per-regime performance attribution.

A strategy that only works in one regime is not robust: an aggregate
expectancy can hide the fact that all the profit came from a single trending
week. This module labels every bar with a regime using strictly causal inputs
(trailing volatility and a trailing trend measure, both normalised against their
own expanding history) and then attributes a set of trades to the regime in
force at entry.

Nothing here looks forward: the regime at bar ``t`` uses only bars up to ``t``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

REGIMES = ("trend_up", "trend_down", "range_low_vol", "range_high_vol")


def classify(frame: pd.DataFrame, *, window: int = 20,
             min_periods: int = 10) -> pd.Series:
    """Label each bar with a market regime.

    Returns a Series aligned to ``frame`` with values in :data:`REGIMES` (or
    ``NaN`` while there is not enough trailing history).
    """
    close = frame["close"].astype(float)
    ret = close.pct_change()
    vol = ret.rolling(window, min_periods=min_periods).std()
    # Normalise volatility against its own expanding median so the threshold
    # adapts to the instrument instead of being a fixed number.
    vol_median = vol.expanding(min_periods=min_periods).median()
    high_vol = vol > vol_median

    sma = close.rolling(window, min_periods=min_periods).mean()
    std = close.rolling(window, min_periods=min_periods).std()
    z = (close - sma) / std.replace(0.0, np.nan)
    trending = z.abs() > 1.0

    regime = pd.Series(index=frame.index, dtype=object)
    regime[trending & (z > 0)] = "trend_up"
    regime[trending & (z < 0)] = "trend_down"
    flat = ~trending
    regime[flat & ~high_vol] = "range_low_vol"
    regime[flat & high_vol] = "range_high_vol"
    return regime


def regime_breakdown(trades: list[dict], frame: pd.DataFrame, *,
                     window: int = 20) -> dict:
    """Attribute trades to the regime in force at their entry bar.

    ``trades`` are trade dicts with ``entry_ts`` and ``net_pnl`` keys.
    """
    regime = classify(frame, window=window)
    by_ts = {str(ts): reg for ts, reg in zip(frame["ts"], regime)}
    buckets: dict[str, list[float]] = {r: [] for r in REGIMES}
    unlabelled = 0
    for t in trades:
        reg = by_ts.get(str(t.get("entry_ts")))
        if reg is None or (isinstance(reg, float) and np.isnan(reg)):
            unlabelled += 1
            continue
        buckets[reg].append(float(t.get("net_pnl", 0.0)))

    out = {}
    for reg, pnls in buckets.items():
        arr = np.asarray(pnls, dtype=float)
        wins = arr[arr > 0]
        losses = arr[arr < 0]
        gross_win = float(wins.sum())
        gross_loss = float(-losses.sum())
        out[reg] = {
            "trades": int(arr.size),
            "net_pnl": round(float(arr.sum()), 6) if arr.size else 0.0,
            "win_rate": round(float((arr > 0).mean()), 4) if arr.size else None,
            "expectancy": round(float(arr.mean()), 6) if arr.size else None,
            "profit_factor": (round(gross_win / gross_loss, 4)
                              if gross_loss > 0 else None),
        }
    total = sum(v["trades"] for v in out.values())
    concentrated = None
    if total:
        top = max(out.values(), key=lambda v: v["trades"])
        concentrated = round(top["trades"] / total, 4)
    return {
        "by_regime": out,
        "labelled_trades": total,
        "unlabelled_trades": unlabelled,
        "max_regime_share": concentrated,
        "note": ("Regimes are causal (trailing volatility and trend only). A high "
                 "max_regime_share means results lean on a single regime."),
    }
