"""Pattern discovery.

Two complementary statistical tools:

1. Single-feature information: how much does each individual feature's
   condition separate forward returns? (point-biserial style correlation)
2. Pairwise combination search: do two feature thresholds together carry more
   signal than either alone? This is where non-obvious combinations are found.

Both compare against a null baseline and are reported with a sample size and a
multiple-testing adjustment so that searching thousands of combinations cannot
be mistaken for discovery.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pal.backtest.validation import bonferroni_p
from pal.discovery.thresholds import entry_condition, is_binary
from pal.features import registry


@dataclass
class FeatureSignal:
    feature: str
    condition: str
    n: int
    hit_rate: float
    mean_forward_return: float
    baseline_return: float
    lift: float
    t_stat: float
    p_value: float
    p_adjusted: float

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class ComboSignal:
    features: tuple[str, ...]
    conditions: tuple[str, ...]
    n: int
    mean_forward_return: float
    baseline_return: float
    lift: float
    t_stat: float
    p_value: float
    p_adjusted: float

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["features"] = list(self.features)
        d["conditions"] = list(self.conditions)
        return d


def forward_returns(frame: pd.DataFrame, *, horizon: int) -> pd.Series:
    """Forward simple return over ``horizon`` bars, aligned to the decision bar.

    Uses close-to-close; the last ``horizon`` bars are NaN because their
    outcome is not yet known. This is the label the discovery search explains.
    """
    close = frame["close"].astype(float)
    return close.shift(-horizon) / close - 1.0


def _tstat_and_p(values: np.ndarray, baseline: float) -> tuple[float, float]:
    n = values.size
    if n < 3:
        return 0.0, 1.0
    mean = values.mean()
    sd = values.std(ddof=1)
    if sd == 0:
        return 0.0, 1.0
    t = (mean - baseline) / (sd / math.sqrt(n))
    p = 2 * (1 - _norm_cdf(abs(t)))
    return float(t), float(p)


def discover_single_features(frame: pd.DataFrame, *, horizon: int = 5,
                             quantile: float = 0.8,
                             features: list[str] | None = None,
                             top_n: int = 20) -> list[FeatureSignal]:
    """Test each feature's high-quantile threshold against forward returns."""
    fr = forward_returns(frame, horizon=horizon)
    features = features or list(registry().keys())
    results: list[FeatureSignal] = []
    baseline = float(fr.dropna().mean()) if fr.notna().any() else 0.0
    trials = 0
    for name in features:
        spec = registry().get(name)
        if spec is None:
            continue
        try:
            series = spec.fn(frame)
        except Exception:
            continue
        if series is None or series.dtype == bool:
            cond = series.astype(float) if series is not None else None
        else:
            cond = series
        if cond is None:
            continue
        valid = cond.notna() & fr.notna()
        if valid.sum() < 30:
            continue
        if is_binary(cond):
            rate = float((cond[valid] == 1).mean())
            if rate <= 0.01 or rate >= 0.99:
                continue
            mask = valid & (cond == 1)
            condition = "== 1"
        else:
            thresh = cond[valid].quantile(quantile)
            if float((cond[valid] >= thresh).mean()) >= 0.99:
                continue
            mask = valid & (cond >= thresh)
            condition = f">= {thresh:.6g}"
        n = int(mask.sum())
        if n < 20:
            continue
        vals = fr[mask].to_numpy(dtype=float)
        t, p = _tstat_and_p(vals, baseline)
        trials += 1
        results.append(FeatureSignal(
            feature=name, condition=condition, n=n,
            hit_rate=round(n / int(valid.sum()), 6),
            mean_forward_return=round(float(vals.mean()), 8),
            baseline_return=round(baseline, 8),
            lift=round(float(vals.mean()) - baseline, 8),
            t_stat=round(t, 4), p_value=round(p, 6), p_adjusted=p,
        ))
    for r in results:
        r.p_adjusted = round(bonferroni_p(r.p_value, max(1, trials)), 6)
    results.sort(key=lambda r: (-abs(r.lift), r.p_value))
    return results[:top_n]


def discover_combinations(frame: pd.DataFrame, *, horizon: int = 5,
                          quantile: float = 0.8, max_features: int = 2,
                          features: list[str] | None = None,
                          top_n: int = 20) -> list[ComboSignal]:
    """Search pairs (and optionally triples) of thresholded features.

    Returns combinations ranked by lift, with Bonferroni-adjusted p-values
    across the number of combinations actually evaluated.
    """
    fr = forward_returns(frame, horizon=horizon)
    features = features or [n for n in registry().keys()
                            if n not in {"float_proxy", "premarket_volume"}]
    baseline = float(fr.dropna().mean()) if fr.notna().any() else 0.0

    masks: dict[str, tuple[pd.Series, str]] = {}
    for name in features:
        spec = registry().get(name)
        if spec is None:
            continue
        try:
            series = spec.fn(frame)
        except Exception:
            continue
        if series is None:
            continue
        valid = series.notna() & fr.notna()
        if valid.sum() < 50:
            continue
        rule = entry_condition(name, series.where(valid), quantile)
        if rule is None:
            continue
        if rule.op == "==":
            masks[name] = (valid & (series == rule.value), f"== {rule.value}")
        else:
            masks[name] = (valid & (series >= rule.value), f">= {rule.value}")

    results: list[ComboSignal] = []
    combos = itertools.combinations(sorted(masks.keys()), 2)
    trials = 0
    for a, b in combos:
        mask = masks[a][0] & masks[b][0] & fr.notna()
        n = int(mask.sum())
        if n < 20:
            continue
        vals = fr[mask].to_numpy(dtype=float)
        t, p = _tstat_and_p(vals, baseline)
        trials += 1
        results.append(ComboSignal(
            features=(a, b), conditions=(masks[a][1], masks[b][1]), n=n,
            mean_forward_return=round(float(vals.mean()), 8),
            baseline_return=round(baseline, 8),
            lift=round(float(vals.mean()) - baseline, 8),
            t_stat=round(t, 4), p_value=round(p, 6), p_adjusted=p,
        ))
    for r in results:
        r.p_adjusted = round(bonferroni_p(r.p_value, max(1, trials)), 6)
    results.sort(key=lambda r: (-abs(r.lift), r.p_value))
    return results[:top_n]


def compare_single_vs_combo(singles: list[FeatureSignal],
                            combos: list[ComboSignal]) -> dict:
    """Summarise whether combinations beat individual features."""
    best_single = max((abs(s.lift) for s in singles), default=0.0)
    best_combo = max((abs(c.lift) for c in combos), default=0.0)
    sig_single = sum(1 for s in singles if s.p_adjusted < 0.05)
    sig_combo = sum(1 for c in combos if c.p_adjusted < 0.05)
    return {
        "best_single_lift": round(best_single, 8),
        "best_combo_lift": round(best_combo, 8),
        "combinations_beat_singles": best_combo > best_single,
        "significant_singles_after_adjustment": sig_single,
        "significant_combos_after_adjustment": sig_combo,
    }


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))
