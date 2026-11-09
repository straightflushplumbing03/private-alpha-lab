"""Continuous futures series construction: roll handling and honesty rules."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pal.data.continuous import build_continuous, roll_artifact_bias


def _contract(label, prices, start_day):
    ts = pd.date_range(f"2024-01-{start_day:02d}", periods=len(prices), freq="D")
    return pd.DataFrame({
        "ts": [t.strftime("%Y-%m-%d") for t in ts],
        "open": prices, "high": [p + 0.5 for p in prices],
        "low": [p - 0.5 for p in prices], "close": prices,
        "volume": [1000] * len(prices),
    })


def test_unadjusted_preserves_raw_prices_and_reports_the_jump():
    a = _contract("MNQZ24", [100.0, 101.0, 102.0], 1)
    b = _contract("MNQH25", [105.0, 106.0], 4)  # 3-point calendar gap
    s = build_continuous([a, b], contract_labels=["MNQZ24", "MNQH25"],
                         method="unadjusted")
    assert list(s.frame["close"]) == [100.0, 101.0, 102.0, 105.0, 106.0]
    assert s.roll_count == 1
    art = s.artifact_summary()
    assert art["max_abs_gap"] == pytest.approx(3.0)
    assert art["method"] == "unadjusted"


def test_back_ratio_preserves_percentage_returns_across_the_roll():
    """Within-contract returns survive; the roll jump is removed by construction."""
    a = _contract("MNQZ24", [100.0, 110.0], 1)     # +10% within contract A
    b = _contract("MNQH25", [120.0, 132.0], 3)     # +10% within contract B
    s = build_continuous([a, b], contract_labels=["A", "B"], method="back_ratio")
    closes = s.frame["close"].to_numpy()
    rets = closes[1:] / closes[:-1] - 1
    assert rets[0] == pytest.approx(0.10, abs=1e-9)   # within A preserved
    assert rets[1] == pytest.approx(0.0, abs=1e-9)    # roll jump removed
    assert rets[2] == pytest.approx(0.10, abs=1e-9)   # within B preserved
    # Older segment was rescaled (levels are synthetic).
    assert closes[0] == pytest.approx(100.0 * (120.0 / 110.0), abs=1e-6)


def test_back_difference_preserves_absolute_point_moves():
    a = _contract("MNQZ24", [100.0, 101.0], 1)
    b = _contract("MNQH25", [105.0, 106.0], 3)
    s = build_continuous([a, b], contract_labels=["A", "B"],
                         method="back_difference")
    closes = s.frame["close"].to_numpy()
    diffs = np.diff(closes)
    assert diffs[0] == pytest.approx(1.0)   # within A preserved
    assert diffs[1] == pytest.approx(0.0)   # roll jump removed
    assert diffs[2] == pytest.approx(1.0)   # within B preserved


def test_originals_are_preserved_unchanged():
    a = _contract("A", [100.0, 101.0], 1)
    b = _contract("B", [105.0], 3)
    s = build_continuous([a, b], contract_labels=["A", "B"], method="back_ratio")
    assert set(s.original) == {"A", "B"}
    # The stored original must equal the raw input, not the adjusted one.
    assert list(s.original["A"]["close"]) == [100.0, 101.0]


def test_overlapping_contracts_are_rejected():
    a = _contract("A", [100.0, 101.0, 102.0], 1)
    b = _contract("B", [105.0, 106.0], 2)  # overlaps A on day 2-3
    with pytest.raises(ValueError, match="overlapping"):
        build_continuous([a, b], contract_labels=["A", "B"])


def test_unknown_method_is_rejected():
    a = _contract("A", [100.0], 1)
    with pytest.raises(ValueError, match="unknown roll method"):
        build_continuous([a], contract_labels=["A"], method="magic")


def test_empty_input_is_rejected():
    with pytest.raises(ValueError, match="no contract frames"):
        build_continuous([], contract_labels=[])


def test_mismatched_labels_rejected():
    a = _contract("A", [100.0], 1)
    with pytest.raises(ValueError, match="equal length"):
        build_continuous([a], contract_labels=["A", "B"])


def test_single_contract_has_no_rolls_and_is_not_overstated():
    a = _contract("A", [100.0, 101.0, 102.0], 1)
    s = build_continuous([a], contract_labels=["A"], method="back_ratio")
    assert s.roll_count == 0
    assert s.artifact_summary()["rolls"] == 0
    # No roll => the adjusted series equals the raw series.
    assert list(s.frame["close"]) == [100.0, 101.0, 102.0]


def test_roll_artifact_bias_quantifies_phantom_move():
    a = _contract("A", [100.0, 101.0], 1)
    b = _contract("B", [120.0, 121.0], 3)  # 19-point gap
    s = build_continuous([a, b], contract_labels=["A", "B"], method="unadjusted")
    bias = roll_artifact_bias(s)
    assert bias["rolls"] == 1
    assert bias["bias_ratio"] > 0


# -- service-level: real CSV datasets spliced through the real store --------

def _write_contract_csv(path, rows):
    path.write_text("ts,open,high,low,close,volume\n" + "\n".join(
        f"{ts},{o},{h},{l},{c},{v}" for ts, o, h, l, c, v in rows))


def test_service_splices_stored_csv_contracts(market, tmp_path):
    import json

    z = tmp_path / "z24.csv"
    h = tmp_path / "h25.csv"
    _write_contract_csv(z, [
        ("2024-03-01T14:30:00Z", 100, 100.5, 99.5, 100, 10),
        ("2024-03-04T14:30:00Z", 101, 101.5, 100.5, 101, 10),
    ])
    _write_contract_csv(h, [
        ("2024-03-05T14:30:00Z", 105, 105.5, 104.5, 105, 10),
        ("2024-03-06T14:30:00Z", 106, 106.5, 105.5, 106, 10),
    ])
    market.fetch_and_store("csv", "MNQZ24", interval="1m", start="2024-03-01",
                           end="2024-03-05", dataset_name="mnq_z24", path=str(z))
    market.fetch_and_store("csv", "MNQH25", interval="1m", start="2024-03-05",
                           end="2024-03-07", dataset_name="mnq_h25", path=str(h))

    out = market.build_continuous_dataset(
        name="mnq_continuous", symbol="MNQ",
        contracts=[("mnq_z24", "MNQZ24"), ("mnq_h25", "MNQH25")],
        method="back_ratio")
    assert out["rolls"] == 1
    assert out["contracts"] == ["MNQZ24", "MNQH25"]

    ds = market.get_dataset(out["dataset_id"])
    prov = json.loads(ds["provenance_json"])
    assert prov["source"] == "continuous_splice"
    assert "back_ratio" in prov["corporate_action"]
    # Originals are still stored and untouched.
    assert market.get_dataset(1)["name"] == "mnq_z24"
    frame = market.load_frame(out["dataset_id"])
    assert len(frame) == 4


def test_service_rejects_missing_contract_dataset(market):
    with pytest.raises(ValueError, match="not found"):
        market.build_continuous_dataset(
            name="x", symbol="MNQ",
            contracts=[("nope", "MNQZ24")], method="back_ratio")
