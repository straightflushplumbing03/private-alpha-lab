"""Intraday ingestion planning and session-aware completeness.

These tests are offline. They exercise the real session calendar and the real
plan builder, and they assert the honesty behaviour: a request longer than the
free source's rolling cap must be reported as *not* fully satisfiable with the
earliest free date given, never silently truncated.
"""
from __future__ import annotations

from pal.data.calendar import sessions_for
from pal.data.intraday import (
    FREE_INTRADAY_CAP_DAYS,
    plan_intraday,
    session_label,
)


def test_session_label_matches_asset_class():
    assert session_label("futures") == "futures_cme"
    assert session_label("equity") == "equity_regular"
    assert session_label("equity", extended_hours=True) == "equity_extended"


def test_short_request_is_fully_satisfiable():
    plan = plan_intraday("AAPL", asset_class="equity", interval="5m",
                         start="2024-01-01", end="2024-01-20")
    assert plan.satisfiable_free is True
    assert plan.effective_start == "2024-01-01"
    assert plan.free_cap_days == 60
    assert len(plan.sessions) > 0
    assert any("session windows" in n for n in plan.notes)


def test_long_request_is_flagged_with_earliest_free_date():
    plan = plan_intraday("AAPL", asset_class="equity", interval="1m",
                         start="2020-01-01", end="2024-01-01")
    assert plan.satisfiable_free is False
    assert plan.effective_start != "2020-01-01"
    assert any("caps" in n for n in plan.notes)
    # The earliest free date must be a real date, not the requested start.
    assert plan.effective_start > "2020-01-01"


def test_daily_interval_has_no_cap():
    plan = plan_intraday("SPY", asset_class="equity", interval="1d",
                         start="2000-01-01", end="2024-01-01")
    assert plan.satisfiable_free is True
    assert plan.free_cap_days is None


def test_extended_hours_note_present():
    plan = plan_intraday("AAPL", asset_class="equity", interval="5m",
                         start="2024-01-01", end="2024-01-10",
                         extended_hours=True)
    assert plan.session == "equity_extended"
    assert any("extended-hours" in n for n in plan.notes)


def test_futures_sessions_cover_weekends():
    """CME index futures trade Sunday night, so the grid is not weekdays-only."""
    windows = sessions_for("futures", "futures_cme", "2024-01-01", "2024-01-14")
    days = {w[0][:10] for w in windows}
    # 2024-01-07 is a Sunday and must appear for the futures calendar.
    assert "2024-01-07" in days


def test_plan_is_serialisable():
    plan = plan_intraday("MNQ", asset_class="futures", interval="1m",
                         start="2024-01-01", end="2024-01-10")
    d = plan.to_dict()
    assert d["symbol"] == "MNQ" and d["asset_class"] == "futures"
    assert d["session"] == "futures_cme"
    assert isinstance(d["notes"], list)


def test_caps_are_positive_ints_or_none():
    for interval, cap in FREE_INTRADAY_CAP_DAYS.items():
        assert cap is None or (isinstance(cap, int) and cap > 0), interval
