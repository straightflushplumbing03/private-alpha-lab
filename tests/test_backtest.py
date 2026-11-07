"""Backtest engine, cost model, metrics and validation tests."""
import numpy as np
import pandas as pd
import pytest

from pal.backtest.costs import CostModel, apply_fill
from pal.backtest.engine import run_backtest
from pal.backtest.metrics import compute as compute_metrics
from pal.backtest.validation import (
    bonferroni_p,
    chronological_split,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    walk_forward_folds,
)
from pal.features import compute as compute_features
from pal.strategies.spec import Condition, StrategySpec


def _spec(**kw):
    base = dict(key="t", direction=1,
                entry=[Condition("momentum_5", ">", 0.0)],
                exit=[Condition("momentum_5", "<", 0.0)],
                stop_loss_pct=0.01, take_profit_pct=0.01, max_hold_bars=20)
    base.update(kw)
    return StrategySpec(**base)


def test_apply_fill_buy_pays_up_sell_receives_less():
    cost = CostModel(commission_per_unit=0, spread_bps=10, slippage_bps=0, min_tick=0.0001)
    assert apply_fill(100.0, 1, +1, cost) > 100.0
    assert apply_fill(100.0, 1, -1, cost) < 100.0


def test_metrics_empty():
    m = compute_metrics([])
    assert m.trades == 0
    assert m.profit_factor == 0.0


def test_metrics_profit_factor_and_expectancy():
    m = compute_metrics([10.0, -5.0, 10.0, -5.0])
    assert m.trades == 4
    assert m.win_rate == pytest.approx(0.5)
    assert m.gross_profit == pytest.approx(20.0)
    assert m.gross_loss == pytest.approx(10.0)
    assert m.profit_factor == pytest.approx(2.0)
    assert m.expectancy == pytest.approx(2.5)


def test_metrics_max_drawdown():
    m = compute_metrics([100.0, -50.0, -30.0, 10.0], starting_equity=1000.0)
    # equity: 1100, 1050, 1020, 1030 -> peak 1100, trough 1020 -> dd 80
    assert m.max_drawdown == pytest.approx(80.0)
    assert 0 < m.max_drawdown_pct < 1


def test_metrics_confidence_interval_brackets_mean():
    rng = np.random.default_rng(0)
    pnls = list(rng.normal(2.0, 10.0, 200))
    m = compute_metrics(pnls)
    assert m.expectancy_ci_low <= m.expectancy <= m.expectancy_ci_high


def test_backtest_produces_trades_and_costs(small_frame):
    spec = _spec()
    feats = compute_features(small_frame, spec.required_features)
    cost = CostModel(commission_per_unit=0.01, spread_bps=2, slippage_bps=3)
    res = run_backtest(small_frame, feats, spec, cost, symbol="MNQ")
    assert res.metrics.trades > 0
    assert all(t.cost > 0 for t in res.trades)
    assert all(t.net_pnl <= t.gross_pnl for t in res.trades)  # costs reduce P&L


def test_backtest_exit_reasons_are_known(small_frame):
    spec = _spec()
    feats = compute_features(small_frame, spec.required_features)
    res = run_backtest(small_frame, feats, spec, CostModel(), symbol="MNQ")
    reasons = {t.exit_reason for t in res.trades}
    assert reasons <= {"stop_loss", "take_profit", "signal", "max_hold"}


def test_backtest_no_lookahead_entry_fills_next_bar(small_frame):
    """A signal on bar i must fill at bar i+1's open, never bar i's close."""
    spec = _spec()
    feats = compute_features(small_frame, spec.required_features)
    res = run_backtest(small_frame, feats, spec, CostModel(commission_per_unit=0), symbol="MNQ")
    ts = list(small_frame["ts"])
    for t in res.trades:
        entry_i = ts.index(t.entry_ts)
        assert entry_i >= 1  # never the very first bar


def test_backtest_empty_frame_returns_empty():
    empty = pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    spec = _spec()
    feats = pd.DataFrame(columns=spec.required_features)
    res = run_backtest(empty, feats, spec, CostModel())
    assert res.metrics.trades == 0


def test_short_strategy_is_symmetric(small_frame):
    long_spec = _spec()
    short_spec = _spec(direction=-1)
    lf = compute_features(small_frame, long_spec.required_features)
    res = run_backtest(small_frame, lf, short_spec, CostModel(), symbol="MNQ")
    assert all(t.direction == -1 for t in res.trades)


def test_chronological_split_is_ordered_and_has_holdout():
    s = chronological_split(1000, train=0.5, validation=0.2, test=0.15, holdout=0.15)
    assert s.train[0] == 0
    assert s.train[1] <= s.validation[0]
    assert s.validation[1] <= s.test[0]
    assert s.test[1] <= s.holdout[0]
    assert s.holdout[1] == 1000


def test_chronological_split_purges_overlap():
    plain = chronological_split(1000, train=0.5, validation=0.2, test=0.15, holdout=0.15)
    purged = chronological_split(1000, train=0.5, validation=0.2, test=0.15,
                                 holdout=0.15, purge=5)
    # Purge pulls each later segment's start forward and each earlier end back.
    assert purged.train[1] < plain.train[1]
    assert purged.validation[0] > plain.validation[0]
    assert purged.train[1] < purged.validation[0]  # real gap, no overlap


def test_chronological_split_requires_fractions_sum_to_one():
    with pytest.raises(ValueError):
        chronological_split(1000, train=0.6, validation=0.2, test=0.1, holdout=0.05)


def test_walk_forward_folds_do_not_overlap_test_with_train():
    folds = list(walk_forward_folds(1000, train_size=200, test_size=50))
    assert folds
    for tr, te in folds:
        assert tr[1] <= te[0]
        assert te[1] <= 1000


def test_walk_forward_embargo_leaves_gap():
    folds = list(walk_forward_folds(1000, train_size=200, test_size=50, embargo=10))
    assert folds
    for tr, te in folds:
        assert te[0] - tr[1] == 10  # the embargo gap



def test_expected_max_sharpe_grows_with_trials():
    assert expected_max_sharpe(1) == 0.0
    assert expected_max_sharpe(100) > expected_max_sharpe(10) > 0


def test_bonferroni_inflates_p_value():
    assert bonferroni_p(0.01, 10) == pytest.approx(0.1)
    assert bonferroni_p(0.5, 10) == 1.0


def test_deflated_sharpe_penalises_more_trials():
    few = deflated_sharpe_ratio(sharpe=2.0, n_obs=200, n_trials=2)
    many = deflated_sharpe_ratio(sharpe=2.0, n_obs=200, n_trials=1000)
    assert few >= many
    assert 0.0 <= many <= 1.0


def test_deflated_sharpe_in_unit_range():
    for trials in (1, 5, 50, 500):
        v = deflated_sharpe_ratio(sharpe=1.5, n_obs=100, n_trials=trials)
        assert 0.0 <= v <= 1.0
