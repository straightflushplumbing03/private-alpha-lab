"""Feature library.

Each feature is a pure function of a bar frame. Features are registered in a
name -> (callable, description) registry so strategies and the discovery engine
can reference them by name and so the catalogue is self-documenting.

Design rule: features only ever use information available at or before the bar
they are attached to (no look-ahead). Rolling windows use ``shift`` where a
decision must be made on a completed bar.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from pal.data.sessions import (
    OPENING_RANGE_MINUTES,
    REGULAR_OPEN,
    closing_30m_mask,
    is_cash_session_mask,
    minute_et,
    opening_15m_mask,
    session_id,
)


@dataclass
class FeatureSpec:
    name: str
    fn: Callable[[pd.DataFrame], pd.Series]
    description: str
    requires: tuple[str, ...] = ()


_REGISTRY: dict[str, FeatureSpec] = {}


def register(name: str, description: str, requires: tuple[str, ...] = ()):
    def deco(fn):
        _REGISTRY[name] = FeatureSpec(name, fn, description, requires)
        return fn
    return deco


def registry() -> dict[str, FeatureSpec]:
    return dict(_REGISTRY)


def unregister(name: str) -> None:
    """Remove a feature. Intended for experimental features in tests."""
    _REGISTRY.pop(name, None)


def compute(frame: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Return a frame of the requested features, indexed like ``frame``."""
    out = pd.DataFrame(index=frame.index)
    for name in names:
        if name not in _REGISTRY:
            raise KeyError(f"unknown feature: {name}")
        out[name] = _REGISTRY[name].fn(frame)
    return out


# -- helpers -------------------------------------------------------------
def _ts(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(frame["ts"], utc=True)


def _session(frame: pd.DataFrame) -> pd.Series:
    """CME session date. Does not split a Globex session at 00:00 UTC."""
    return session_id(_ts(frame))


def _cash_date(frame: pd.DataFrame) -> pd.Series:
    """America/New_York calendar date, used for the cash opening range."""
    return _ts(frame).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")


def _prior_session(frame: pd.DataFrame, column: str, how: str) -> pd.Series:
    """Prior completed session's aggregate. The current session is not included.

    The aggregate is mapped from the previous session key, so a bar never sees
    its own session's future bars. The first session in the frame is NaN.
    """
    key = _session(frame)
    stats = getattr(frame[column].groupby(key), how)()
    return key.map(stats.shift(1))


# -- price / momentum ----------------------------------------------------
@register("returns_1", "One-bar simple return.")
def returns_1(f):
    return f["close"].pct_change()


@register("momentum_5", "5-bar momentum (close / close[-5] - 1).")
def momentum_5(f):
    return f["close"].pct_change(5)


@register("momentum_20", "20-bar momentum.")
def momentum_20(f):
    return f["close"].pct_change(20)


@register("rsi_14", "Relative Strength Index over 14 bars.")
def rsi_14(f):
    delta = f["close"].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


# -- volatility ----------------------------------------------------------
@register("volatility_20", "20-bar rolling std of returns.")
def volatility_20(f):
    return f["close"].pct_change().rolling(20).std()


@register("atr_14", "Average true range over 14 bars.")
def atr_14(f):
    prev_close = f["close"].shift(1)
    tr = pd.concat([
        (f["high"] - f["low"]),
        (f["high"] - prev_close).abs(),
        (f["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(14).mean()


@register("range_pct", "Bar range as a fraction of close.")
def range_pct(f):
    return (f["high"] - f["low"]) / f["close"]


# -- volume --------------------------------------------------------------
@register("volume_avg_20", "20-bar mean volume.")
def volume_avg_20(f):
    return f["volume"].rolling(20).mean()


@register("rel_volume", "Volume relative to the trailing 20-bar average.")
def rel_volume(f):
    return f["volume"] / f["volume"].rolling(20).mean().replace(0, np.nan)


@register("volume_z", "Volume z-score versus trailing 20-bar window.")
def volume_z(f):
    mean = f["volume"].rolling(20).mean()
    std = f["volume"].rolling(20).std().replace(0, np.nan)
    return (f["volume"] - mean) / std


@register("volume_exhaustion", "Volume spike that fades versus prior bar (spike then drop).")
def volume_exhaustion(f):
    rv = rel_volume(f)
    return (rv > 2.0) & (rv < rv.shift(1))


@register("volume_absorption", "High relative volume with a small range (absorption).")
def volume_absorption(f):
    rv = rel_volume(f)
    rng = range_pct(f)
    return (rv > 2.0) & (rng < rng.rolling(20).mean())


# -- session / time of day ----------------------------------------------
@register("minute_of_day", "Minutes since midnight America/New_York.")
def minute_of_day(f):
    return minute_et(_ts(f))


@register("minute_of_day_utc", "Minutes since midnight UTC. Prefer minute_of_day.")
def minute_of_day_utc(f):
    t = _ts(f)
    return t.dt.hour * 60 + t.dt.minute


@register("is_opening_15m", "Flag: 09:30-09:45 America/New_York on a cash session day.")
def is_opening_15m(f):
    return opening_15m_mask(_ts(f)).astype(int)


@register("is_closing_30m", "Flag: last 30 minutes through the cash close, including early closes.")
def is_closing_30m(f):
    return closing_30m_mask(_ts(f)).astype(int)


# -- opening range / VWAP ------------------------------------------------
@register("vwap_deviation", "Close deviation from the session VWAP (cumulative within the session).")
def vwap_deviation(f):
    key = _session(f)
    typical = (f["high"] + f["low"] + f["close"]) / 3.0
    pv = (typical * f["volume"]).groupby(key).cumsum()
    vv = f["volume"].groupby(key).cumsum().replace(0, np.nan)
    vwap = pv / vv
    return (f["close"] - vwap) / vwap


def _opening_range_level(f: pd.DataFrame, column: str) -> pd.Series:
    """High or low of the first 15 cash minutes. NaN until that window closes.

    Only bars inside 09:30–09:45 New York on a cash session day contribute.
    Later bars in the same New York date see that completed extreme and nothing
    after it, so the value does not use the rest of the session.
    """
    ts = _ts(f)
    minutes = minute_et(ts)
    cash = is_cash_session_mask(ts)
    in_window = cash & (minutes >= REGULAR_OPEN) & (minutes < REGULAR_OPEN + OPENING_RANGE_MINUTES)
    values = pd.to_numeric(f[column], errors="coerce").where(in_window)
    day = _cash_date(f)
    # expanding min/max ignores missing bars. cummin/cummax in current pandas
    # stop at NaN, which would forget the window as soon as it closed.
    if column == "low":
        running = values.groupby(day).transform(lambda s: s.expanding().min())
    else:
        running = values.groupby(day).transform(lambda s: s.expanding().max())
    known = cash & (minutes >= REGULAR_OPEN + OPENING_RANGE_MINUTES)
    return running.where(known)


@register(
    "opening_range_high",
    "High of the first 15 minutes of the cash session. NaN until that window has closed.",
)
def opening_range_high(f):
    return _opening_range_level(f, "high")


@register(
    "opening_range_low",
    "Low of the first 15 minutes of the cash session. NaN until that window has closed.",
)
def opening_range_low(f):
    return _opening_range_level(f, "low")


@register(
    "opening_range_breakout",
    "Flag: close crosses above the completed opening-range high.",
)
def opening_range_breakout(f):
    level = opening_range_high(f)
    above = f["close"] > level
    prev = above.groupby(_cash_date(f)).shift(1)
    prev = prev.fillna(False).astype(bool)
    return (above & ~prev).astype(int)


@register("prior_session_high", "High of the previous completed session. NaN on the first session.")
def prior_session_high(f):
    return _prior_session(f, "high", "max")


@register("prior_session_low", "Low of the previous completed session. NaN on the first session.")
def prior_session_low(f):
    return _prior_session(f, "low", "min")


@register(
    "prior_session_breakout",
    "Flag: close is above the previous session's high. Alias of the prior-session break.",
)
def prior_session_breakout(f):
    level = prior_session_high(f)
    return (f["close"] > level).fillna(False).astype(int)


@register("failed_breakout", "Flag: high exceeded the prior session high but close fell back below.")
def failed_breakout(f):
    level = prior_session_high(f)
    flagged = (f["high"] > level) & (f["close"] < level)
    return flagged.fillna(False).astype(int)


# -- liquidity / float ---------------------------------------------------
@register("dollar_volume", "Close times volume.")
def dollar_volume(f):
    return f["close"] * f["volume"]


@register("liquidity_20", "20-bar mean dollar volume.")
def liquidity_20(f):
    return dollar_volume(f).rolling(20).mean()


@register("float_proxy", "Shares-outstanding proxy from a float column when present.")
def float_proxy(f):
    if "float" in f.columns:
        return pd.to_numeric(f["float"], errors="coerce")
    return pd.Series(np.nan, index=f.index)


@register(
    "premarket_volume",
    "Cumulative premarket volume for the session as of this bar. "
    "Uses premarket_volume_cum when present; otherwise cumulates the per-bar "
    "premarket_volume column. No look-ahead.",
)
def premarket_volume(f):
    if "premarket_volume_cum" in f.columns:
        return pd.to_numeric(f["premarket_volume_cum"], errors="coerce")
    if "premarket_volume" not in f.columns:
        return pd.Series(np.nan, index=f.index)
    per_bar = pd.to_numeric(f["premarket_volume"], errors="coerce").fillna(0.0)
    return per_bar.groupby(_session(f)).cumsum()


# -- market regime -------------------------------------------------------
@register("regime_trend", "1 in an uptrend (close above 50-bar mean), else 0.")
def regime_trend(f):
    ma = f["close"].rolling(50).mean()
    return (f["close"] > ma).astype(int)


@register("regime_vol", "1 when 20-bar volatility is above its own 100-bar median.")
def regime_vol(f):
    vol = volatility_20(f)
    return (vol > vol.rolling(100).median()).astype(int)


# -- VWAP reclaim / rejection --------------------------------------------
@register("vwap_reclaim", "Flag: close crossed from below to above session VWAP.")
def vwap_reclaim(f):
    dev = vwap_deviation(f)
    prev = dev.shift(1)
    return ((prev < 0) & (dev >= 0)).astype(int)


@register("vwap_rejection", "Flag: price tagged above VWAP then closed back below.")
def vwap_rejection(f):
    dev = vwap_deviation(f)
    prev = dev.shift(1)
    return ((prev > 0) & (dev <= 0)).astype(int)


# -- relative strength / benchmark-relative ------------------------------
@register("relative_strength", "Symbol momentum minus benchmark momentum (needs 'benchmark_close').")
def relative_strength(f):
    if "benchmark_close" not in f.columns:
        return pd.Series(np.nan, index=f.index)
    own = f["close"].pct_change(10)
    bench = pd.to_numeric(f["benchmark_close"], errors="coerce").pct_change(10)
    return own - bench


@register("sector_relative", "Symbol return minus sector/peer return (needs 'sector_close').")
def sector_relative(f):
    if "sector_close" not in f.columns:
        return pd.Series(np.nan, index=f.index)
    own = f["close"].pct_change(5)
    sec = pd.to_numeric(f["sector_close"], errors="coerce").pct_change(5)
    return own - sec


# -- float rotation ------------------------------------------------------
@register("float_rotation", "Session volume as a multiple of float (needs 'float').")
def float_rotation(f):
    if "float" not in f.columns:
        return pd.Series(np.nan, index=f.index)
    fl = pd.to_numeric(f["float"], errors="coerce").replace(0, np.nan)
    cum_vol = f["volume"].groupby(_session(f)).cumsum()
    return cum_vol / fl


# -- volatility contraction / expansion ----------------------------------
@register("volatility_contraction", "Flag: 20-bar volatility below its 100-bar 20th percentile (squeeze).")
def volatility_contraction(f):
    vol = volatility_20(f)
    thresh = vol.rolling(100).quantile(0.2)
    return (vol < thresh).astype(int)


@register("volatility_expansion", "Flag: 20-bar volatility above its 100-bar 80th percentile.")
def volatility_expansion(f):
    vol = volatility_20(f)
    thresh = vol.rolling(100).quantile(0.8)
    return (vol > thresh).astype(int)


def _session_dates(frame: pd.DataFrame) -> pd.Series:
    """Session date as a datetime (midnight, naive). Used only as a calendar."""
    return pd.to_datetime(_session(frame))


def _flag(mask: pd.Series) -> pd.Series:
    return mask.fillna(False).astype(int)


# -- original-research features (causal; no future bars) -----------------
@register("gap_pct", "Session open versus the prior session close, as a fraction.")
def gap_pct(f):
    prior = _prior_session(f, "close", "last")
    first_open = f["open"].groupby(_session(f)).transform("first")
    return first_open / prior - 1.0


@register("gap_reclaimed", "1 when a gap down of at least 1.5% closes back above the prior session close.")
def gap_reclaimed(f):
    prior = _prior_session(f, "close", "last")
    return _flag((gap_pct(f) <= -0.015) & (f["close"] > prior))


@register("gap_failed", "1 when a gap up of at least 1.5% closes back below the prior session close.")
def gap_failed(f):
    prior = _prior_session(f, "close", "last")
    return _flag((gap_pct(f) >= 0.015) & (f["close"] < prior))


@register("close_location", "Where the close sits in the bar range. 0.5 when the range is zero.")
def close_location(f):
    rng = (f["high"] - f["low"]).replace(0, np.nan)
    return ((f["close"] - f["low"]) / rng).fillna(0.5)


@register("clv_persist", "1 when this bar and the prior bar both closed in the top quartile of their range.")
def clv_persist(f):
    loc = close_location(f)
    return _flag((loc >= 0.75) & (loc.shift(1) >= 0.75))


@register("prior_nr7", "1 when the prior bar's range was the narrowest of the 7 bars ending there.")
def prior_nr7(f):
    rng = f["high"] - f["low"]
    narrowest = rng <= rng.rolling(7).min()
    return _flag(narrowest.shift(1))


@register("range_expansion", "1 when this bar's range is at least 1.5x the prior bar and the close is in the top 40% of the range.")
def range_expansion(f):
    rp = range_pct(f)
    return _flag((rp > 1.5 * rp.shift(1)) & (close_location(f) >= 0.6))


@register("drawdown_63", "Close divided by the trailing 63-bar high, minus 1. Always <= 0 after warmup.")
def drawdown_63(f):
    return f["close"] / f["close"].rolling(63).max() - 1.0


@register("momentum_252", "252-bar momentum (close / close[-252] - 1).")
def momentum_252(f):
    return f["close"] / f["close"].shift(252) - 1.0


@register("ret_3", "3-bar simple return.")
def ret_3(f):
    return f["close"] / f["close"].shift(3) - 1.0


@register("regime_ma200", "1 when close is above its 200-bar mean, else 0.")
def regime_ma200(f):
    return _flag(f["close"] > f["close"].rolling(200).mean())


@register("rs_slope_5", "Change in 10-bar relative strength over 5 bars. NaN without benchmark_close.")
def rs_slope_5(f):
    rs = relative_strength(f)
    return rs - rs.shift(5)


@register("vol_spike", "1 when 20-bar volatility is more than twice its trailing 60-bar median.")
def vol_spike(f):
    vol = volatility_20(f)
    return _flag(vol > 2.0 * vol.rolling(60).median())


@register("volume_decline_3", "1 when volume fell on each of the last two completed steps.")
def volume_decline_3(f):
    v = f["volume"]
    return _flag((v < v.shift(1)) & (v.shift(1) < v.shift(2)))


@register("higher_low_3", "1 when the low rose for two consecutive bars (three rising lows).")
def higher_low_3(f):
    lo = f["low"]
    return _flag((lo > lo.shift(1)) & (lo.shift(1) > lo.shift(2)))


@register("lower_low", "1 when this low is below the prior low.")
def lower_low(f):
    return _flag(f["low"] < f["low"].shift(1))


@register("below_sma10", "1 when close is below its 10-bar mean.")
def below_sma10(f):
    return _flag(f["close"] < f["close"].rolling(10).mean())


@register("breakout_20", "1 when close exceeds the highest high of the prior 20 bars.")
def breakout_20(f):
    prior_max = f["high"].shift(1).rolling(20).max()
    return _flag(f["close"] > prior_max)


@register(
    "failed_high_reversal",
    "1 when the prior bar closed at a 20-bar closing high and this bar closes below that bar's low.",
)
def failed_high_reversal(f):
    prior_close = f["close"].shift(1)
    was_high = prior_close >= prior_close.rolling(20).max()
    return _flag(was_high & (f["close"] < f["low"].shift(1)))


@register("turn_of_month", "1 on the first 3 or last 3 calendar days of the session's month.")
def turn_of_month(f):
    dt = _session_dates(f)
    day = dt.dt.day
    last = dt.dt.days_in_month
    return _flag((day <= 3) | (day > (last - 3)))


@register("is_friday", "1 when the session date is a Friday.")
def is_friday(f):
    return _flag(_session_dates(f).dt.weekday == 4)


@register("prior_session_return", "Prior completed session's close-to-close return. NaN until two sessions exist.")
def prior_session_return(f):
    key = _session(f)
    last = f["close"].groupby(key).last()
    prev = key.map(last.shift(1))
    prev2 = key.map(last.shift(2))
    return prev / prev2 - 1.0


@register("session_return", "Close versus the first open of this session.")
def session_return(f):
    first_open = f["open"].groupby(_session(f)).transform("first")
    return f["close"] / first_open - 1.0


@register("sub5_band", "1 when close is inside $0.50 to $5.00 inclusive. Uses this bar's price only.")
def sub5_band(f):
    px = f["close"]
    return _flag((px >= 0.50) & (px <= 5.0))


@register("float_below_25m", "1 when the float column is present and below 25 million. 0 if float is absent.")
def float_below_25m(f):
    if "float" not in f.columns:
        return pd.Series(0, index=f.index, dtype=int)
    fl = pd.to_numeric(f["float"], errors="coerce")
    return _flag(fl < 25_000_000)


@register("float_below_50m", "1 when the float column is present and below 50 million. 0 if float is absent.")
def float_below_50m(f):
    if "float" not in f.columns:
        return pd.Series(0, index=f.index, dtype=int)
    fl = pd.to_numeric(f["float"], errors="coerce")
    return _flag(fl < 50_000_000)


@register(
    "laggard_2",
    "1 when the symbol fell and the benchmark rose on this bar and the prior bar. 0 without benchmark_close.",
)
def laggard_2(f):
    if "benchmark_close" not in f.columns:
        return pd.Series(0, index=f.index, dtype=int)
    own = f["close"].pct_change()
    bench = pd.to_numeric(f["benchmark_close"], errors="coerce").pct_change()
    day = (own < 0) & (bench > 0)
    return _flag(day & day.shift(1))


@register(
    "or_fail_holds_vwap",
    "1 when the bar trades above the opening-range high, closes back below it, and still closes above session VWAP.",
)
def or_fail_holds_vwap(f):
    orh = opening_range_high(f)
    return _flag((f["high"] > orh) & (f["close"] < orh) & (vwap_deviation(f) > 0))


# -- liquidity sweep (futures opening-session behaviour) -----------------
@register("liquidity_sweep", "Flag: swept the prior session extreme then closed back inside (stop run).")
def liquidity_sweep(f):
    prior_high = prior_session_high(f)
    prior_low = prior_session_low(f)
    swept_high = (f["high"] > prior_high) & (f["close"] < prior_high)
    swept_low = (f["low"] < prior_low) & (f["close"] > prior_low)
    return (swept_high | swept_low).fillna(False).astype(int)


class _LiveFeatureList:
    """A read-only live view of the registered feature names.

    Other packages (for example LDMS) register features after this module is
    imported. A plain list would freeze the set at import time and silently omit
    them; this view re-reads the registry on every access so ``ALL_FEATURES``
    always matches ``registry()``.
    """

    def _names(self) -> list[str]:
        return list(_REGISTRY.keys())

    def __iter__(self):
        return iter(self._names())

    def __len__(self) -> int:
        return len(_REGISTRY)

    def __getitem__(self, item):
        return self._names()[item]

    def __contains__(self, value) -> bool:
        return value in _REGISTRY

    def __eq__(self, other) -> bool:
        if isinstance(other, _LiveFeatureList):
            return self._names() == other._names()
        return self._names() == other

    def __repr__(self) -> str:
        return repr(self._names())


def __getattr__(name: str):
    if name == "ALL_FEATURES":
        return _LiveFeatureList()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


FEATURE_GROUPS = {
    "momentum": ["returns_1", "momentum_5", "momentum_20", "rsi_14",
                 "momentum_252", "ret_3", "drawdown_63"],
    "volatility": ["volatility_20", "atr_14", "range_pct",
                   "volatility_contraction", "volatility_expansion",
                   "vol_spike", "prior_nr7", "range_expansion"],
    "volume": ["volume_avg_20", "rel_volume", "volume_z", "volume_exhaustion",
               "volume_absorption", "volume_decline_3"],
    "time": ["minute_of_day", "is_opening_15m", "is_closing_30m",
             "turn_of_month", "is_friday"],
    "structure": ["vwap_deviation", "vwap_reclaim", "vwap_rejection", "opening_range_high",
                  "opening_range_low", "opening_range_breakout", "failed_breakout",
                  "prior_session_high", "prior_session_low", "liquidity_sweep",
                  "gap_pct", "gap_reclaimed", "gap_failed", "close_location",
                  "clv_persist", "breakout_20", "failed_high_reversal",
                  "higher_low_3", "lower_low", "below_sma10", "or_fail_holds_vwap",
                  "session_return", "prior_session_return"],
    "liquidity": ["dollar_volume", "liquidity_20", "float_proxy", "premarket_volume",
                  "float_rotation", "float_below_25m", "float_below_50m", "sub5_band"],
    "relative": ["relative_strength", "sector_relative", "rs_slope_5", "laggard_2"],
    "regime": ["regime_trend", "regime_vol", "regime_ma200"],
}

