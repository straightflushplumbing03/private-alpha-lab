"""Original-research hypotheses, CSCV, and the promotion rule.

These tests do not claim an edge. They lock the hypothesis set, the
look-ahead check, and the rule that decides whether anything may be promoted.
"""
import numpy as np
import pandas as pd

from pal.backtest.costs import EQUITY_DEFAULT
from pal.backtest.engine import run_backtest
from pal.backtest.lookahead import audit_features
from pal.backtest.selection import (
    cscv_pbo,
    is_keeper,
    is_promotable,
    monte_carlo_trades,
    sortino_ratio,
)
from pal.data.float_pit import FLOAT_FEATURES
from pal.data.synthetic import SyntheticAdapter
from pal.features import compute, registry
from pal.strategies.library import library, resolve_strategy
from pal.strategies.original import (
    PROMOTED_STRATEGY_KEY,
    hypothesis_cards,
    original_library,
    research_candidates,
)
from pal.strategies.spec import Condition, StrategySpec


NEW_FEATURES = [
    "gap_pct", "gap_reclaimed", "gap_failed", "close_location", "clv_persist",
    "prior_nr7", "range_expansion", "drawdown_63", "momentum_252", "ret_3",
    "regime_ma200", "rs_slope_5", "vol_spike", "volume_decline_3",
    "higher_low_3", "lower_low", "below_sma10", "breakout_20",
    "failed_high_reversal", "turn_of_month", "is_friday", "prior_session_return",
    "session_return", "sub5_band", "float_below_25m", "float_below_50m",
    "laggard_2", "or_fail_holds_vwap",
]


def test_at_least_twenty_hypotheses_and_cards_match():
    lib = original_library()
    cards = hypothesis_cards()
    assert len(lib) >= 20
    assert set(lib) == set(cards)
    for card in cards.values():
        for field in ("behavior", "why", "advantage", "entry", "exit", "stop",
                      "sizing", "holding", "works_when", "reject_when"):
            assert card[field]


def test_replication_is_runnable_and_not_a_promoted_strategy():
    from pal.strategies.replication import trend_rs_ma200
    spec = trend_rs_ma200()
    assert spec.key == "repl_trend_rs_ma200"
    assert spec.key not in library()
    assert spec.key not in original_library()
    assert resolve_strategy(spec.key).config_hash() == spec.config_hash()
    assert PROMOTED_STRATEGY_KEY != spec.key


def test_research_hypotheses_stay_out_of_the_default_library():
    base = library()
    for key in original_library():
        assert key not in base
    assert resolve_strategy("orig_panic_gap_reclaim") is not None
    assert resolve_strategy("eq_largecap_trend_momentum") is not None
    assert resolve_strategy("does_not_exist") is None
    if PROMOTED_STRATEGY_KEY is not None:
        assert PROMOTED_STRATEGY_KEY in base


def test_research_sets_are_disjoint_and_include_benchmarks():
    daily = research_candidates("equity_daily")
    intra = research_candidates("equity_intraday")
    pre = research_candidates("premarket")
    fut = research_candidates("futures_intraday")
    assert len(daily) >= 20
    assert {s.key for s in daily} >= {
        "orig_momo_ungated", "orig_momo_sub5_float25",
        "eq_largecap_trend_momentum", "eq_relative_strength_leader",
    }
    assert {s.key for s in intra} == {
        "orig_last_hour_reversal", "orig_vwap_lowvol_fade",
        "orig_sweep_displacement", "orig_or_fail_holds_vwap",
    }
    assert [s.key for s in pre] == ["orig_premarket_rvol_momo"]
    assert {s.key for s in fut} >= {
        "orig_fut_vwap_lowvol_fade", "fut_vwap_reversion",
    }
    assert not ({s.key for s in intra} & {s.key for s in daily})


def test_new_features_are_causal():
    frame = SyntheticAdapter().fetch(
        "MNQ", interval="5m", start="2024-01-01", end="2024-02-15").frame
    for name in NEW_FEATURES:
        assert name in registry()
    audit = audit_features(frame, NEW_FEATURES)
    assert audit["clean"], audit["leaks"]
    assert audit["features_checked"] == len(NEW_FEATURES)


def test_float_gates_are_labelled_when_float_is_not_point_in_time():
    assert "float_below_25m" in FLOAT_FEATURES
    assert "float_below_50m" in FLOAT_FEATURES
    idx = pd.date_range("2024-01-02", periods=30, freq="1D", tz="UTC")
    close = np.linspace(1.5, 2.5, len(idx))
    frame = pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close + 0.05, "low": close - 0.05, "close": close,
        "volume": np.full(len(idx), 2_000_000.0),
        "float": np.full(len(idx), 12_000_000.0),
    })
    spec = StrategySpec(
        key="float_gate_check", direction=1,
        entry=[Condition("float_below_25m", "==", 1)],
        exit=[Condition("float_below_25m", "==", 0)],
    )
    warned = run_backtest(frame, compute(frame, spec.required_features), spec, EQUITY_DEFAULT)
    assert "float not point-in-time" in warned.warnings


def test_missing_float_does_not_pass_the_float_gate():
    idx = pd.date_range("2024-01-02", periods=5, freq="1D", tz="UTC")
    close = np.full(len(idx), 2.0)
    frame = pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close, "low": close, "close": close,
        "volume": np.full(len(idx), 100.0),
    })
    feat = compute(frame, ["float_below_25m", "float_below_50m", "sub5_band"])
    assert int(feat["float_below_25m"].sum()) == 0
    assert int(feat["sub5_band"].sum()) == len(frame)


def test_cscv_is_low_for_one_real_signal_and_near_half_for_noise():
    rng = np.random.default_rng(0)
    signal = rng.normal(0.0, 0.01, size=(800, 6))
    signal[:, 0] += 0.004
    strong = cscv_pbo(signal, n_slices=8)
    assert strong["pbo"] is not None
    assert strong["pbo"] < 0.20
    assert strong["holdout_used"] is False

    noise = rng.normal(0.0, 0.01, size=(800, 10))
    null = cscv_pbo(noise, n_slices=8, seed=3)
    assert 0.20 <= null["pbo"] <= 0.80

    tied = np.tile(rng.normal(0.0, 0.01, size=(400, 1)), (1, 4))
    same = cscv_pbo(tied, n_slices=8)
    assert same["pbo"] == 0.0


def test_monte_carlo_and_sortino_and_promotion_rule():
    sure = monte_carlo_trades([1.0, 1.0, 1.0, 1.0], n=50, seed=1)
    assert sure["prob_profit"] == 1.0
    empty = monte_carlo_trades([])
    assert empty["prob_profit"] is None
    assert sortino_ratio([0.02, -0.01, 0.03]) is not None
    assert sortino_ratio([0.01, 0.02]) is None

    assert is_keeper(validated_ok=True, holdout_expectancy=0.1, robustness="moderate")
    assert not is_keeper(validated_ok=True, holdout_expectancy=0.1, robustness="fragile")
    assert not is_keeper(validated_ok=True, holdout_expectancy=-0.1, robustness="robust")
    assert not is_keeper(validated_ok=False, holdout_expectancy=1.0, robustness="robust")

    assert not is_promotable(
        keeper_symbols=1, min_dsr=0.9, min_ci_low=0.1, max_pbo=0.05, min_mc_prob=0.99)
    assert not is_promotable(
        keeper_symbols=3, min_dsr=0.2, min_ci_low=0.1, max_pbo=0.05, min_mc_prob=0.99)
    assert not is_promotable(
        keeper_symbols=3, min_dsr=0.8, min_ci_low=-0.01, max_pbo=0.05, min_mc_prob=0.99)
    assert not is_promotable(
        keeper_symbols=3, min_dsr=0.8, min_ci_low=0.1, max_pbo=0.40, min_mc_prob=0.99)
    assert is_promotable(
        keeper_symbols=2, min_dsr=0.5, min_ci_low=0.01, max_pbo=0.20, min_mc_prob=0.95)


def test_research_campaign_does_not_add_generated_candidates(db, futures_frame):
    from pal.api.services import ResearchService

    dataset_id, _frame = futures_frame
    svc = ResearchService(db)
    out = svc.run_campaign(dataset_id=dataset_id, research_set="premarket")
    assert out["n_candidates"] == 1
    assert out["results"][0]["strategy_key"] == "orig_premarket_rvol_momo"
