"""Tests for the shared statistics layer.

The point of these tests is that the exact backend (scipy) and the fallback
agree where they should, and that the t-distribution p-value is *more*
conservative than the normal approximation on small samples. A regression that
silently reverts to the generous normal tail would make every small-sample
result look more significant than it is.
"""
from __future__ import annotations

import math

import pytest

from pal import stats
from pal.backtest.metrics import compute as compute_metrics


def test_backend_is_reported():
    assert stats.backend() in {"scipy", "stdlib_approximation"}


def test_normal_cdf_matches_known_values():
    assert stats.normal_cdf(0.0) == pytest.approx(0.5, abs=1e-9)
    assert stats.normal_cdf(1.96) == pytest.approx(0.975, abs=1e-3)
    assert stats.normal_cdf(-1.96) == pytest.approx(0.025, abs=1e-3)


def test_normal_ppf_inverts_cdf():
    for p in (0.001, 0.025, 0.5, 0.975, 0.999):
        assert stats.normal_cdf(stats.normal_ppf(p)) == pytest.approx(p, abs=1e-6)


def test_normal_ppf_handles_bounds():
    assert math.isnan(stats.normal_ppf(0.0))
    assert math.isnan(stats.normal_ppf(1.0))


def test_t_p_value_is_more_conservative_than_normal():
    """With few degrees of freedom the t tail is heavier than the normal tail.

    A p-value that ignores this is too small, i.e. it overstates significance.
    """
    t = 2.0
    df = 5
    t_p = stats.t_two_sided_p(t, df)
    normal_p = 2 * (1 - stats.normal_cdf(abs(t)))
    assert t_p > normal_p
    if stats.have_scipy():
        # With scipy present the t p-value must match the exact reference.
        from scipy import stats as scipy_stats

        assert t_p == pytest.approx(float(2 * scipy_stats.t.sf(t, df)), rel=1e-9)


def test_t_p_value_converges_to_normal_with_many_df():
    t = 2.0
    assert stats.t_two_sided_p(t, 100000) == pytest.approx(
        2 * (1 - stats.normal_cdf(t)), abs=1e-3)


def test_t_p_value_degenerate_df():
    assert stats.t_two_sided_p(2.0, 0) == 1.0


def test_metrics_record_the_stats_backend():
    pnls = [1.0, -0.5, 2.0, -1.0, 1.5, -0.25, 0.75, -0.5, 1.25, -0.75]
    m = compute_metrics(pnls, starting_equity=10_000.0)
    assert "p_value_backend" in m.extra
    assert m.extra["p_value_backend"] in {"scipy", "stdlib_approximation"}
    assert 0.0 <= m.p_value <= 1.0
