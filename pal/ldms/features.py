"""LDMS features.

Registers the LDMS concepts as named features so strategies, the scanner and
the discovery engine can reference them the same way they reference built-in
features. Importing this module registers everything.

The names are prefixed ``ldms_`` to keep them separate from the general feature
library. Every feature is causal (see ``pal.ldms.concepts``).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.features import register
from pal.ldms import concepts as C


# -- sweeps --------------------------------------------------------------
@register("ldms_sweep_bull", "Bullish liquidity sweep: swept a confirmed swing low and reclaimed it.")
def ldms_sweep_bull(f):
    bull, _, _, _ = C.sweep_flags(f)
    return bull


@register("ldms_sweep_bear", "Bearish liquidity sweep: swept a confirmed swing high and reclaimed it.")
def ldms_sweep_bear(f):
    _, bear, _, _ = C.sweep_flags(f)
    return bear


@register("ldms_sweep_stop_bull", "Price of the swept swing low at the last bullish sweep (stop reference).")
def ldms_sweep_stop_bull(f):
    _, _, level, _ = C.sweep_flags(f)
    return level


@register("ldms_sweep_stop_bear", "Price of the swept swing high at the last bearish sweep (stop reference).")
def ldms_sweep_stop_bear(f):
    _, _, _, level = C.sweep_flags(f)
    return level


# -- displacement --------------------------------------------------------
@register("ldms_displacement_up", "Upward displacement: outsized body closing above the prior high.")
def ldms_displacement_up(f):
    up, _ = C.displacement(f)
    return up


@register("ldms_displacement_down", "Downward displacement: outsized body closing below the prior low.")
def ldms_displacement_down(f):
    _, down = C.displacement(f)
    return down


# -- market structure ----------------------------------------------------
@register("ldms_bos_up", "Bullish break of structure: close above the last confirmed swing high.")
def ldms_bos_up(f):
    up, _, _, _ = C.bos_flags(f)
    return up


@register("ldms_bos_down", "Bearish break of structure: close below the last confirmed swing low.")
def ldms_bos_down(f):
    _, down, _, _ = C.bos_flags(f)
    return down


@register("ldms_mss_up", "Bullish market-structure shift: BOS up against a prior downtrend.")
def ldms_mss_up(f):
    _, _, up, _ = C.bos_flags(f)
    return up


@register("ldms_mss_down", "Bearish market-structure shift: BOS down against a prior uptrend.")
def ldms_mss_down(f):
    _, _, _, down = C.bos_flags(f)
    return down


# -- fair value gaps -----------------------------------------------------
@register("ldms_fvg_bull_low", "Lower bound of the active bullish fair-value gap (NaN if none).")
def ldms_fvg_bull_low(f):
    lower, _ = C.active_fvg_zone(f, 1)
    return pd.Series(lower, index=f.index)


@register("ldms_fvg_bull_high", "Upper bound of the active bullish fair-value gap (NaN if none).")
def ldms_fvg_bull_high(f):
    _, upper = C.active_fvg_zone(f, 1)
    return pd.Series(upper, index=f.index)


@register("ldms_fvg_bear_low", "Lower bound of the active bearish fair-value gap (NaN if none).")
def ldms_fvg_bear_low(f):
    lower, _ = C.active_fvg_zone(f, -1)
    return pd.Series(lower, index=f.index)


@register("ldms_fvg_bear_high", "Upper bound of the active bearish fair-value gap (NaN if none).")
def ldms_fvg_bear_high(f):
    _, upper = C.active_fvg_zone(f, -1)
    return pd.Series(upper, index=f.index)


@register("ldms_in_fvg_bull", "Price is trading inside the active bullish FVG (retracement into imbalance).")
def ldms_in_fvg_bull(f):
    lower, upper = C.active_fvg_zone(f, 1)
    close = f["close"].to_numpy(dtype=float)
    inside = (close >= lower) & (close <= upper)
    return pd.Series(inside.astype(int), index=f.index)


@register("ldms_in_fvg_bear", "Price is trading inside the active bearish FVG (retracement into imbalance).")
def ldms_in_fvg_bear(f):
    lower, upper = C.active_fvg_zone(f, -1)
    close = f["close"].to_numpy(dtype=float)
    inside = (close >= lower) & (close <= upper)
    return pd.Series(inside.astype(int), index=f.index)


# -- order blocks --------------------------------------------------------
@register("ldms_ob_bull_low", "Lower bound of the active bullish order block (NaN if none).")
def ldms_ob_bull_low(f):
    lower, _ = C.active_ob_zone(f, 1)
    return pd.Series(lower, index=f.index)


@register("ldms_ob_bull_high", "Upper bound of the active bullish order block (NaN if none).")
def ldms_ob_bull_high(f):
    _, upper = C.active_ob_zone(f, 1)
    return pd.Series(upper, index=f.index)


@register("ldms_ob_bear_low", "Lower bound of the active bearish order block (NaN if none).")
def ldms_ob_bear_low(f):
    lower, _ = C.active_ob_zone(f, -1)
    return pd.Series(lower, index=f.index)


@register("ldms_ob_bear_high", "Upper bound of the active bearish order block (NaN if none).")
def ldms_ob_bear_high(f):
    _, upper = C.active_ob_zone(f, -1)
    return pd.Series(upper, index=f.index)


@register("ldms_in_ob_bull", "Price is trading inside the active bullish order block.")
def ldms_in_ob_bull(f):
    lower, upper = C.active_ob_zone(f, 1)
    close = f["close"].to_numpy(dtype=float)
    return pd.Series(((close >= lower) & (close <= upper)).astype(int), index=f.index)


@register("ldms_in_ob_bear", "Price is trading inside the active bearish order block.")
def ldms_in_ob_bear(f):
    lower, upper = C.active_ob_zone(f, -1)
    close = f["close"].to_numpy(dtype=float)
    return pd.Series(((close >= lower) & (close <= upper)).astype(int), index=f.index)


# -- liquidity targets (next opposing pool) ------------------------------
@C.memo
def _nearest_swing_target(frame: pd.DataFrame, kind: str, above: bool) -> pd.Series:
    """Nearest confirmed swing price strictly above/below the close, causally."""
    import bisect
    swings = C.confirmed_swings(frame)
    close = frame["close"].to_numpy(dtype=float)
    n = len(frame)
    sub = swings[swings["kind"] == kind] if not swings.empty else swings
    out = np.full(n, np.nan)
    active: list[float] = []  # kept sorted
    by_confirm: dict[int, list[float]] = {}
    for _, r in sub.iterrows():
        by_confirm.setdefault(int(r["confirmed_at"]), []).append(float(r["price"]))
    for i in range(n):
        for p in by_confirm.get(i, []):
            bisect.insort(active, p)
        if not active or not np.isfinite(close[i]):
            continue
        c = close[i]
        pos = bisect.bisect_right(active, c)
        if above:
            if pos < len(active):
                out[i] = active[pos]
        else:
            if pos > 0:
                out[i] = active[pos - 1]
    return pd.Series(out, index=frame.index)


@register("ldms_target_up", "Nearest confirmed swing high above the close (long target liquidity).")
def ldms_target_up(f):
    return _nearest_swing_target(f, "high", above=True)


@register("ldms_target_down", "Nearest confirmed swing low below the close (short target liquidity).")
def ldms_target_down(f):
    return _nearest_swing_target(f, "low", above=False)


# -- compression / expansion ---------------------------------------------
@register("ldms_range_compression", "Tight range: bar range below its own recent 30th percentile.")
def ldms_range_compression(f):
    rng = (f["high"] - f["low"]) / f["close"]
    thresh = rng.rolling(50, min_periods=10).quantile(0.3)
    return (rng < thresh).astype(int)


@register("ldms_range_expansion", "Range expanding: bar range above its own recent 80th percentile.")
def ldms_range_expansion(f):
    rng = (f["high"] - f["low"]) / f["close"]
    thresh = rng.rolling(50, min_periods=10).quantile(0.8)
    return (rng > thresh).astype(int)


@register("ldms_htf_trend_up", "Higher-timeframe trend is up at this bar (completed HTF bar only).")
def ldms_htf_trend_up(f):
    from pal.ldms.mtf import htf_trend_flags
    up, _ = htf_trend_flags(f)
    return up


@register("ldms_htf_trend_down", "Higher-timeframe trend is down at this bar (completed HTF bar only).")
def ldms_htf_trend_down(f):
    from pal.ldms.mtf import htf_trend_flags
    _, down = htf_trend_flags(f)
    return down


# -- recent-event windows -------------------------------------------------
# The backtest engine evaluates entry conditions on a single bar, so a setup
# that unfolds over several bars (sweep, then displacement, then retrace) needs
# "happened within the last N bars" flags. Windows are configurable; several are
# registered so cycle duration can be tested rather than assumed.
def _recent(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window, min_periods=1).max().fillna(0).astype(int)


@register("ldms_sweep_bull_recent", "A bullish sweep occurred within the last 12 bars.")
def ldms_sweep_bull_recent(f):
    return _recent(ldms_sweep_bull(f), 12)


@register("ldms_sweep_bear_recent", "A bearish sweep occurred within the last 12 bars.")
def ldms_sweep_bear_recent(f):
    return _recent(ldms_sweep_bear(f), 12)


@register("ldms_sweep_bull_recent_long", "A bullish sweep occurred within the last 48 bars.")
def ldms_sweep_bull_recent_long(f):
    return _recent(ldms_sweep_bull(f), 48)


@register("ldms_sweep_bear_recent_long", "A bearish sweep occurred within the last 48 bars.")
def ldms_sweep_bear_recent_long(f):
    return _recent(ldms_sweep_bear(f), 48)


@register("ldms_bos_up_recent", "A bullish break of structure occurred within the last 12 bars.")
def ldms_bos_up_recent(f):
    return _recent(ldms_bos_up(f), 12)


@register("ldms_bos_down_recent", "A bearish break of structure occurred within the last 12 bars.")
def ldms_bos_down_recent(f):
    return _recent(ldms_bos_down(f), 12)


@register("ldms_mss_up_recent", "A bullish market-structure shift occurred within the last 12 bars.")
def ldms_mss_up_recent(f):
    return _recent(ldms_mss_up(f), 12)


@register("ldms_mss_down_recent", "A bearish market-structure shift occurred within the last 12 bars.")
def ldms_mss_down_recent(f):
    return _recent(ldms_mss_down(f), 12)


@register("ldms_displacement_up_recent", "Upward displacement occurred within the last 12 bars.")
def ldms_displacement_up_recent(f):
    return _recent(ldms_displacement_up(f), 12)


@register("ldms_displacement_down_recent", "Downward displacement occurred within the last 12 bars.")
def ldms_displacement_down_recent(f):
    return _recent(ldms_displacement_down(f), 12)


@register("ldms_compression_recent", "Range was compressed within the last 12 bars.")
def ldms_compression_recent(f):
    return _recent(ldms_range_compression(f), 12)


@register("ldms_expansion_recent", "Range expanded within the last 12 bars.")
def ldms_expansion_recent(f):
    return _recent(ldms_range_expansion(f), 12)
