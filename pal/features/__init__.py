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


def _group_key(frame: pd.DataFrame) -> pd.Series:
    return _ts(frame).dt.strftime("%Y-%m-%d")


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
@register("minute_of_day", "Minutes since midnight UTC.")
def minute_of_day(f):
    t = _ts(f)
    return t.dt.hour * 60 + t.dt.minute


@register("is_opening_15m", "Flag: first 15 minutes of the session (13:30-13:45 UTC).")
def is_opening_15m(f):
    t = _ts(f)
    mod = t.dt.hour * 60 + t.dt.minute
    return ((mod >= 13 * 60 + 30) & (mod < 13 * 60 + 45)).astype(int)


@register("is_closing_30m", "Flag: last 30 minutes of the session.")
def is_closing_30m(f):
    t = _ts(f)
    mod = t.dt.hour * 60 + t.dt.minute
    return ((mod >= 19 * 60 + 30) & (mod <= 20 * 60)).astype(int)


# -- opening range / VWAP ------------------------------------------------
@register("vwap_deviation", "Close deviation from the session VWAP (cumulative, per day).")
def vwap_deviation(f):
    t = _ts(f)
    day = t.dt.strftime("%Y-%m-%d")
    typical = (f["high"] + f["low"] + f["close"]) / 3.0
    pv = (typical * f["volume"]).groupby(day).cumsum()
    vv = f["volume"].groupby(day).cumsum().replace(0, np.nan)
    vwap = pv / vv
    return (f["close"] - vwap) / vwap


@register("opening_range_high", "Running high since the session open.")
def opening_range_high(f):
    return f["high"].groupby(_group_key(f)).cummax()


@register("opening_range_breakout", "Flag: close breaks above the prior session high.")
def opening_range_breakout(f):
    day = _group_key(f)
    prior_high = f["high"].groupby(day).cummax().groupby(day).shift(1)
    return (f["close"] > prior_high).astype(int)


@register("failed_breakout", "Flag: high exceeded prior session high but close fell back below.")
def failed_breakout(f):
    day = _group_key(f)
    prior_high = f["high"].groupby(day).cummax().groupby(day).shift(1)
    return ((f["high"] > prior_high) & (f["close"] < prior_high)).astype(int)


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


@register("premarket_volume", "Premarket volume column when present, else NaN.")
def premarket_volume(f):
    if "premarket_volume" in f.columns:
        return pd.to_numeric(f["premarket_volume"], errors="coerce")
    return pd.Series(np.nan, index=f.index)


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
    day = _group_key(f)
    cum_vol = f["volume"].groupby(day).cumsum()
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


# -- liquidity sweep (futures opening-session behaviour) -----------------
@register("liquidity_sweep", "Flag: swept prior-session extreme then closed back inside (stop run).")
def liquidity_sweep(f):
    day = _group_key(f)
    prior_high = f["high"].groupby(day).cummax().groupby(day).shift(1)
    prior_low = f["low"].groupby(day).cummin().groupby(day).shift(1)
    swept_high = (f["high"] > prior_high) & (f["close"] < prior_high)
    swept_low = (f["low"] < prior_low) & (f["close"] > prior_low)
    return (swept_high | swept_low).astype(int)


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
    "momentum": ["returns_1", "momentum_5", "momentum_20", "rsi_14"],
    "volatility": ["volatility_20", "atr_14", "range_pct",
                   "volatility_contraction", "volatility_expansion"],
    "volume": ["volume_avg_20", "rel_volume", "volume_z", "volume_exhaustion", "volume_absorption"],
    "time": ["minute_of_day", "is_opening_15m", "is_closing_30m"],
    "structure": ["vwap_deviation", "vwap_reclaim", "vwap_rejection", "opening_range_high",
                  "opening_range_breakout", "failed_breakout", "liquidity_sweep"],
    "liquidity": ["dollar_volume", "liquidity_20", "float_proxy", "premarket_volume",
                  "float_rotation"],
    "relative": ["relative_strength", "sector_relative"],
    "regime": ["regime_trend", "regime_vol"],
}

