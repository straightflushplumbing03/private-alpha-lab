import pandas as pd

from pal.apex import score_apex_snapshot


def _frame(n=30):
    return pd.DataFrame({
        "ts": pd.date_range("2026-12-01 14:30:00", periods=n, freq="5min", tz="UTC"),
        "open": [1.0] * n,
        "high": [1.02] * n,
        "low": [0.98] * n,
        "close": [1.01] * n,
        "volume": [150_000] * n,
    })


def _snapshot():
    return {
        "price": 1.01,
        "float_shares": 10_000_000,
        "rel_volume": 2.5,
        "premarket_volume": 1_200_000,
        "change_pct": 12.0,
        "vwap": 1.00,
        "ma_kind": "ema",
        "ma_values": {"ema_9": 1.005, "ema_20": 1.0},
    }


def test_apex_awards_full_points_for_measured_strong_setup():
    result = score_apex_snapshot(
        "TEST", _snapshot(), _frame(),
        metadata={"catalyst": True, "insider_buying": True},
        scanner_eligible=True,
    )
    assert result.score == 100
    assert result.grade == "ELITE"
    assert result.candidate is True
    assert result.confidence == 100
    assert result.missing_inputs == []


def test_missing_float_and_metadata_are_not_treated_as_zero_data():
    snap = _snapshot()
    snap["float_shares"] = None
    result = score_apex_snapshot("TEST", snap, _frame(), scanner_eligible=True)
    assert "float" in result.missing_inputs
    assert "catalyst" in result.missing_inputs
    assert "insider_buying" in result.missing_inputs
    assert result.confidence == 80
    assert result.candidate is True


def test_as_of_excludes_future_bars_from_consolidation_and_resistance():
    frame = _frame()
    frame.loc[len(frame)] = [
        pd.Timestamp("2026-12-02 15:00:00", tz="UTC"),
        1.0, 5.0, 0.5, 4.0, 9_000_000,
    ]
    result = score_apex_snapshot(
        "TEST", _snapshot(), frame,
        as_of="2026-12-01T17:00:00Z",
        scanner_eligible=True,
    )
    assert result.components["consolidation"]["value"] < 5
    assert result.components["resistance"]["value"]["prior_high"] < 2
