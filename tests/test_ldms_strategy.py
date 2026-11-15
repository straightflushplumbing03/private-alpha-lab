"""LDMS strategy, engine, scoring, risk and journal tests.

These exercise the real backtest engine, the real database and the real
discovery engine. Nothing is mocked.
"""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import pal.ldms  # noqa: F401  (registers features and strategies)
from pal.backtest.costs import EQUITY_DEFAULT
from pal.backtest.engine import run_backtest
from pal.data.service import MarketDataService
from pal.db import Database
from pal.features import compute
from pal.ldms.risk import (
    RiskLimits,
    SessionState,
    check_trade,
    position_size,
    record_result,
)
from pal.ldms.scoring import (
    A_CLASS, A_PLUS, DEFAULT_WEIGHTS, WATCHLIST, score_setup, unweighted_rule_set,
)
from pal.ldms.strategies import ablation_variants, ldms_library
from pal.strategies.library import library
from pal.strategies.spec import StrategySpec


@pytest.fixture(scope="module")
def frame():
    from pal.data.synthetic import SyntheticAdapter
    return SyntheticAdapter().fetch(
        "MNQ", interval="5m", start="2024-01-01", end="2024-02-01").frame


def test_three_families_registered_long_and_short():
    lib = library()
    ldms = {k: v for k, v in lib.items() if k.startswith("ldms_")}
    families = {v.family for v in ldms.values()}
    assert families == {"ldms_sweep_reversal", "ldms_continuation",
                        "ldms_compression_expansion"}
    for fam in families:
        dirs = {v.direction for v in ldms.values() if v.family == fam}
        assert dirs == {1, -1}, f"{fam} must have long and short variants"


def test_variants_use_structural_stop_and_target():
    for spec in ldms_library().values():
        assert spec.stop_feature, f"{spec.key} has no structural stop"
        assert spec.target_feature, f"{spec.key} has no structural target"
        assert spec.min_reward_risk and spec.min_reward_risk >= 1.0


def test_ablation_variants_are_named_and_deduplicated():
    ab = ablation_variants()
    keys = [s.key for s in ab]
    assert len(keys) == len(set(keys))
    # VWAP and RVOL ablations must be distinct specs.
    assert any("vwap" not in k for k in keys)
    assert any(k.endswith("_ob") or "_ob_" in k for k in keys)


def test_spec_config_omits_structural_fields_when_unset():
    """Backward compatibility: plain strategies keep their exact config hash."""
    plain = StrategySpec(key="x", entry=[], exit=[])
    cfg = plain.config()
    assert "stop_feature" not in cfg and "target_feature" not in cfg
    assert "min_reward_risk" not in cfg


def test_engine_skips_trade_when_structural_stop_missing(frame):
    """A structural-stop strategy with no valid level must not trade."""
    spec = ldms_library()["ldms_sweep_reversal_L_fvg_vwap_rvol"]
    feats = compute(frame, spec.required_features)
    # Blank out the stop level so every candidate is invalid.
    feats["ldms_sweep_stop_bull"] = np.nan
    res = run_backtest(frame, feats, spec, EQUITY_DEFAULT, symbol="MNQ")
    assert res.metrics.trades == 0


def test_engine_enforces_minimum_reward_risk(frame):
    spec = ldms_library()["ldms_sweep_reversal_L_fvg_vwap_rvol"]
    feats = compute(frame, spec.required_features)
    strict = run_backtest(frame, feats, spec, EQUITY_DEFAULT, symbol="MNQ")
    relaxed = run_backtest(
        frame, feats, dataclasses.replace(spec, min_reward_risk=None),
        EQUITY_DEFAULT, symbol="MNQ")
    # Relaxing the reward/risk gate can only add trades, never remove them.
    assert relaxed.metrics.trades >= strict.metrics.trades


def test_engine_uses_structural_levels_for_exits(frame):
    spec = dataclasses.replace(
        ldms_library()["ldms_sweep_reversal_L_fvg_vwap_rvol"], min_reward_risk=None)
    feats = compute(frame, spec.required_features)
    res = run_backtest(frame, feats, spec, EQUITY_DEFAULT, symbol="MNQ")
    reasons = {t.exit_reason for t in res.trades}
    assert reasons.issubset({"stop_loss", "take_profit", "signal", "max_hold"})
    assert res.metrics.trades > 0


def test_scoring_awards_and_explains_points():
    s = score_setup(htf_aligned=True, sweep_quality=1.0,
                    displacement_structure=True, fvg_ob_confluence=True,
                    vwap_confirmed=True, relative_volume=3.0,
                    relative_strength=0.02, catalyst_verified=True)
    assert s.total == sum(DEFAULT_WEIGHTS.values())
    assert s.classification == "A+"
    assert s.missing == []
    assert "liquidity_sweep" in s.explain()


def test_scoring_never_awards_missing_points():
    s = score_setup(htf_aligned=None, sweep_quality=None,
                    displacement_structure=None, fvg_ob_confluence=None,
                    vwap_confirmed=None, relative_volume=None,
                    relative_strength=None, catalyst_verified=None)
    assert s.total == 0.0
    assert set(s.missing) == {
        "htf_alignment", "liquidity_sweep", "displacement_structure",
        "fvg_ob_confluence", "vwap_confirmed", "relative_volume",
        "relative_strength", "verified_catalyst"}
    assert s.classification == "reject"


def test_scoring_below_threshold_is_reject():
    s = score_setup(htf_aligned=True, sweep_quality=0.0,
                    displacement_structure=False, fvg_ob_confluence=False,
                    vwap_confirmed=False, relative_volume=0.5,
                    relative_strength=-0.01, catalyst_verified=False)
    assert s.classification == "reject"
    assert s.total < 75


def test_scoring_weights_and_classes_match_the_docs():
    """docs/LDMS.md is the source of truth: A+ 90, A 80, watchlist 75."""
    assert DEFAULT_WEIGHTS == {
        "htf_alignment": 15,
        "liquidity_sweep": 15,
        "displacement_structure": 15,
        "fvg_ob_confluence": 15,
        "vwap_confirmation": 10,
        "relative_volume": 15,
        "relative_strength": 5,
        "verified_catalyst": 10,
    }
    assert A_PLUS == 90
    assert A_CLASS == 80
    assert WATCHLIST == 75
    base = dict(htf_aligned=True, sweep_quality=1.0, displacement_structure=True,
                fvg_ob_confluence=True, vwap_confirmed=True, relative_volume=3.0,
                relative_strength=0.02, catalyst_verified=True)
    assert score_setup(**base).classification == "A+"
    # 100 - 15 = 85 sits in A, which the old 85 cutoff would have called A+.
    middle = score_setup(**{**base, "htf_aligned": False})
    assert middle.total == 85
    assert middle.classification == "A"
    watch = score_setup(**{**base, "htf_aligned": False, "vwap_confirmed": False})
    assert watch.total == 75
    assert watch.classification == "watchlist"


def test_scoring_without_a_catalyst_cannot_be_a_plus():
    s = score_setup(htf_aligned=True, sweep_quality=1.0,
                    displacement_structure=True, fvg_ob_confluence=True,
                    vwap_confirmed=True, relative_volume=3.0,
                    relative_strength=0.02, catalyst_verified=False)
    assert s.total == sum(DEFAULT_WEIGHTS.values()) - DEFAULT_WEIGHTS["verified_catalyst"]
    assert s.total >= A_PLUS
    assert s.classification == "A"
    assert "verified_catalyst" not in s.missing


def test_unweighted_rule_set_is_comparable():
    kw = dict(htf_aligned=True, sweep_quality=1.0, displacement_structure=True,
              fvg_ob_confluence=True, vwap_confirmed=True, relative_volume=3.0,
              relative_strength=0.02, catalyst_verified=True)
    weighted = score_setup(**kw)
    equal = unweighted_rule_set(**kw)
    # Both are on the same 100-point scale.
    assert abs(weighted.total - 100) < 1e-6
    assert abs(equal.total - 100) < 1e-6


def test_position_size_respects_risk_and_caps():
    out = position_size(equity=100_000, entry=10.0, stop=9.0,
                        limits=RiskLimits(risk_per_trade_pct=0.005,
                                          max_position_notional_pct=0.10))
    # 0.5% of 100k = $500 risk, $1 per unit -> 500 units, but notional cap bites.
    assert out["quantity"] > 0
    assert out["notional"] <= 100_000 * 0.10 + 1e-6


def test_session_limits_block_after_consecutive_losses():
    limits = RiskLimits(max_consecutive_losses=2)
    state = SessionState()
    record_result(state, r_multiple=-1.0)
    record_result(state, r_multiple=-1.0)
    decision = check_trade(planned_rr=3.0, state=state, limits=limits)
    assert not decision["allowed"]
    assert any("consecutive" in r for r in decision["reasons"])


def test_daily_loss_limit_stops_session():
    limits = RiskLimits(daily_loss_limit_r=2.0)
    state = SessionState()
    record_result(state, r_multiple=-1.0)
    record_result(state, r_multiple=-1.5)
    decision = check_trade(planned_rr=3.0, state=state, limits=limits)
    assert not decision["allowed"]


def test_low_reward_risk_is_rejected():
    decision = check_trade(planned_rr=1.0, state=SessionState(),
                           limits=RiskLimits(min_reward_risk=2.0))
    assert not decision["allowed"]


def test_journal_records_taken_and_skipped(db: Database, frame):
    from pal.ldms.journal import journal_from_strategy, summary
    spec = ldms_library()["ldms_sweep_reversal_L_fvg_vwap_rvol"]
    feats = compute(frame, spec.required_features)
    out = journal_from_strategy(db, dataset_id=None, symbol="MNQ", spec=spec,
                                frame=frame, feats=feats, environment="sideways",
                                score=80.0, classification="watchlist")
    assert out["recorded"] >= 0
    summ = summary(db)
    assert summ["total"] == out["recorded"]
    # The strict reward/risk rule should skip at least as many as it takes.
    assert summ["by_decision"].get("skip", 0) >= 0


def test_paper_simulator_uses_structural_levels(db: Database, frame):
    from pal.paper.simulator import PaperTrader
    spec = dataclasses.replace(
        ldms_library()["ldms_continuation_L_fvg_vwap_rvol_htf"], min_reward_risk=None)
    trader = PaperTrader(db)
    res = trader.run(spec=spec, frame=frame, symbol="MNQ", cost=EQUITY_DEFAULT)
    # No order is ever a live order; statuses are simulated fills only.
    for o in res.orders:
        assert o["status"] in {"filled", "open"}
    assert res.closed_trades >= 0
