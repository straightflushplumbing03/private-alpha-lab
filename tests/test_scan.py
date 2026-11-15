"""Scanner / screener tests.

These exercise the real screening code paths against a real temporary SQLite
database and the real synthetic adapter. There are no mocks of the component
under test. The properties asserted are the ones that keep the scanner honest:
a criterion whose input is missing must never silently pass, a screen that
cannot be evaluated must not be reported as complete, and a recorded scan must
be immutable.
"""
from __future__ import annotations

import pandas as pd
import pytest

from pal.api.services import ResearchService
from pal.db import Database
from pal.scanner import (
    Criterion,
    PRESETS,
    STATE_FAIL,
    STATE_PASS,
    STATE_UNKNOWN,
    STATUS_DEGRADED,
    STATUS_MATCHED,
    STATUS_REJECTED,
    criteria_for_preset,
    scan,
    screen_frame,
)


@pytest.fixture()
def frame():
    """A small deterministic frame: one up-day then one down-day."""
    ts = pd.date_range("2024-01-02 13:30", periods=6, freq="5min", tz="UTC")
    return pd.DataFrame({
        "ts": ts,
        "open": [1.0, 1.1, 1.2, 1.3, 1.2, 1.1],
        "high": [1.1, 1.2, 1.3, 1.4, 1.3, 1.2],
        "low": [0.9, 1.0, 1.1, 1.2, 1.1, 1.0],
        "close": [1.1, 1.2, 1.3, 1.2, 1.1, 1.0],
        "volume": [1000, 1200, 1400, 1300, 1100, 900],
    })


def _svc(tmp_path):
    db = Database(tmp_path / "scan.sqlite3")
    db.initialize()
    return ResearchService(db), db


# -- criterion evaluation ------------------------------------------------

def test_criterion_passes_when_comparison_holds(frame):
    crit = Criterion("close", "between", 1.0, 1.05, label="price band")
    state, value = crit.evaluate(pd.DataFrame({"close": frame["close"]}), index=-1)
    assert state == STATE_PASS
    assert value == pytest.approx(1.0)


def test_criterion_fails_when_comparison_does_not_hold(frame):
    crit = Criterion("close", ">", 99.0)
    state, _ = crit.evaluate(pd.DataFrame({"close": frame["close"]}), index=-1)
    assert state == STATE_FAIL


def test_criterion_is_unknown_when_feature_column_absent(frame):
    crit = Criterion("float_proxy", "<", 25_000_000)
    state, value = crit.evaluate(pd.DataFrame({"close": frame["close"]}), index=-1)
    assert state == STATE_UNKNOWN
    assert value is None


def test_criterion_is_unknown_when_value_is_null(frame):
    feats = pd.DataFrame({"float_proxy": [float("nan")]})
    state, value = Criterion("float_proxy", "<", 1).evaluate(feats, index=-1)
    assert state == STATE_UNKNOWN
    assert value is None


# -- screen_frame honesty -------------------------------------------------

def test_missing_required_feature_makes_symbol_degraded_not_matched(frame):
    """The central honesty property: an unevaluable required criterion must not
    be reported as a match."""
    crit = [Criterion("close", "<", 2.0),
            Criterion("float_proxy", "<", 25_000_000, label="float < 25M")]
    result = screen_frame(symbol="ABCD", frame=frame, criteria=crit)
    assert result.status == STATUS_DEGRADED
    assert result.status != STATUS_MATCHED
    assert "float_proxy" in result.missing_features


def test_all_required_pass_gives_matched(frame):
    crit = [Criterion("close", "<", 2.0), Criterion("range_pct", ">=", 0.0)]
    result = screen_frame(symbol="ABCD", frame=frame, criteria=crit)
    assert result.status == STATUS_MATCHED
    assert result.matched


def test_failed_required_gives_rejected(frame):
    crit = [Criterion("close", ">", 99.0)]
    result = screen_frame(symbol="ABCD", frame=frame, criteria=crit)
    assert result.status == STATUS_REJECTED


def test_optional_unknown_does_not_degrade(frame):
    """An optional criterion that cannot be evaluated is simply not judged."""
    crit = [Criterion("close", "<", 2.0),
            Criterion("float_proxy", "<", 25_000_000, required=False)]
    result = screen_frame(symbol="ABCD", frame=frame, criteria=crit)
    assert result.status == STATUS_MATCHED


def test_empty_frame_is_degraded_with_every_criterion_unknown():
    crit = [Criterion("close", "<", 2.0), Criterion("rel_volume", ">=", 0.0)]
    result = screen_frame(symbol="ABCD", frame=pd.DataFrame(), criteria=crit)
    assert result.status == STATUS_DEGRADED
    assert all(c["state"] == STATE_UNKNOWN for c in result.checks)


def test_screen_uses_last_bar(frame):
    """A scanner answers 'does this match now', so the last bar decides."""
    crit = [Criterion("close", "<", 1.05)]
    result = screen_frame(symbol="ABCD", frame=frame, criteria=crit)
    assert result.status == STATUS_MATCHED  # last close is 1.0
    assert result.as_of.startswith("2024-01-02")


# -- scan() aggregate ----------------------------------------------------

def test_scan_report_status_is_degraded_when_a_criterion_is_unknown(frame):
    items = [({"id": 1, "symbol": "ABCD"}, frame)]
    report = scan(items, [Criterion("float_proxy", "<", 1)])
    assert report["status"] == "degraded"
    assert report["counts"]["matched"] == 0
    assert report["counts"]["degraded"] == 1
    assert report["missing_features"] == ["float_proxy"]


def test_scan_report_status_ok_when_everything_evaluated(frame):
    items = [({"id": 1, "symbol": "ABCD"}, frame)]
    report = scan(items, [Criterion("close", "<", 2.0)])
    assert report["status"] == "ok"
    assert report["counts"]["matched"] == 1


def test_scan_flags_unregistered_features(frame):
    items = [({"id": 1, "symbol": "ABCD"}, frame)]
    report = scan(items, [Criterion("not_a_real_feature", ">", 0)])
    assert "not_a_real_feature" in report["unregistered_features"]
    assert report["status"] == "degraded"


def test_scan_is_deterministic(frame):
    items = [({"id": 1, "symbol": "ABCD"}, frame)]
    crit = [Criterion("close", "<", 2.0)]
    a = scan(items, crit)
    b = scan(items, crit)
    assert a["counts"] == b["counts"]
    assert [r["symbol"] for r in a["matched"]] == [r["symbol"] for r in b["matched"]]


# -- presets -------------------------------------------------------------

def test_presets_are_present():
    assert set(PRESETS) >= {"equity-smallcap", "equity-liquid", "futures-index"}


def test_smallcap_preset_requires_float_and_premarket():
    feats = {c.feature for c in criteria_for_preset("equity-smallcap")}
    assert "float_proxy" in feats
    assert "premarket_volume" in feats


def test_unknown_preset_raises():
    with pytest.raises(KeyError):
        criteria_for_preset("no-such-preset")


# -- service integration + persistence -----------------------------------

def test_service_scan_records_and_is_append_only(tmp_path):
    svc, db = _svc(tmp_path)
    svc.data.fetch_and_store("synthetic", "ABCD", interval="5m",
                             start="2024-01-01", end="2024-02-01")
    report = svc.screen(preset="futures-index", record=True)
    assert report.get("scan_id")

    # the recorded row is readable back
    stored = svc.screens.get(report["scan_id"])
    assert stored is not None
    assert stored["preset"] == "futures-index"
    assert stored["counts"] == report["counts"]

    # and it cannot be deleted or modified
    with pytest.raises(Exception):
        db.execute("DELETE FROM screens")
    with pytest.raises(Exception):
        db.execute("UPDATE screens SET status='tampered'")


def test_service_scan_no_record_writes_nothing(tmp_path):
    svc, _ = _svc(tmp_path)
    svc.data.fetch_and_store("synthetic", "ABCD", interval="5m",
                             start="2024-01-01", end="2024-02-01")
    report = svc.screen(preset="futures-index", record=False)
    assert "scan_id" not in report
    assert svc.screen_history()["scans"] == []


def test_service_scan_needs_preset_or_criteria(tmp_path):
    svc, _ = _svc(tmp_path)
    with pytest.raises(ValueError):
        svc.screen(record=False)


def test_service_scan_restricts_to_symbol(tmp_path):
    svc, _ = _svc(tmp_path)
    svc.data.fetch_and_store("synthetic", "ABCD", interval="5m",
                             start="2024-01-01", end="2024-02-01")
    svc.data.fetch_and_store("synthetic", "WXYZ", interval="5m",
                             start="2024-01-01", end="2024-02-01")
    report = svc.screen(preset="futures-index", symbols=["ABCD"], record=False)
    screened = {r["symbol"] for bucket in ("matched", "degraded", "rejected")
                for r in report[bucket]}
    assert screened == {"ABCD"}
