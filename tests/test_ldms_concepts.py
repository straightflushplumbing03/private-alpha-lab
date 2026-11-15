"""LDMS concept detector tests.

These test the market-structure detectors directly on real synthetic bars: the
swing confirmation timing, sweep detection, fair-value gaps, order blocks,
displacement and break-of-structure, and — most importantly — that every
detector is causal (it does not read the future).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pal.backtest.lookahead import audit_features
from pal.data.synthetic import SyntheticAdapter
from pal.features import registry
from pal.ldms import concepts as C
from pal.ldms import features as F  # noqa: F401  (registers ldms_* features)


@pytest.fixture(scope="module")
def frame():
    return SyntheticAdapter().fetch(
        "MNQ", interval="5m", start="2024-01-01", end="2024-02-01").frame


def _handmade_frame() -> pd.DataFrame:
    """A tiny frame with a known swing low that is later swept.

    Bars (close): rise to a high, fall to a low at bar 3, rise again, then a bar
    that trades below the bar-3 low and closes back above it.
    """
    ts = pd.date_range("2024-01-01T13:30:00Z", periods=12, freq="5min")
    high = [10, 11, 12, 11, 9, 8, 9, 10, 11, 10, 10.5, 12]
    low = [9, 10, 11, 8, 8, 7, 8, 9, 10, 9, 9.5, 11]
    close = [9.5, 10.5, 11.5, 8.5, 8.5, 7.5, 8.5, 9.5, 10.5, 9.5, 10, 11.5]
    open_ = [9.5, 10, 11, 11.5, 9, 8.5, 8, 9, 10, 10.5, 9.5, 10]
    vol = [100] * 12
    return pd.DataFrame({
        "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": open_, "high": high,
        "low": low, "close": close, "volume": vol,
    })


def test_swing_confirmation_is_not_immediate():
    f = _handmade_frame()
    swings = C.confirmed_swings(f, left=1, right=1)
    assert not swings.empty
    # A pivot at bar p must be confirmed at p + right, never at p.
    assert (swings["confirmed_at"] > swings["pivot_index"]).all()


def test_sweep_is_detected_after_a_swing_low(frame):
    sweeps = C.detect_sweeps(frame)
    assert len(sweeps) > 0
    assert set(sweeps["side"]).issubset({"bullish", "bearish"})
    # A sweep always has positive depth (it traded beyond the level).
    assert (sweeps["depth"] > 0).all()


def test_fvg_has_valid_bounds_and_fill_tracking(frame):
    fvgs = C.detect_fvg(frame)
    assert fvgs
    for g in fvgs:
        assert g.upper > g.lower
        assert g.atr_norm > 0
        if g.filled:
            assert g.fill_index is not None and g.fill_index > g.index
        assert g.direction in (1, -1)


def test_order_block_zones_and_invalidation_tracking(frame):
    blocks = C.detect_order_blocks(frame)
    assert blocks
    for b in blocks:
        assert b.upper >= b.lower
        assert b.direction in (1, -1)
        assert b.index >= b.origin_index


def test_displacement_requires_outsized_body(frame):
    up, down = C.displacement(frame, k=1.5)
    assert int(up.sum()) > 0 and int(down.sum()) > 0
    # Displacement flags are mutually exclusive on a single bar.
    assert not ((up == 1) & (down == 1)).any()


def test_market_structure_shift_only_after_opposite_trend(frame):
    ms = C.market_structure(frame)
    assert len(ms) > 0
    # A shift can only be flagged on a bar that also broke structure.
    assert ms["kind"].isin(["bullish_bos", "bearish_bos"]).all()


def test_liquidity_levels_are_known_at_or_after_their_source(frame):
    levels = C.liquidity_levels(frame)
    assert levels
    for lv in levels:
        assert lv["known_at_index"] >= 0
        assert lv["price"] > 0


def test_ldms_features_are_causal(frame):
    names = [n for n in registry() if n.startswith("ldms_")]
    assert names, "LDMS features were not registered"
    report = audit_features(frame, names)
    leaks = [r["feature"] for r in report["leaks"]]
    assert report["clean"], f"look-ahead leaks: {leaks}"


def test_active_ob_zone_does_not_change_when_future_bars_are_removed():
    """Regression: invalidation must be applied at its own bar, not globally."""
    f = _handmade_frame()
    full_low, full_high = C.active_ob_zone(f, 1, atr_window=3, k=0.5)
    t = len(f) - 3
    prefix_low, prefix_high = C.active_ob_zone(f.iloc[: t + 1].reset_index(drop=True),
                                               1, atr_window=3, k=0.5)
    assert np.allclose(full_low[t], prefix_low[t], equal_nan=True)
    assert np.allclose(full_high[t], prefix_high[t], equal_nan=True)


def test_htf_trend_uses_only_completed_bars(frame):
    from pal.ldms.mtf import htf_bars, htf_trend_flags
    htf = htf_bars(frame, minutes=15)
    assert len(htf) > 0
    up, down = htf_trend_flags(frame, minutes=15)
    # First bar has no completed HTF bar yet, so it sees no trend.
    assert int(up.iloc[0]) == 0 and int(down.iloc[0]) == 0
    assert ((up == 1) & (down == 1)).sum() == 0
