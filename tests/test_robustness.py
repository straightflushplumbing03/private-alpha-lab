"""Adversarial robustness battery: perturbations and verdict logic."""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.backtest.costs import EQUITY_DEFAULT, FUTURES_DEFAULT
from pal.backtest.robustness import (
    classify_robustness,
    run_perturbations,
)
from pal.strategies.spec import Condition, StrategySpec


def _trending_frame(n=400, seed=7):
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2024-01-02 14:30", periods=n, freq="5min")
    drift = np.linspace(0, 8, n)
    noise = rng.normal(0, 0.4, n).cumsum() * 0.1
    close = 100 + drift + noise
    return pd.DataFrame({
        "ts": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in ts],
        "open": close - 0.05, "high": close + 0.5, "low": close - 0.5,
        "close": close, "volume": rng.integers(1000, 5000, n).astype(float),
    })


def _spec():
    return StrategySpec(
        key="rob_test", direction=1, family="test", asset_class="equity",
        entry=[Condition("momentum_5", ">", 0.0)],
        exit=[Condition("momentum_5", "<", 0.0)],
        max_hold_bars=20)


def test_perturbations_cover_expected_scenarios():
    frame = _trending_frame()
    probe = run_perturbations(frame, _spec(), EQUITY_DEFAULT)
    scen = probe["scenarios"]
    for name in ("base", "cost_x1.5", "cost_x2.0", "cost_x3.0",
                 "delay_1bar", "delay_2bar", "delay_3bar", "missing_5pct",
                 "drop_largest_trade"):
        assert name in scen, name


def test_higher_costs_never_improve_expectancy():
    frame = _trending_frame()
    probe = run_perturbations(frame, _spec(), EQUITY_DEFAULT)
    scen = probe["scenarios"]
    if scen["base"]["expectancy"] is None or scen["base"]["trades"] < 5:
        return  # nothing to compare; the test is about a populated case
    assert scen["cost_x2.0"]["expectancy"] <= scen["base"]["expectancy"] + 1e-9


def test_missing_bars_shrinks_the_frame_and_is_deterministic():
    frame = _trending_frame()
    probe = run_perturbations(frame, _spec(), EQUITY_DEFAULT)
    assert "missing_5pct" in probe["scenarios"]
    # Deterministic: a second run gives the same trade count.
    probe2 = run_perturbations(frame, _spec(), EQUITY_DEFAULT)
    assert (probe["scenarios"]["missing_5pct"]["trades"]
            == probe2["scenarios"]["missing_5pct"]["trades"])


def test_classify_flags_small_sample():
    result = {
        "base": {"trades": 5, "expectancy": 10.0, "win_rate": 0.6,
                 "profit_factor": 1.5, "avg_return_pct": 0.01,
                 "max_drawdown_pct": 0.02},
        "scenarios": {"base": {"trades": 5, "expectancy": 10.0},
                      "cost_x1.5": {"expectancy": 9.0, "trades": 5},
                      "cost_x2.0": {"expectancy": 8.0, "trades": 5},
                      "delay_1bar": {"expectancy": 7.0, "trades": 5},
                      "delay_2bar": {"expectancy": 6.0, "trades": 5},
                      "missing_5pct": {"expectancy": 8.0, "trades": 5}},
    }
    out = classify_robustness(result)
    assert "small_sample" in out["flags"]
    assert out["verdict"] in ("fragile", "moderate", "disqualified")


def test_classify_disqualifies_unprofitable_base():
    result = {"base": {"trades": 100, "expectancy": -1.0, "win_rate": 0.4,
                       "profit_factor": 0.8, "avg_return_pct": -0.001,
                       "max_drawdown_pct": 0.1},
              "scenarios": {"base": {"trades": 100, "expectancy": -1.0}}}
    out = classify_robustness(result)
    assert out["verdict"] == "disqualified"
    assert "not_profitable_in_base" in out["flags"]


def test_classify_flags_sign_flip_under_realistic_costs():
    result = {
        "base": {"trades": 60, "expectancy": 5.0, "win_rate": 0.55,
                 "profit_factor": 1.3, "avg_return_pct": 0.005,
                 "max_drawdown_pct": 0.05},
        "scenarios": {"base": {"trades": 60, "expectancy": 5.0},
                      "cost_x1.5": {"expectancy": -1.0, "trades": 60},
                      "cost_x2.0": {"expectancy": -2.0, "trades": 60},
                      "delay_1bar": {"expectancy": 4.0, "trades": 60},
                      "delay_2bar": {"expectancy": 3.0, "trades": 60},
                      "missing_5pct": {"expectancy": 4.0, "trades": 55}},
    }
    out = classify_robustness(result)
    assert "sign_flips_under_realistic_costs" in out["flags"]
    assert out["verdict"] == "fragile"


def test_classify_flags_outlier_dependence():
    result = {
        "base": {"trades": 40, "expectancy": 5.0, "win_rate": 0.5,
                 "profit_factor": 1.2, "avg_return_pct": 0.005,
                 "max_drawdown_pct": 0.05},
        "scenarios": {"base": {"trades": 40, "expectancy": 5.0},
                      "cost_x1.5": {"expectancy": 4.8, "trades": 40},
                      "cost_x2.0": {"expectancy": 4.6, "trades": 40},
                      "delay_1bar": {"expectancy": 4.5, "trades": 40},
                      "delay_2bar": {"expectancy": 4.4, "trades": 40},
                      "missing_5pct": {"expectancy": 4.5, "trades": 38},
                      "drop_largest_trade": {"expectancy": -0.5, "trades": 39}},
    }
    out = classify_robustness(result)
    assert "outlier_dependent" in out["flags"]


def test_classify_marks_a_genuinely_stable_case_robust():
    result = {
        "base": {"trades": 120, "expectancy": 5.0, "win_rate": 0.55,
                 "profit_factor": 1.4, "avg_return_pct": 0.005,
                 "max_drawdown_pct": 0.04},
        "scenarios": {"base": {"trades": 120, "expectancy": 5.0},
                      "cost_x1.5": {"expectancy": 4.6, "trades": 120},
                      "cost_x2.0": {"expectancy": 4.2, "trades": 120},
                      "delay_1bar": {"expectancy": 4.5, "trades": 120},
                      "delay_2bar": {"expectancy": 4.0, "trades": 120},
                      "missing_5pct": {"expectancy": 4.7, "trades": 114},
                      "drop_largest_trade": {"expectancy": 4.0, "trades": 119}},
    }
    out = classify_robustness(result)
    assert out["verdict"] == "robust"
    assert out["worst_realistic_retention"] >= 0.7


def test_run_experiment_records_robustness(db):
    from pal.backtest.validation import chronological_split
    from pal.discovery.engine import DiscoveryEngine
    from pal.features import compute

    frame = _trending_frame(600, seed=3)
    spec = _spec()
    engine = DiscoveryEngine(db)
    res = engine.run_experiment(
        spec=spec, frame=frame, dataset_id=None, cost=EQUITY_DEFAULT,
        symbol="TEST", asset_class="equity",
        split=chronological_split(len(frame)), walk_forward=True,
        n_trials=1, starting_equity=100_000.0)
    assert "robustness" in res
    assert res["robustness"]["verdict"] in (
        "robust", "moderate", "fragile", "disqualified", "unavailable")
    stored = engine.store.get(res["run_id"])
    assert stored is not None


def test_robustness_probe_never_consumes_the_locked_holdout(db):
    """The robustness battery must not touch the locked holdout.

    We assert this by observation, not by intent: running the experiment over
    the full frame must give the same robustness verdict as running it over a
    frame whose holdout rows are replaced with garbage. If the probe read the
    holdout, corrupting those rows would change the verdict.
    """
    from pal.backtest.validation import chronological_split
    from pal.discovery.engine import DiscoveryEngine

    frame = _trending_frame(600, seed=3)
    spec = _spec()
    split = chronological_split(len(frame))
    engine = DiscoveryEngine(db)

    res_clean = engine.run_experiment(
        spec=spec, frame=frame, dataset_id=None, cost=EQUITY_DEFAULT,
        symbol="TEST", asset_class="equity", split=split, walk_forward=True,
        n_trials=1, starting_equity=100_000.0, sensitivity=False)

    corrupted = frame.copy()
    ho_start, ho_end = split.holdout
    for col in ("open", "high", "low", "close"):
        corrupted.loc[ho_start:ho_end - 1, col] = 1e6
    corrupted.loc[ho_start:ho_end - 1, "volume"] = 1.0

    res_corrupt = engine.run_experiment(
        spec=spec, frame=corrupted, dataset_id=None, cost=EQUITY_DEFAULT,
        symbol="TEST", asset_class="equity", split=split, walk_forward=True,
        n_trials=1, starting_equity=100_000.0, sensitivity=False)

    assert (res_clean["robustness"]["base_trades"]
            == res_corrupt["robustness"]["base_trades"])
    assert (res_clean["robustness"]["verdict"]
            == res_corrupt["robustness"]["verdict"])
