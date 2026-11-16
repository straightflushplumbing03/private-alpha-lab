"""Regression tests for the 2026-11-16 pre-market scan defects."""
import pandas as pd

from pal.scanner.session import annotate
from pal.scanner.snapshot import _apply_premarket, _prior_regular_close, SymbolSnapshot


def _bars(rows):
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def _friday_with_7pm_bar(pre_volume=0):
    rows = [
        ("2026-11-13T20:59:00Z", 7.0, 7.0, 6.98, 6.99, 1000),   # 15:59 ET regular
        ("2026-11-13T23:00:00Z", 6.95, 6.95, 6.95, 6.95, 0),    # 18:00 ET after-hours
        ("2026-11-14T00:00:00Z", 6.91, 6.91, 6.91, 6.91, 0),    # 19:00 ET -> 00:00 UTC Sat
        ("2026-11-16T12:00:00Z", 6.6, 6.6, 6.5, 6.52, pre_volume),  # 07:00 ET Monday pre
        ("2026-11-16T12:01:00Z", 6.52, 6.55, 6.5, 6.53, pre_volume),
    ]
    return annotate(_bars(rows))


def test_prior_close_ignores_extended_hours_midnight_utc_bar():
    ann = _friday_with_7pm_bar()
    close, day = _prior_regular_close(ann, "2026-11-16")
    assert (close, day) == (6.99, "2026-11-13")


def test_midnight_utc_intraday_bar_is_not_daily():
    ann = _friday_with_7pm_bar()
    row = ann.loc[ann["ts_utc"] == pd.Timestamp("2026-11-14T00:00:00Z")].iloc[0]
    assert not bool(row["is_daily"])
    assert row["phase"] != "regular"


def test_weeknight_8pm_bar_does_not_leak_into_next_session():
    rows = [
        ("2026-11-16T20:59:00Z", 5, 5, 5, 5.00, 100),   # Mon 15:59 ET
        ("2026-11-17T00:00:00Z", 4, 4, 4, 4.00, 0),     # Mon 19:00 ET (00:00 UTC Tue)
        ("2026-11-17T12:00:00Z", 5.5, 5.5, 5.5, 5.5, 10),
    ]
    ann = annotate(_bars(rows))
    assert _prior_regular_close(ann, "2026-11-17") == (5.0, "2026-11-16")
    assert set(ann.loc[ann["trade_date"] == "2026-11-17", "phase"]) == {"premarket"}


def test_official_close_column_preferred():
    rows = _bars([("2026-11-13T20:59:00Z", 0.76, 0.76, 0.76, 0.76, 1),
                  ("2026-11-16T12:00:00Z", 0.6, 0.6, 0.6, 0.6, 1)])
    rows["official_close"] = [0.7701, None]
    ann = annotate(rows)
    assert _prior_regular_close(ann, "2026-11-16") == (0.7701, "2026-11-13")


def test_all_zero_premarket_volume_is_unavailable_not_zero():
    ann = _friday_with_7pm_bar(pre_volume=0)
    snap = SymbolSnapshot(symbol="MARA", trade_date="2026-11-16")
    _apply_premarket(snap, ann)
    assert snap.premarket_volume is None
    assert snap.premarket_volume_source == "unavailable"


def test_real_premarket_volume_is_summed():
    ann = _friday_with_7pm_bar(pre_volume=250)
    snap = SymbolSnapshot(symbol="MARA", trade_date="2026-11-16")
    _apply_premarket(snap, ann)
    assert snap.premarket_volume == 500
    assert snap.premarket_volume_source == "bars"


def test_sip_delayed_end_is_at_least_15_minutes_old():
    from datetime import datetime, timezone
    from pal.data import alpaca_sip_delayed as sip
    now = datetime(2026, 11, 16, 14, 0, tzinfo=timezone.utc)
    assert (now - sip.delayed_end(now)).total_seconds() >= 15 * 60
