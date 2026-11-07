"""Feature library tests."""
import numpy as np
import pandas as pd
import pytest

from pal.data.synthetic import SyntheticAdapter
from pal.features import ALL_FEATURES, FEATURE_GROUPS, compute, registry


@pytest.fixture(scope="module")
def frame():
    return SyntheticAdapter().fetch(
        "MNQ", interval="5m", start="2024-01-01", end="2024-02-01").frame


def test_registry_is_populated():
    assert len(registry()) == len(ALL_FEATURES)
    assert "rel_volume" in registry()
    assert "opening_range_breakout" in registry()


def test_all_features_compute_without_error(frame):
    feats = compute(frame, ALL_FEATURES)
    assert feats.shape[0] == len(frame)
    assert feats.shape[1] == len(ALL_FEATURES)


def test_feature_groups_reference_real_features():
    for group, names in FEATURE_GROUPS.items():
        for n in names:
            assert n in registry(), f"{group}:{n} missing"


def test_rel_volume_is_positive(frame):
    feats = compute(frame, ["rel_volume"])
    valid = feats["rel_volume"].dropna()
    assert (valid >= 0).all()


def test_vwap_deviation_has_no_lookahead(frame):
    """VWAP deviation must use only past/current bars, so it is unaffected by
    truncating the future."""
    full = compute(frame, ["vwap_deviation"])["vwap_deviation"]
    cut = frame.iloc[: len(frame) // 2]
    part = compute(cut, ["vwap_deviation"])["vwap_deviation"]
    pd.testing.assert_series_equal(full.iloc[: len(part)].reset_index(drop=True),
                                   part.reset_index(drop=True))


def test_unknown_feature_raises(frame):
    with pytest.raises(KeyError):
        compute(frame, ["does_not_exist"])


def test_float_proxy_is_nan_without_float_column(frame):
    feats = compute(frame, ["float_proxy"])
    assert feats["float_proxy"].isna().all()
