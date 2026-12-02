"""Phase 3: causal pre-breakout footprint features.

Every feature here is computed from bars at or before the observation date, so
it is safe to pair with ``breakouts.label_symbol`` without look-ahead leakage.
The existing ``pal.features`` registry already supplies many single-session
measures (relative volume, VWAP deviation, opening-range breakouts, close
location, volatility compression/expansion, gap behaviour, relative strength).
This module does not duplicate them. It adds the *multi-day pre-breakout*
measures the directive asks for, which the existing registry does not express:

* quiet accumulation (volume rising while price is flat and ranges are tight)
* relative-volume ramp over 1/3/5/10/20 sessions
* volatility compression measured as a squeeze ratio over two windows
* support-test count with diminishing downside (higher lows into a level)
* resistance absorption (repeated high touches with rising closes)
* dollar-volume acceleration
* recovery after prolonged weakness
* overnight gap persistence
* closing-strength trend
* liquidity trend

Each feature returns a pandas Series aligned to the frame index. NaN where the
window is too short; the study drops NaN rather than filling it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Pre-breakout windows studied, in trading days.
WINDOWS = (1, 3, 5, 10, 20)


def _safe_div(a, b):
    b = np.where(np.asarray(b, dtype=float) == 0, np.nan, np.asarray(b, dtype=float))
    return np.asarray(a, dtype=float) / b


def _pct_change(series: pd.Series, periods: int) -> pd.Series:
    return series / series.shift(periods) - 1.0


def quiet_accumulation(f: pd.DataFrame) -> pd.Series:
    """Volume trending up while price is flat and the range is tight.

    Positive when the last 5 sessions show above-median volume with a small net
    price change and narrow ranges: the 'quiet accumulation' hypothesis.
    """
    vol_5 = f["volume"].rolling(5, min_periods=3).mean()
    vol_20 = f["volume"].rolling(20, min_periods=10).mean()
    vol_ratio = vol_5 / vol_20.replace(0, np.nan)
    ret_5 = _pct_change(f["close"], 5).abs()
    rng = ((f["high"] - f["low"]) / f["close"].replace(0, np.nan)).rolling(
        5, min_periods=3).mean()
    flat = 1.0 / (1.0 + ret_5.fillna(1.0) * 10.0)
    tight = 1.0 / (1.0 + rng.fillna(0.2) * 20.0)
    return (vol_ratio.clip(0, 5) * flat * tight).rename("quiet_accumulation")


def rel_volume_ramp(f: pd.DataFrame, window: int) -> pd.Series:
    """Mean relative volume over ``window`` sessions (volume vs its 20-day mean)."""
    base = f["volume"].rolling(20, min_periods=10).mean().replace(0, np.nan)
    rv = f["volume"] / base
    return rv.rolling(window, min_periods=max(1, window // 2)).mean().rename(
        f"rel_volume_{window}d")


def volatility_squeeze(f: pd.DataFrame) -> pd.Series:
    """Short-window range vs long-window range. Below 1 means compression."""
    tr = (f["high"] - f["low"]) / f["close"].replace(0, np.nan)
    short = tr.rolling(5, min_periods=3).mean()
    long = tr.rolling(20, min_periods=10).mean().replace(0, np.nan)
    return (short / long).rename("volatility_squeeze")


def support_tests(f: pd.DataFrame, window: int = 20) -> pd.Series:
    """Count of sessions in ``window`` whose low tested the rolling support and
    closed above it, with the last low higher than the prior low."""
    roll_low = f["low"].rolling(window, min_periods=max(3, window // 2)).min()
    near = (f["low"] <= roll_low * 1.02) & (f["close"] > roll_low)
    count = near.rolling(window, min_periods=1).sum()
    higher_low = (f["low"] > f["low"].shift(1)).astype(float)
    return (count * higher_low).rename(f"support_tests_{window}d")


def resistance_absorption(f: pd.DataFrame, window: int = 20) -> pd.Series:
    """Repeated touches of the rolling high with rising closes: absorption."""
    roll_high = f["high"].rolling(window, min_periods=max(3, window // 2)).max()
    touch = (f["high"] >= roll_high * 0.98)
    count = touch.rolling(window, min_periods=1).sum()
    rising = (f["close"] > f["close"].shift(1)).astype(float)
    return (count * rising).rename(f"resistance_absorption_{window}d")


def dollar_volume_accel(f: pd.DataFrame) -> pd.Series:
    """5-day dollar volume vs 20-day dollar volume."""
    dv = f["close"] * f["volume"]
    short = dv.rolling(5, min_periods=3).mean()
    long = dv.rolling(20, min_periods=10).mean().replace(0, np.nan)
    return (short / long).rename("dollar_volume_accel")


def recovery_after_weakness(f: pd.DataFrame) -> pd.Series:
    """Price now vs its 20-day low, gated on a prior drawdown having occurred.

    High when the stock fell then started recovering, which is the 'price
    recovery after prolonged weakness' hypothesis.
    """
    low20 = f["low"].rolling(20, min_periods=10).min()
    high20 = f["high"].rolling(20, min_periods=10).max()
    drawdown = f["close"] / high20.replace(0, np.nan) - 1.0
    off_low = f["close"] / low20.replace(0, np.nan) - 1.0
    weak = (drawdown <= -0.15).astype(float)
    return (off_low.clip(0, 2) * weak).rename("recovery_after_weakness")


def gap_persistence(f: pd.DataFrame) -> pd.Series:
    """Mean overnight gap over 5 sessions (open vs prior close)."""
    gap = f["open"] / f["close"].shift(1).replace(0, np.nan) - 1.0
    return gap.rolling(5, min_periods=3).mean().rename("gap_persistence")


def closing_strength_trend(f: pd.DataFrame) -> pd.Series:
    """Close location in the day's range, averaged over 5 sessions."""
    rng = (f["high"] - f["low"]).replace(0, np.nan)
    clv = (f["close"] - f["low"]) / rng
    return clv.rolling(5, min_periods=3).mean().rename("closing_strength")


def liquidity_trend(f: pd.DataFrame) -> pd.Series:
    """Dollar-volume level vs its own 60-day mean, clipped for stability."""
    dv = f["close"] * f["volume"]
    long = dv.rolling(60, min_periods=20).mean().replace(0, np.nan)
    return (dv / long).clip(0, 10).rename("liquidity_trend")


def overnight_change(f: pd.DataFrame) -> pd.Series:
    """Single-session overnight gap (the 1-day version of gap persistence)."""
    return (f["open"] / f["close"].shift(1).replace(0, np.nan) - 1.0).rename(
        "overnight_change")


def volume_distribution_shift(f: pd.DataFrame) -> pd.Series:
    """Up-volume share over 10 sessions: buying pressure in the volume mix."""
    up = f["close"] > f["close"].shift(1)
    up_vol = f["volume"].where(up, 0.0)
    return (up_vol.rolling(10, min_periods=5).sum()
            / f["volume"].rolling(10, min_periods=5).sum().replace(0, np.nan)
            ).rename("volume_distribution_shift")


def range_contraction_streak(f: pd.DataFrame) -> pd.Series:
    """Consecutive sessions whose range is below the 20-day median range."""
    rng = f["high"] - f["low"]
    med = rng.rolling(20, min_periods=10).median()
    below = (rng < med).astype(float)
    streak = below.copy()
    for i in range(1, len(streak)):
        if below.iloc[i] == 1:
            streak.iloc[i] = streak.iloc[i - 1] + 1
        else:
            streak.iloc[i] = 0
    return streak.rename("range_contraction_streak")


# Feature name -> callable, used by ``compute_footprint``.
FOOTPRINT_FEATURES = {
    "quiet_accumulation": quiet_accumulation,
    "rel_volume_1d": lambda f: rel_volume_ramp(f, 1),
    "rel_volume_3d": lambda f: rel_volume_ramp(f, 3),
    "rel_volume_5d": lambda f: rel_volume_ramp(f, 5),
    "rel_volume_10d": lambda f: rel_volume_ramp(f, 10),
    "rel_volume_20d": lambda f: rel_volume_ramp(f, 20),
    "volatility_squeeze": volatility_squeeze,
    "support_tests_20d": lambda f: support_tests(f, 20),
    "support_tests_10d": lambda f: support_tests(f, 10),
    "resistance_absorption_20d": lambda f: resistance_absorption(f, 20),
    "dollar_volume_accel": dollar_volume_accel,
    "recovery_after_weakness": recovery_after_weakness,
    "gap_persistence": gap_persistence,
    "closing_strength": closing_strength_trend,
    "liquidity_trend": liquidity_trend,
    "overnight_change": overnight_change,
    "volume_distribution_shift": volume_distribution_shift,
    "range_contraction_streak": range_contraction_streak,
}


def compute_footprint(frame: pd.DataFrame) -> pd.DataFrame:
    """Compute all footprint features for one symbol's daily frame.

    Returns a frame with ``ts`` plus one column per feature. Rows with too little
    history contain NaN, which the study drops.
    """
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["ts", *FOOTPRINT_FEATURES])
    f = frame.reset_index(drop=True)
    out = pd.DataFrame({"ts": f["ts"]})
    for name, fn in FOOTPRINT_FEATURES.items():
        try:
            out[name] = fn(f).to_numpy()
        except Exception:  # noqa: BLE001 - a feature that cannot compute is NaN
            out[name] = np.nan
    return out
