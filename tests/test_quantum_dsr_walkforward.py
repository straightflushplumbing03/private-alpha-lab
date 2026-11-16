"""Regression tests for the deflated-Sharpe and walk-forward fixes.

Bug A: ``deflated_sharpe_ratio`` deflated against a fixed variance of 1.0, so
the benchmark Sharpe was about 2.3 per period and every DSR was about 0.
Bug B: the Quantum walk-forward helper kept only the first 6 folds and never
re-ran the selection inside a fold.

Known answers for the DSR come from Bailey & Lopez de Prado (2014), "The
Deflated Sharpe Ratio", numerical example: T = 1250 daily returns, annualised
SR 2.5, N = 100 trials, cross-trial variance 0.5 (annualised), skew -3,
kurtosis 10 -> SR0 = 0.1132 per day and DSR = 0.9004; DSR = 0.9505 with
N = 46; DSR = 0.9505 under normal returns with N = 88.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

# Module-attribute access (not ``from ... import``) so each test fails on its
# own against the old code instead of the whole file failing to import.
from pal.backtest import validation as V
from pal.quantum import discover as D

PAPER_V = 0.5 / 250            # cross-trial variance, daily units
PAPER_SR = 2.5 / math.sqrt(250)  # observed Sharpe, daily units
PAPER_T = 1250


# -- Bug A: deflated Sharpe ----------------------------------------------
def test_expected_max_sharpe_matches_paper():
    assert V.expected_max_sharpe(100, variance_of_sharpe=PAPER_V) == pytest.approx(0.1132, abs=5e-5)


def test_dsr_matches_paper_example():
    dsr = V.deflated_sharpe_ratio(sharpe=PAPER_SR, n_obs=PAPER_T, n_trials=100,
                                skew=-3.0, kurtosis=10.0, variance_of_sharpe=PAPER_V)
    assert dsr == pytest.approx(0.9004, abs=5e-4)
    assert dsr < 0.95


def test_dsr_matches_paper_with_46_trials():
    dsr = V.deflated_sharpe_ratio(sharpe=PAPER_SR, n_obs=PAPER_T, n_trials=46,
                                skew=-3.0, kurtosis=10.0, variance_of_sharpe=PAPER_V)
    assert dsr == pytest.approx(0.9505, abs=5e-4)


def test_dsr_matches_paper_normal_returns_88_trials():
    dsr = V.deflated_sharpe_ratio(sharpe=PAPER_SR, n_obs=PAPER_T, n_trials=88,
                                variance_of_sharpe=PAPER_V)
    assert dsr == pytest.approx(0.9505, abs=5e-4)


def test_dsr_default_variance_is_null_sampling_variance_not_one():
    # A daily Sharpe of 0.1 (about 1.6 annualised) over 10 years, best of 60.
    # Old code: SR0 = 2.32 per day, so DSR was 0. With the null sampling
    # variance 1/(T-1), SR0 is about 0.047 and the DSR is high.
    n = 2520
    dsr = V.deflated_sharpe_ratio(sharpe=0.1, n_obs=n, n_trials=60)
    explicit = V.deflated_sharpe_ratio(sharpe=0.1, n_obs=n, n_trials=60,
                                     variance_of_sharpe=1.0 / (n - 1))
    assert dsr == pytest.approx(explicit)
    assert dsr > 0.99


def test_dsr_still_rejects_a_lucky_maximum():
    # Daily Sharpe 0.01 over 2 years, best of 1000 trials: consistent with luck.
    assert V.deflated_sharpe_ratio(sharpe=0.01, n_obs=504, n_trials=1000) < 0.05


def test_dsr_discriminates_between_strong_and_weak_results():
    strong = V.deflated_sharpe_ratio(sharpe=0.12, n_obs=1500, n_trials=100)
    weak = V.deflated_sharpe_ratio(sharpe=0.03, n_obs=1500, n_trials=100)
    assert strong > 0.95 > 0.5 > weak


def test_sharpe_moments_known_answer():
    x = np.array([0.01, -0.02, 0.03, 0.0, 0.02])
    m = V.sharpe_moments(x)
    assert m["n"] == 5
    assert m["sharpe"] == pytest.approx(x.mean() / x.std(ddof=1))
    c = x - x.mean()
    m2 = np.mean(c ** 2)
    assert m["skew"] == pytest.approx(np.mean(c ** 3) / m2 ** 1.5)
    assert m["kurtosis"] == pytest.approx(np.mean(c ** 4) / m2 ** 2)


def test_trial_variance_and_sampling_variance():
    assert V.trial_sharpe_variance([0.1, 0.2, None, float("nan"), 0.3]) == pytest.approx(0.01)
    assert V.trial_sharpe_variance([0.1]) is None
    assert V.sharpe_estimate_variance(101) == pytest.approx(0.01)


def test_search_dsr_uses_per_trade_units(monkeypatch):
    """run_search must deflate a per-trade Sharpe with a cross-trial variance."""
    import pal.quantum.discover as discover

    seen = []
    real = discover.deflated_sharpe_ratio

    def spy(**kwargs):
        seen.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(discover, "deflated_sharpe_ratio", spy)
    from tests.test_quantum import _frame
    result = D.run_search(_frame(240), symbol="QQQ", interval="5m", permutations=0,
                        max_hypotheses=12, seed=2)
    assert result["ok"] and seen
    for call in seen:
        assert "variance_of_sharpe" in call
        # Per-trade Sharpe of a noise strategy is far below 1 in magnitude.
        assert abs(call["sharpe"]) < 1.0
    assert result["dsr_trial_sharpe_variance"] is None or result["dsr_trial_sharpe_variance"] > 0


# -- Bug B: walk-forward with re-selection --------------------------------
def test_walk_forward_folds_anchored_and_partial_cover_whole_sample():
    folds = list(V.walk_forward_folds(1000, train_size=200, test_size=50, embargo=10,
                                    anchored=True, include_partial=True))
    # Full test windows start at 210, 260, ..., 910 (15 folds); a 40-bar
    # partial window 960-1000 covers the tail.
    assert len(folds) == 16
    assert all(tr[0] == 0 for tr, _ in folds)
    assert folds[-1][1] == (960, 1000)
    for tr, te in folds:
        assert te[0] - tr[1] == 10
    # Default behaviour (rolling, full windows only) is unchanged.
    rolling = list(V.walk_forward_folds(1000, train_size=200, test_size=50, embargo=10))
    assert len(rolling) == 15 and rolling[1][0][0] == 50


def test_quantum_fold_ranges_use_every_fold():
    # The research.py call shape: about 4,250 pre-holdout days, 1-bar horizon.
    folds = D._fold_ranges(4250, 1)
    # Old helper returned folds[:6] and stopped near day 3,150.
    assert len(folds) == 10
    assert all(train[0] == 0 for train, _ in folds)
    assert folds[-1][1][1] == 4250
    tests = [te for _, te in folds]
    for (a, b), (c, d) in zip(tests, tests[1:]):
        assert b == c  # test windows tile the sample with no gaps


def test_walk_forward_reselect_counts_folds_and_reselections():
    # Two arms; arm A is better in the first half, arm B in the second.
    n = 1200
    rng = np.random.default_rng(0)
    a = rng.normal(0, 1, n) + np.where(np.arange(n) < 600, 1.0, -1.0)
    b = rng.normal(0, 1, n) + np.where(np.arange(n) < 600, -1.0, 1.0)
    arms = {"A": a, "B": b}
    calls = []

    def select(tr):
        calls.append(tr)
        return max(arms, key=lambda k: arms[k][tr[0]:tr[1]][-200:].mean())

    def evaluate(choice, te):
        return float(arms[choice][te[0]:te[1]].mean())

    out = V.walk_forward_reselect(n, select=select, evaluate=evaluate,
                                train_size=300, test_size=100, embargo=5,
                                anchored=True)
    # Test windows start at 305, 405, ..., 1005; plus a 95-bar partial window.
    assert out["n_folds"] == 9 == len(calls)
    assert out["covers_through"] == n
    assert out["n_reselections"] >= 1
    picks = [f["selected"] for f in out["folds"]]
    assert picks[0] == "A" and picks[-1] == "B"
    for f in out["folds"]:
        assert f["train_range"][1] + 5 == f["test_range"][0]  # no leakage


def test_search_reports_reselection_walk_forward():
    from tests.test_quantum import _frame
    result = D.run_search(_frame(240), symbol="QQQ", interval="5m", permutations=0,
                        max_hypotheses=12, seed=2)
    assert result["ok"]
    wf = result["walk_forward_reselection"]
    assert wf, "every evaluated horizon reports a re-selection walk-forward"
    for label, summary in wf.items():
        assert summary["n_folds"] == len(summary["folds"])
        assert summary["anchored"] is True
        for fold in summary["folds"]:
            assert fold["train_range"][0] == 0
    tested = [t for t in result["trials"] if t.get("p_value") is not None]
    assert all("walk_forward_folds" in t for t in tested)
