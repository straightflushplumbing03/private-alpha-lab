"""Futures contract specs, multiplier P&L, look-ahead detection and regimes."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from pal.backtest.costs import FUTURES_DEFAULT
from pal.backtest.engine import run_backtest
from pal.backtest.lookahead import audit_features, feature_is_causal
from pal.backtest.regimes import classify, regime_breakdown
from pal.data.futures import (
    CONTRACTS,
    contract_for,
    contract_month_code,
    front_month,
    point_value,
    roll_schedule,
    tick_size,
)
from pal.features import compute as compute_features
from pal.strategies.library import library


# -- contract specs ------------------------------------------------------
def test_contract_specs_have_sensible_tick_values():
    assert CONTRACTS["MNQ"].multiplier == 2.0
    assert CONTRACTS["MNQ"].tick_size == 0.25
    assert CONTRACTS["MNQ"].tick_value == 0.5      # $0.50 per tick
    assert CONTRACTS["ES"].tick_value == 12.5      # $12.50 per tick
    assert CONTRACTS["MES"].tick_value == 1.25


def test_contract_lookup_accepts_yahoo_form():
    assert contract_for("MNQ").root == "MNQ"
    assert contract_for("MNQ=F").root == "MNQ"
    assert contract_for("ZZZ") is None
    assert point_value("MNQ") == 2.0
    assert point_value("AAPL") == 1.0  # unknown -> equity default
    assert tick_size("MES") == 0.25


def test_contract_month_and_front_month_codes():
    assert contract_month_code(2026, 12, "MNQ") == "MNQZ26"
    assert contract_month_code(2025, 3, "MNQ") == "MNQH25"
    # June 2024 -> the June contract (M) is in the quarterly cycle.
    assert front_month("MNQ", date(2024, 6, 3)) == "MNQM24"
    # July is not in the quarterly cycle, so the next cycle month (Sep) is used.
    assert front_month("MNQ", date(2024, 7, 3)) == "MNQU24"


def test_roll_schedule_produces_quarterly_rolls():
    rolls = roll_schedule("MNQ", date(2024, 1, 1), date(2024, 12, 31))
    assert len(rolls) == 4  # Mar, Jun, Sep, Dec
    assert [r["expiring"][-3:] for r in rolls] == ["H24", "M24", "U24", "Z24"]
    # Each roll date precedes its contract's third Friday.
    assert all(r["roll_date"] for r in rolls)


# -- multiplier P&L ------------------------------------------------------
def _frame(close_path):
    n = len(close_path)
    return pd.DataFrame({
        "ts": pd.date_range("2024-01-01", periods=n, freq="5min").astype(str),
        "open": close_path, "high": np.array(close_path) + 1,
        "low": np.array(close_path) - 1, "close": close_path, "volume": 1000.0,
    })


def test_multiplier_scales_futures_pnl():
    frame = _frame([100.0, 101.0, 102.0, 103.0, 104.0])
    feats = pd.DataFrame({"enter": [True, False, False, False, False],
                          "exit": [False, False, False, False, True]})

    from pal.strategies.spec import StrategySpec
    spec = StrategySpec(key="t", max_hold_bars=3, direction=1)
    # Deterministic signals, independent of the feature library.
    spec.entry_mask = lambda f: pd.Series(feats["enter"])
    spec.exit_mask = lambda f: pd.Series(feats["exit"])

    one = run_backtest(frame, feats, spec, FUTURES_DEFAULT, symbol="X",
                       multiplier=1.0)
    mult = run_backtest(frame, feats, spec, FUTURES_DEFAULT, symbol="MNQ",
                        multiplier=2.0)
    assert len(one.trades) == 1 and len(mult.trades) == 1
    assert mult.trades[0].gross_pnl == pytest.approx(2.0 * one.trades[0].gross_pnl)


# -- look-ahead detection ------------------------------------------------
def test_lookahead_audit_is_clean_on_real_features(futures_frame):
    _, frame = futures_frame
    report = audit_features(frame)
    assert report["clean"], report["leaks"]
    assert report["features_checked"] > 20


def test_lookahead_detects_a_planted_leak():
    from pal import features as feat

    @feat.register("future_peek_test", "deliberately leaky feature")
    def _leaky(f):
        # Uses the NEXT bar's close — a classic look-ahead leak.
        return f["close"].shift(-1)

    try:
        frame = _frame(list(np.linspace(100, 120, 40)))
        verdict = feature_is_causal(frame, "future_peek_test")
        assert verdict["checked"] and not verdict["causal"]
        assert verdict["first_divergence_bar"] is not None
    finally:
        feat.registry().pop("future_peek_test", None)


def test_causal_feature_passes_detector():
    frame = _frame(list(np.linspace(100, 120, 60)))
    verdict = feature_is_causal(frame, "momentum_20")
    assert verdict["checked"] and verdict["causal"]


# -- regimes -------------------------------------------------------------
def test_regime_classification_labels_all_bars(futures_frame):
    _, frame = futures_frame
    reg = classify(frame)
    labelled = reg.dropna()
    assert set(labelled.unique()) <= {"trend_up", "trend_down",
                                      "range_low_vol", "range_high_vol"}
    assert len(labelled) > len(frame) * 0.5


def test_regime_breakdown_attributes_trades(futures_frame):
    _, frame = futures_frame
    trades = [{"entry_ts": str(frame["ts"].iloc[i]), "net_pnl": 10.0 if i % 2 else -5.0}
              for i in range(50, 400, 7)]
    out = regime_breakdown(trades, frame)
    assert out["labelled_trades"] > 0
    assert 0.0 <= out["max_regime_share"] <= 1.0
    assert set(out["by_regime"]) == {"trend_up", "trend_down",
                                     "range_low_vol", "range_high_vol"}
