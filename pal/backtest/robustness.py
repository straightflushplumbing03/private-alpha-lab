"""Adversarial robustness battery.

A strategy that looks good in one configuration, on one execution assumption,
is not a strategy — it is a coincidence. This module actively tries to *disprove*
a candidate before it can be trusted, by re-running it under deliberately
pessimistic assumptions and watching for collapse:

* higher spread and slippage (execution is worse than assumed)
* execution latency (the fill is a bar or three later than assumed)
* missing bars (the feed dropped observations)
* outlier dependence (does one huge trade carry the result?)
* small-sample dependence (too few trades to conclude anything)
* parameter sensitivity (already produced by the discovery engine)

The verdict is deliberately conservative. "disqualified" and "fragile" are the
common outcomes, and that is the point: most candidate edges do not survive.
Nothing here uses the locked holdout.
"""
from __future__ import annotations

import dataclasses

import numpy as np
import pandas as pd

from pal.backtest.costs import CostModel
from pal.backtest.engine import run_backtest
from pal.features import compute as compute_features
from pal.strategies.spec import StrategySpec

# Multiples of the base (spread + slippage) treated as realistic vs extreme.
_REALISTIC_COST_MULTIPLES = (1.5, 2.0)
_EXTREME_COST_MULTIPLES = (3.0,)
_REALISTIC_DELAYS = (1, 2)
_EXTREME_DELAYS = (3,)
_MISSING_FRACTION = 0.05

_SUMMARY_KEYS = ("trades", "win_rate", "expectancy", "profit_factor",
                 "avg_return_pct", "max_drawdown_pct")


def _summary(metrics) -> dict:
    d = metrics.to_dict()
    out = {k: d.get(k) for k in _SUMMARY_KEYS}
    pf = out.get("profit_factor")
    if pf is None or (isinstance(pf, float) and not np.isfinite(pf)):
        out["profit_factor"] = None
    return out


def _scaled_cost(base: CostModel, mult: float) -> CostModel:
    return dataclasses.replace(
        base,
        spread_bps=base.spread_bps * mult,
        slippage_bps=base.slippage_bps * mult)


def _drop_bars(frame: pd.DataFrame, fraction: float) -> pd.DataFrame:
    """Deterministically remove ``fraction`` of bars to simulate feed gaps."""
    if fraction <= 0 or len(frame) < 10:
        return frame
    keep = max(5, int(len(frame) * (1.0 - fraction)))
    idx = np.linspace(0, len(frame) - 1, keep).astype(int)
    return frame.iloc[np.unique(idx)].reset_index(drop=True)


def run_perturbations(frame: pd.DataFrame, spec: StrategySpec, cost: CostModel, *,
                      symbol: str = "", starting_equity: float = 100_000.0,
                      multiplier: float = 1.0) -> dict:
    """Re-run ``spec`` under perturbed execution/data assumptions.

    Returns a dict of scenario name -> metric summary, plus the base summary.
    This is a robustness probe, not a validation split: it uses exactly the
    frame it is given. The caller must pass a frame that excludes the locked
    holdout (``pal.discovery.engine`` passes the pre-holdout prefix) so the
    holdout is never consumed here.
    """
    feats = compute_features(frame, spec.required_features)

    def bt(c: CostModel, df: pd.DataFrame | None = None,
           f: pd.DataFrame | None = None, delay: int = 0):
        return run_backtest(df if df is not None else frame,
                            f if f is not None else feats, spec, c,
                            symbol=symbol, starting_equity=starting_equity,
                            multiplier=multiplier, entry_delay=delay)

    base = bt(cost)
    scenarios: dict[str, dict] = {"base": _summary(base.metrics)}

    for mult in _REALISTIC_COST_MULTIPLES + _EXTREME_COST_MULTIPLES:
        scenarios[f"cost_x{mult}"] = _summary(bt(_scaled_cost(cost, mult)).metrics)

    for d in _REALISTIC_DELAYS + _EXTREME_DELAYS:
        scenarios[f"delay_{d}bar"] = _summary(bt(cost, delay=d).metrics)

    reduced = _drop_bars(frame, _MISSING_FRACTION)
    if len(reduced) < len(frame):
        rf = compute_features(reduced, spec.required_features)
        scenarios["missing_5pct"] = _summary(bt(cost, df=reduced, f=rf).metrics)

    # Outlier dependence: recompute with the single largest-|net| trade removed.
    trades = base.trade_dicts()
    if len(trades) > 5:
        pnls = np.array([t["net_pnl"] for t in trades], dtype=float)
        drop = int(np.argmax(np.abs(pnls)))
        without = np.delete(pnls, drop)
        scenarios["drop_largest_trade"] = {
            "trades": int(without.size),
            "expectancy": round(float(without.mean()), 6),
            "win_rate": round(float((without > 0).mean()), 4),
            "profit_factor": _pf(without),
            "avg_return_pct": None,
            "max_drawdown_pct": None,
        }
    return {"base": scenarios["base"], "scenarios": scenarios}


def _pf(pnls: np.ndarray) -> float | None:
    wins = pnls[pnls > 0].sum()
    losses = -pnls[pnls < 0].sum()
    if losses <= 0:
        return None
    return round(float(wins / losses), 4)


def classify_robustness(result: dict, *, min_trades: int = 30) -> dict:
    """Turn the perturbation matrix into a verdict with explicit reasons."""
    base = result["base"]
    scen = result["scenarios"]
    base_exp = base.get("expectancy") or 0.0
    base_trades = base.get("trades") or 0
    flags: list[str] = []

    if base_trades < min_trades:
        flags.append("small_sample")
    if base_exp <= 0:
        flags.append("not_profitable_in_base")

    realistic = [f"cost_x{m}" for m in _REALISTIC_COST_MULTIPLES] + \
                [f"delay_{d}bar" for d in _REALISTIC_DELAYS] + ["missing_5pct"]
    extreme = [f"cost_x{m}" for m in _EXTREME_COST_MULTIPLES] + \
              [f"delay_{d}bar" for d in _EXTREME_DELAYS]

    def _retention(name: str) -> float | None:
        s = scen.get(name)
        if not s or s.get("expectancy") is None:
            return None
        if base_exp <= 0:
            return None
        return float(s["expectancy"]) / base_exp

    real_rets = [r for r in (_retention(n) for n in realistic) if r is not None]
    worst_real = min(real_rets) if real_rets else None

    sign_flip_real = any(
        (scen.get(n) or {}).get("expectancy") is not None
        and (scen[n]["expectancy"] > 0) != (base_exp > 0) and base_exp > 0
        for n in realistic)
    sign_flip_extreme = any(
        (scen.get(n) or {}).get("expectancy") is not None
        and (scen[n]["expectancy"] > 0) != (base_exp > 0) and base_exp > 0
        for n in extreme)

    if sign_flip_real:
        flags.append("sign_flips_under_realistic_costs")
    if sign_flip_extreme:
        flags.append("sign_flips_under_extreme_costs")

    # Outlier dependence: removing one trade flips the sign.
    drop = scen.get("drop_largest_trade")
    if drop and drop.get("expectancy") is not None and base_exp > 0:
        if drop["expectancy"] <= 0:
            flags.append("outlier_dependent")

    if "not_profitable_in_base" in flags:
        verdict = "disqualified"
    elif sign_flip_real or (worst_real is not None and worst_real < 0.5):
        verdict = "fragile"
    elif worst_real is not None and worst_real >= 0.7 and base_trades >= min_trades:
        verdict = "robust"
    else:
        verdict = "moderate"

    if not flags:
        flags.append("no_major_flags")

    return {
        "verdict": verdict,
        "flags": flags,
        "base_expectancy": round(base_exp, 6),
        "base_trades": base_trades,
        "worst_realistic_retention": (round(worst_real, 4)
                                      if worst_real is not None else None),
        "scenarios": scen,
        "note": ("Robustness probes run on the whole frame with pessimistic "
                 "execution and data assumptions. Verdicts are conservative: "
                 "'disqualified'/'fragile' are the normal outcomes."),
    }
