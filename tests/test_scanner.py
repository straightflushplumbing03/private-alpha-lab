"""US equities scanner tests.

Every frame is built in memory. Nothing is downloaded and no order is sent.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from pal.data.base import MarketData, Provenance
from pal.data.universe import Universe
from pal.features import compute
from pal.scanner import ScannerConfig, ScannerEngine
from pal.scanner.session import annotate

ET = ZoneInfo("America/New_York")

_SECTIONS = (
    "price", "float_shares", "premarket_volume", "rel_volume", "momentum",
    "spread", "freshness", "vwap_reclaim", "vwap_rejection", "moving_average",
    "previous_day_high", "opening_range",
)


def et(date: str, hour: int, minute: int) -> str:
    stamp = datetime.fromisoformat(
        f"{date}T{hour:02d}:{minute:02d}"
    ).replace(tzinfo=ET)
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bar(date, hour, minute, price, volume, *, high=None, low=None, **extra):
    row = {
        "ts": et(date, hour, minute),
        "open": price,
        "high": price if high is None else high,
        "low": price if low is None else low,
        "close": price,
        "volume": volume,
    }
    row.update(extra)
    return row


def frame_from(rows) -> pd.DataFrame:
    return pd.DataFrame(rows)


def configured(**sections) -> ScannerConfig:
    """Enable only the named sections. Other checks are off."""
    data = {name: {"enabled": False} for name in _SECTIONS}
    for name, fields in sections.items():
        data[name] = {"enabled": True, **fields}
    return ScannerConfig.from_mapping(data)


def scan(frame, config=None, symbol="ABCD", **kwargs):
    result = ScannerEngine(config or ScannerConfig()).scan(
        frames={symbol: frame}, **kwargs)
    assert result.n_symbols == 1
    return result.results[0]


def check(row, name):
    found = [item for item in row.checks if item.name == name]
    assert len(found) == 1, name
    return found[0]


def textbook_rows():
    """A small-cap name that clears the default required filters on 2024-06-04."""
    return [
        bar("2024-06-03", 10, 0, 1.50, 100_000, high=1.55, low=1.40),
        bar("2024-06-04", 8, 0, 1.60, 1_500_001, high=1.62, low=1.58),
        bar("2024-06-04", 9, 30, 1.70, 50_000, high=1.72, low=1.65),
        bar("2024-06-04", 9, 35, 1.74, 50_000, high=1.80, low=1.68),
        bar("2024-06-04", 9, 40, 1.76, 50_000, high=1.78, low=1.70),
        bar("2024-06-04", 9, 45, 1.90, 50_000, high=1.92, low=1.75,
            **{"float": 8_000_000}),
    ]


# -- session clock -------------------------------------------------------

def test_premarket_and_open_follow_new_york_on_both_sides_of_dst():
    # 2024-06-04 is EDT (UTC-4). 2024-01-03 is EST (UTC-5).
    rows = [
        bar("2024-06-04", 3, 59, 1, 1),
        bar("2024-06-04", 4, 0, 1, 1),
        bar("2024-06-04", 9, 29, 1, 1),
        bar("2024-06-04", 9, 30, 1, 1),
        bar("2024-06-04", 15, 59, 1, 1),
        bar("2024-06-04", 16, 0, 1, 1),
        bar("2024-01-03", 3, 59, 1, 1),
        bar("2024-01-03", 4, 0, 1, 1),
        bar("2024-01-03", 9, 29, 1, 1),
        bar("2024-01-03", 9, 30, 1, 1),
    ]
    phases = list(annotate(frame_from(rows))["phase"])
    assert phases == [
        "closed", "premarket", "premarket", "regular", "regular", "afterhours",
        "closed", "premarket", "premarket", "regular",
    ]


def test_midnight_utc_bar_is_the_daily_session_not_the_previous_evening():
    frame = frame_from([{
        "ts": "2024-06-04T00:00:00Z",
        "open": 1, "high": 1, "low": 1, "close": 1, "volume": 10,
    }])
    row = annotate(frame).iloc[0]
    assert row["trade_date"] == "2024-06-04"
    assert row["phase"] == "regular"
    assert bool(row["is_daily"]) is True


def test_monday_open_2026_11_16_is_premarket_then_regular_on_the_new_york_clock():
    """2026-11-16 is a full cash session in EST (UTC-5), not a holiday."""
    rows = [
        bar("2026-11-15", 10, 0, 1, 1),  # Sunday
        bar("2026-11-16", 3, 59, 1, 1),
        bar("2026-11-16", 4, 0, 1, 1),
        bar("2026-11-16", 9, 29, 1, 1),
        bar("2026-11-16", 9, 30, 1, 1),
        bar("2026-11-16", 15, 59, 1, 1),
        bar("2026-11-16", 16, 0, 1, 1),
    ]
    phases = list(annotate(frame_from(rows))["phase"])
    assert phases == [
        "closed", "closed", "premarket", "premarket", "regular", "regular", "afterhours",
    ]
    # 09:30 ET is 14:30 UTC on this date.
    assert et("2026-11-16", 9, 30) == "2026-11-16T14:30:00Z"
    assert et("2026-11-16", 4, 0) == "2026-11-16T09:00:00Z"


def test_early_close_ends_the_regular_session_at_1300_new_york():
    rows = [
        bar("2026-11-27", 12, 59, 1, 1),
        bar("2026-11-27", 13, 0, 1, 1),
        bar("2026-11-27", 16, 30, 1, 1),
        bar("2026-11-27", 17, 0, 1, 1),
    ]
    phases = list(annotate(frame_from(rows))["phase"])
    assert phases == ["regular", "afterhours", "afterhours", "closed"]


def test_scan_names_unset_optional_credentials(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    result = ScannerEngine().scan(frames={"ABCD": frame_from([
        bar("2026-11-16", 8, 15, 1.2, 1000),
    ])})
    assert result.missing_credentials == [
        "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY", "FINNHUB_API_KEY",
    ]
    payload = result.to_dict()
    assert payload["live_trading"] is False
    assert payload["clock"]["timezone"] == "America/New_York"
    assert payload["clock"]["live_trading"] is False
    blob = json.dumps(payload)
    assert "ALPACA_API_SECRET_KEY" in blob


def test_weekends_and_holidays_are_closed():
    rows = [
        bar("2024-06-08", 10, 0, 1, 1),  # Saturday
        bar("2024-07-04", 10, 0, 1, 1),  # Independence Day
    ]
    ann = annotate(frame_from(rows))
    assert list(ann["phase"]) == ["closed", "closed"]
    assert bool(ann.iloc[0]["is_weekend"]) is True
    assert bool(ann.iloc[1]["is_holiday"]) is True


# -- config --------------------------------------------------------------

def test_defaults_match_the_research_universe():
    cfg = ScannerConfig()
    assert cfg.price.min_price == 0.50
    assert cfg.price.max_price == 5.00
    assert cfg.price.mode == "required"
    assert cfg.float_shares.max_shares == 25_000_000
    assert cfg.float_shares.mode == "preferred"
    assert cfg.float_shares.missing == "skip"
    assert cfg.premarket_volume.min_shares == 1_000_000
    assert cfg.premarket_volume.op == "gt"
    assert cfg.rel_volume.min_multiple == 2.0
    assert cfg.rel_volume.baseline == "prior_session_average"
    assert cfg.momentum.min_pct == 10.0
    assert cfg.momentum.max_pct == 80.0
    assert cfg.spread.max_abs == 0.05
    assert cfg.spread.max_pct == 0.02
    assert cfg.spread.mode == "preferred"
    assert cfg.opening_range.window_minutes == 15
    assert cfg.moving_average.periods == (9, 20)
    assert cfg.vwap_rejection.score_mode == "info"
    assert "live" not in cfg.to_dict()


def test_environment_and_mapping_overrides(monkeypatch):
    monkeypatch.setenv("PAL_SCAN_PRICE_MIN", "1")
    monkeypatch.setenv("PAL_SCAN_PRICE_MAX", "4")
    monkeypatch.setenv("PAL_SCAN_RVOL_MIN", "3")
    monkeypatch.setenv("PAL_SCAN_RVOL_BASELINE", "trailing_bars")
    monkeypatch.setenv("PAL_SCAN_ORB_WINDOW", "5")
    monkeypatch.setenv("PAL_SCAN_MA_PERIODS", "9,20")
    monkeypatch.setenv("PAL_SCAN_FLOAT_MODE", "required")
    monkeypatch.setenv("PAL_SCAN_SPREAD_ENABLED", "off")
    cfg = ScannerConfig.from_env()
    assert cfg.price.min_price == 1
    assert cfg.price.max_price == 4
    assert cfg.rel_volume.min_multiple == 3
    assert cfg.rel_volume.baseline == "trailing_bars"
    assert cfg.opening_range.window_minutes == 5
    assert cfg.moving_average.periods == (9, 20)
    assert cfg.float_shares.mode == "required"
    assert cfg.spread.enabled is False
    over = cfg.overridden({"momentum": {"min_pct": 5, "max_pct": 50}})
    assert over.momentum.min_pct == 5
    assert over.price.min_price == 1  # env value kept
    assert ScannerConfig.from_mapping({"float": {"max_shares": 1_000}}).float_shares.max_shares == 1_000


def test_bad_config_is_rejected():
    with pytest.raises(ValueError):
        ScannerConfig.from_mapping({"price": {"min_price": 8, "max_price": 1}})
    with pytest.raises(ValueError):
        ScannerConfig.from_mapping({"not_a_filter": {}})
    with pytest.raises(ValueError):
        ScannerConfig.from_mapping({"rel_volume": {"baseline": "yesteryear"}})
    with pytest.raises(ValueError):
        ScannerConfig.from_mapping({"opening_range": {"direction": "sideways"}})


# -- filters -------------------------------------------------------------

def test_price_band_is_inclusive():
    cfg = configured(price={})
    for price, status in ((0.50, "pass"), (5.0, "pass"), (0.49, "fail"), (5.01, "fail")):
        row = scan(frame_from([bar("2024-06-04", 10, 0, price, 100)]), cfg)
        assert check(row, "price").status == status
        assert row.eligible is (status == "pass")


def test_float_under_25_million_scores_and_does_not_exclude():
    cfg = configured(price={}, float_shares={})
    low = scan(frame_from([bar("2024-06-04", 10, 0, 2, 100, **{"float": 24_999_999})]), cfg)
    exact = scan(frame_from([bar("2024-06-04", 10, 0, 2, 100, **{"float": 25_000_000})]), cfg)
    missing = scan(frame_from([bar("2024-06-04", 10, 0, 2, 100)]), cfg)
    assert check(low, "float").status == "pass"
    assert check(exact, "float").status == "fail"
    assert check(missing, "float").status == "skip"
    assert "not treated as zero" in check(missing, "float").reason
    assert low.eligible and exact.eligible and missing.eligible
    assert low.score == pytest.approx(100)
    assert exact.score == pytest.approx(50)
    assert missing.score == pytest.approx(100)


def test_required_float_can_fail_closed_on_missing_data():
    cfg = configured(float_shares={"mode": "required", "missing": "fail"})
    row = scan(frame_from([bar("2024-06-04", 10, 0, 2, 100)]), cfg)
    assert check(row, "float").status == "fail"
    assert row.blockers == ["float"]
    assert row.eligible is False


def test_premarket_volume_is_strictly_greater_than_one_million():
    cfg = configured(premarket_volume={})

    def volume_of(*bars_):
        row = scan(frame_from(list(bars_)), cfg)
        return check(row, "premarket_volume")

    exact = volume_of(bar("2024-06-04", 8, 0, 1, 1_000_000))
    over = volume_of(bar("2024-06-04", 8, 0, 1, 1_000_001))
    early = volume_of(
        bar("2024-06-04", 3, 59, 1, 5_000_000),
        bar("2024-06-04", 8, 0, 1, 10),
    )
    assert exact.status == "fail"
    assert over.status == "pass"
    assert early.details["premarket_volume"] == 10
    assert early.status == "fail"


def test_premarket_column_is_not_double_counted_and_placeholder_zero_is_missing():
    cfg = configured(premarket_volume={})
    repeated = scan(frame_from([
        bar("2024-06-04", 10, 0, 1, 100, premarket_volume=2_000_000),
        bar("2024-06-04", 10, 5, 1, 100, premarket_volume=2_000_000),
    ]), cfg)
    assert check(repeated, "premarket_volume").status == "pass"
    assert check(repeated, "premarket_volume").details["premarket_volume"] == 2_000_000

    parts = scan(frame_from([
        bar("2024-06-04", 10, 0, 1, 100, premarket_volume=400_000),
        bar("2024-06-04", 10, 5, 1, 100, premarket_volume=700_000),
    ]), cfg)
    assert check(parts, "premarket_volume").details["premarket_volume"] == 1_100_000

    placeholder = scan(frame_from([
        bar("2024-06-04", 10, 0, 1, 100, premarket_volume=0),
    ]), cfg)
    assert check(placeholder, "premarket_volume").status == "fail"
    assert check(placeholder, "premarket_volume").details["missing"] is True


def test_relative_volume_baseline_excludes_the_scan_session():
    cfg = configured(rel_volume={})

    def at(premarket, regular):
        rows = [
            bar("2024-06-03", 10, 0, 1.5, 100_000),
            bar("2024-06-04", 8, 0, 1.6, premarket),
            bar("2024-06-04", 10, 0, 1.7, regular),
        ]
        return scan(frame_from(rows), cfg)

    exact = at(150_000, 50_000)  # 200_000 / 100_000 = 2
    under = at(149_999, 50_000)  # 199_999 / 100_000
    assert check(exact, "rel_volume").status == "pass"
    assert check(exact, "rel_volume").details["rel_volume"] == pytest.approx(2.0)
    assert check(under, "rel_volume").status == "fail"
    assert "not time-of-day adjusted" in check(exact, "rel_volume").reason
    assert check(exact, "rel_volume").details["baseline_sessions"] == 1


def test_trailing_bar_relative_volume_matches_the_feature_library():
    rows = [bar("2024-06-04", 10, i, 1.2, 1_000 + i * 50) for i in range(25)]
    frame = frame_from(rows)
    library = float(compute(frame, ["rel_volume"])["rel_volume"].iloc[-1])
    row = scan(frame, configured(rel_volume={"baseline": "trailing_bars"}))
    assert row.snapshot["bar_rel_volume"] == pytest.approx(library)
    assert row.snapshot["rel_volume"] == pytest.approx(library)
    assert "pal.features.rel_volume" in check(row, "rel_volume").reason


def test_relative_volume_is_missing_without_a_baseline():
    row = scan(
        frame_from([bar("2024-06-04", 10, 0, 1, 50_000)]),
        configured(rel_volume={}),
    )
    assert check(row, "rel_volume").status == "fail"
    assert check(row, "rel_volume").details["missing"] is True


def test_momentum_band_is_inclusive():
    cfg = configured(momentum={})

    def change(last):
        rows = [
            bar("2024-06-03", 10, 0, 1.0, 1_000),
            bar("2024-06-04", 10, 0, last, 1_000),
        ]
        return check(scan(frame_from(rows), cfg), "momentum").status

    assert change(1.1) == "pass"      # +10%
    assert change(1.8) == "pass"      # +80%
    assert change(1.099) == "fail"    # +9.9%
    assert change(1.801) == "fail"    # +80.1%
    assert change(1.25) == "pass"     # +25%


def test_spread_absolute_and_percent_combine_and_missing_quotes_skip():
    cfg = configured(price={}, spread={})
    tight = scan(frame_from([
        bar("2024-06-04", 10, 0, 2, 100, bid=1.00, ask=1.02),
    ]), cfg)
    wide_pct = scan(frame_from([
        bar("2024-06-04", 10, 0, 2, 100, bid=1.00, ask=1.03),
    ]), cfg)
    either = scan(frame_from([
        bar("2024-06-04", 10, 0, 2, 100, bid=1.00, ask=1.03),
    ]), configured(price={}, spread={"combine": "or"}))
    no_quote = scan(frame_from([bar("2024-06-04", 10, 0, 2, 100)]), cfg)
    crossed = scan(frame_from([
        bar("2024-06-04", 10, 0, 2, 100, bid=1.05, ask=1.00),
    ]), cfg)
    assert check(tight, "spread").status == "pass"
    assert check(wide_pct, "spread").status == "fail"  # 3 cents is inside $0.05 but outside 2%
    assert check(either, "spread").status == "pass"
    assert check(no_quote, "spread").status == "skip"
    assert no_quote.eligible is True
    assert check(crossed, "spread").status == "skip"


def test_freshness_uses_as_of_and_is_skipped_without_it():
    frame = frame_from([bar("2024-06-04", 10, 0, 2, 100)])
    cfg = configured(price={}, freshness={})
    stale = scan(frame, cfg, as_of=et("2024-06-04", 12, 0))
    fresh = scan(frame, cfg, as_of=et("2024-06-04", 10, 10))
    aligned = scan(frame, cfg)
    assert check(stale, "freshness").status == "fail"
    assert stale.eligible is False
    assert check(fresh, "freshness").status == "pass"
    assert fresh.eligible is True
    assert check(aligned, "freshness").status == "skip"
    assert aligned.eligible is True


def test_disabled_filter_does_not_gate():
    row = scan(
        frame_from([
            bar("2024-06-03", 10, 0, 1.0, 1_000),
            bar("2024-06-04", 10, 0, 10.0, 1_000),  # outside the price band, +900%
        ]),
        configured(momentum={"min_pct": 10, "max_pct": 1000}),
    )
    assert check(row, "price").status == "disabled"
    assert check(row, "momentum").status == "pass"
    assert row.eligible is True


# -- signals -------------------------------------------------------------

def test_vwap_reclaim_and_rejection_match_the_feature_library():
    reclaim = frame_from([
        bar("2024-06-04", 10, 0, 10, 100),
        bar("2024-06-04", 10, 1, 8, 100),
        bar("2024-06-04", 10, 2, 8, 100),
        bar("2024-06-04", 10, 3, 14, 100),
    ])
    feats = compute(reclaim, ["vwap_reclaim", "vwap_rejection"])
    assert int(feats["vwap_reclaim"].iloc[-1]) == 1
    assert int(feats["vwap_rejection"].iloc[-1]) == 0
    row = scan(reclaim, configured(vwap_reclaim={}, vwap_rejection={}))
    assert check(row, "vwap_reclaim").status == "pass"
    assert check(row, "vwap_rejection").status == "fail"
    assert row.snapshot["feature_vwap_reclaim"] == 1

    reject = frame_from([
        bar("2024-06-04", 10, 0, 10, 100),
        bar("2024-06-04", 10, 1, 12, 100),
        bar("2024-06-04", 10, 2, 12, 100),
        bar("2024-06-04", 10, 3, 8, 100),
    ])
    feats = compute(reject, ["vwap_reclaim", "vwap_rejection"])
    assert int(feats["vwap_rejection"].iloc[-1]) == 1
    row = scan(reject, configured(vwap_reclaim={}, vwap_rejection={}))
    assert check(row, "vwap_rejection").status == "pass"
    assert check(row, "vwap_reclaim").status == "fail"


def test_vwap_day_boundary_is_not_treated_as_a_cross():
    # Yesterday closed above its VWAP. Today's first bar is a new VWAP, so the
    # library flag can fire on the seam. The scanner ignores that seam.
    rows = [
        bar("2024-06-03", 10, 0, 10, 100),
        bar("2024-06-03", 10, 1, 12, 100),
        bar("2024-06-04", 10, 0, 8, 100),
    ]
    frame = frame_from(rows)
    assert int(compute(frame, ["vwap_rejection"])["vwap_rejection"].iloc[-1]) == 1
    row = scan(frame, configured(vwap_rejection={}))
    assert row.snapshot["feature_vwap_rejection"] == 1
    assert check(row, "vwap_rejection").status == "fail"
    assert "no VWAP rejection" in check(row, "vwap_rejection").reason


def test_as_of_hides_a_reclaim_that_has_not_happened_yet():
    rows = [
        bar("2024-06-04", 10, 0, 10, 100),
        bar("2024-06-04", 10, 1, 8, 100),
        bar("2024-06-04", 10, 2, 8, 100),
        bar("2024-06-04", 10, 3, 14, 100),
    ]
    row = scan(
        frame_from(rows),
        configured(vwap_reclaim={}),
        as_of=rows[2]["ts"],
    )
    assert row.snapshot["price"] == 8
    assert check(row, "vwap_reclaim").status == "fail"


def test_vwap_reclaim_lookback_can_see_a_cross_that_is_still_holding():
    rows = [
        bar("2024-06-04", 10, 0, 10, 100),
        bar("2024-06-04", 10, 1, 8, 100),
        bar("2024-06-04", 10, 2, 8, 100),
        bar("2024-06-04", 10, 3, 14, 100),
        bar("2024-06-04", 10, 4, 13, 100),
    ]
    frame = frame_from(rows)
    tight = scan(frame, configured(vwap_reclaim={"lookback_bars": 1}))
    wide = scan(frame, configured(vwap_reclaim={"lookback_bars": 2}))
    assert check(tight, "vwap_reclaim").status == "fail"
    assert check(wide, "vwap_reclaim").status == "pass"


def test_opening_range_windows_and_pending_state():
    def bars_until(last_hour, last_minute, last_price, high=1.70):
        rows = [
            bar("2024-06-04", 9, 30, 1.6, 100, high=high, low=1.50),
            bar("2024-06-04", 9, 35, 1.62, 100, high=1.66, low=1.55),
        ]
        if (last_hour, last_minute) != (9, 35):
            rows.append(bar("2024-06-04", last_hour, last_minute, last_price, 100,
                            high=last_price, low=last_price - 0.05))
        return frame_from(rows)

    # 15-minute window ends at 09:45. A 09:35 print is still inside it.
    pending = scan(
        bars_until(9, 35, 1.62),
        configured(opening_range={"window_minutes": 15}),
    )
    assert check(pending, "opening_range").status == "pending"

    held = scan(
        bars_until(9, 45, 1.90, high=1.70),
        configured(opening_range={"window_minutes": 15}),
    )
    assert check(held, "opening_range").status == "pass"
    assert check(held, "opening_range").details["orb_high"] == pytest.approx(1.70)

    failed = scan(
        bars_until(9, 45, 1.60, high=1.70),
        configured(opening_range={"window_minutes": 15}),
    )
    assert check(failed, "opening_range").status == "fail"

    five = scan(frame_from([
        bar("2024-06-04", 9, 30, 1.6, 100, high=1.70, low=1.50),
        bar("2024-06-04", 9, 35, 1.80, 100, high=1.85, low=1.70),
    ]), configured(opening_range={"window_minutes": 5}))
    assert check(five, "opening_range").status == "pass"

    thirty = scan(
        frame_from([
            bar("2024-06-04", 9, 30, 1.6, 100, high=2.0, low=1.4),
            bar("2024-06-04", 9, 50, 1.7, 100, high=2.1, low=1.5),
            bar("2024-06-04", 10, 0, 2.4, 100, high=2.5, low=2.2),
        ]),
        configured(opening_range={"window_minutes": 30}),
    )
    assert check(thirty, "opening_range").status == "pass"
    assert check(thirty, "opening_range").details["orb_high"] == pytest.approx(2.1)


def test_opening_range_feature_is_not_the_scanner_check():
    """The feature waits for the 15-minute cash window. The scanner does too.

    At 09:35 both are still incomplete: the feature is 0 because the opening
    range has not closed, and the scanner's own 15-minute check is pending.
    The scanner does not read ``opening_range_breakout``.
    """
    rows = [
        bar("2024-06-04", 9, 30, 1.5, 100, high=2.0, low=1.4),
        bar("2024-06-04", 9, 35, 2.1, 100, high=2.2, low=1.6),
    ]
    frame = frame_from(rows)
    assert int(compute(frame, ["opening_range_breakout"])["opening_range_breakout"].iloc[-1]) == 0
    row = scan(frame, configured(opening_range={"window_minutes": 15}))
    assert check(row, "opening_range").status == "pending"


def test_opening_range_direction_hold_and_coarse_bars():
    rows = [
        bar("2024-06-04", 9, 30, 2.0, 100, high=2.2, low=1.8),
        bar("2024-06-04", 9, 35, 2.6, 100, high=2.7, low=2.4),
        bar("2024-06-04", 9, 40, 2.0, 100, high=2.1, low=1.9),
    ]
    frame = frame_from(rows)
    held = scan(frame, configured(opening_range={"window_minutes": 5, "hold": True}))
    touched = scan(frame, configured(opening_range={"window_minutes": 5, "hold": False}))
    down = scan(frame, configured(opening_range={
        "window_minutes": 5, "direction": "down", "hold": True}))
    assert check(held, "opening_range").status == "fail"
    assert check(touched, "opening_range").status == "pass"
    assert check(down, "opening_range").status == "fail"

    coarse = scan(frame_from([
        bar("2024-06-04", 9, 30, 2, 100, high=3, low=1),
        bar("2024-06-04", 9, 45, 4, 100, high=4, low=3),
    ]), configured(opening_range={"window_minutes": 5, "missing": "fail"}))
    assert check(coarse, "opening_range").status == "fail"
    assert check(coarse, "opening_range").details["missing"] is True
    assert "coarser" in check(coarse, "opening_range").reason


def test_required_opening_range_pending_blocks_eligibility():
    row = scan(frame_from([
        bar("2024-06-04", 9, 30, 1.6, 100, high=1.7, low=1.5),
    ]), configured(opening_range={"mode": "required", "window_minutes": 15}))
    assert check(row, "opening_range").status == "pending"
    assert row.eligible is False


def test_previous_day_high_break_is_strict():
    def today(close, high):
        return frame_from([
            bar("2024-06-03", 10, 0, 2.0, 1_000, high=2.50, low=1.8),
            bar("2024-06-04", 10, 0, close, 1_000, high=high, low=close - 0.1),
        ])

    equal = scan(today(2.50, 2.50), configured(previous_day_high={}))
    over = scan(today(2.51, 2.51), configured(previous_day_high={}))
    by_high = scan(today(2.40, 2.60), configured(previous_day_high={"trigger": "high"}))
    by_close = scan(today(2.40, 2.60), configured(previous_day_high={"trigger": "close"}))
    assert check(equal, "previous_day_high").status == "fail"
    assert check(over, "previous_day_high").status == "pass"
    assert check(by_high, "previous_day_high").status == "pass"
    assert check(by_close, "previous_day_high").status == "fail"


def test_premarket_can_break_the_prior_regular_high():
    row = scan(frame_from([
        bar("2024-06-03", 10, 0, 2.0, 1_000, high=2.20, low=1.8),
        bar("2024-06-04", 8, 0, 2.30, 1_000, high=2.40, low=2.1),
    ]), configured(previous_day_high={}))
    assert check(row, "previous_day_high").status == "pass"
    assert row.snapshot["phase"] == "premarket"


def test_moving_average_confirmation_and_stacking():
    def from_prices(prices):
        rows = []
        for i, price in enumerate(prices):
            hour, minute = divmod(10 * 60 + i, 60)
            rows.append(bar("2024-06-04", hour, minute, float(price), 1_000))
        return frame_from(rows)

    rising = from_prices(range(1, 31))
    row = scan(rising, configured(moving_average={}))
    closes = pd.Series([float(v) for v in range(1, 31)])
    ema9 = float(closes.ewm(span=9, adjust=False).mean().iloc[-1])
    ema20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
    assert row.snapshot["ma_values"]["ema_9"] == pytest.approx(ema9)
    assert row.snapshot["ma_values"]["ema_20"] == pytest.approx(ema20)
    assert check(row, "moving_average").status == "pass"

    falling = scan(from_prices(range(30, 0, -1)), configured(moving_average={}))
    assert check(falling, "moving_average").status == "fail"

    flat = scan(from_prices([2.0] * 25), configured(moving_average={}))
    assert check(flat, "moving_average").status == "fail"

    short = scan(from_prices(range(1, 6)), configured(moving_average={}))
    assert check(short, "moving_average").status == "skip"

    stacked_break = [8.0] * 15 + [14.0] * 25 + [10.0] * 3 + [13.0]
    broken = scan(from_prices(stacked_break), configured(moving_average={}))
    loose = scan(from_prices(stacked_break), configured(
        moving_average={"require_stack": False}))
    assert check(broken, "moving_average").status == "fail"
    assert "not stacked" in check(broken, "moving_average").reason
    assert check(loose, "moving_average").status == "pass"

    sma = scan(from_prices([1, 1, 1, 4]), configured(
        moving_average={"kind": "sma", "periods": [3], "require_stack": False}))
    assert check(sma, "moving_average").status == "pass"
    assert sma.snapshot["ma_values"]["sma_3"] == pytest.approx(2.0)


def test_informational_rejection_does_not_change_the_score():
    rows = [
        bar("2024-06-03", 10, 0, 1.0, 1_000),
        bar("2024-06-04", 10, 0, 1.2, 1_000),
    ]
    base = scan(frame_from(rows), configured(momentum={}))
    with_info = scan(frame_from(rows), configured(momentum={}, vwap_rejection={}))
    assert base.score == pytest.approx(with_info.score)
    assert check(with_info, "vwap_rejection").score_mode == "info"


# -- ranking, defaults, missing data ------------------------------------

def test_ranking_puts_eligible_names_ahead_of_higher_ties():
    cfg = configured(price={}, float_shares={})
    frames = {
        "BBB": frame_from([bar("2024-06-04", 10, 0, 2, 100, **{"float": 100_000_000})]),
        "CCC": frame_from([bar("2024-06-04", 10, 0, 10, 100, **{"float": 1_000_000})]),
        "AAA": frame_from([bar("2024-06-04", 10, 0, 2, 100, **{"float": 1_000_000})]),
        "DDD": frame_from([bar("2024-06-04", 10, 0, 2, 100, **{"float": 100_000_000})]),
    }
    result = ScannerEngine(cfg).scan(frames=frames)
    assert [row.symbol for row in result.results] == ["AAA", "BBB", "DDD", "CCC"]
    assert result.results[0].eligible and result.results[0].score == pytest.approx(100)
    assert result.results[1].eligible and result.results[1].score == pytest.approx(50)
    assert result.results[3].eligible is False
    assert result.n_eligible == 3
    assert result.results[0].rank == 1


def test_default_config_accepts_a_textbook_candidate_and_ranks_it_first():
    other = [
        bar("2024-06-03", 10, 0, 1.50, 100_000, high=1.55, low=1.40),
        bar("2024-06-04", 10, 0, 8.0, 10_000),  # outside the price band
    ]
    result = ScannerEngine().scan(frames={
        "PASS": frame_from(textbook_rows()),
        "FAIL": frame_from(other),
    })
    ranked = {row.symbol: row for row in result.results}
    assert ranked["PASS"].eligible is True
    assert ranked["FAIL"].eligible is False
    assert result.results[0].symbol == "PASS"
    passed = {c.name: c.status for c in ranked["PASS"].checks}
    assert passed["price"] == "pass"
    assert passed["premarket_volume"] == "pass"
    assert passed["rel_volume"] == "pass"
    assert passed["momentum"] == "pass"
    assert passed["float"] == "pass"
    assert passed["spread"] == "skip"
    assert passed["freshness"] == "skip"
    assert passed["previous_day_high"] == "pass"
    assert passed["opening_range"] == "pass"
    assert "Research scan only" in result.limitations[0]
    json.dumps(result.to_dict())


def test_holiday_and_missing_bars_are_explained():
    holiday = scan(frame_from([
        bar("2024-07-04", 10, 0, 2, 100),
    ]), configured(price={}))
    assert any("holiday" in warning for warning in holiday.warnings)

    empty = scan(frame_from([]), configured(price={}))
    assert empty.eligible is False
    assert empty.blockers == ["data"]


def test_bonus_signal_adds_points_without_punishing_a_miss():
    rows = frame_from([
        bar("2024-06-03", 10, 0, 2.0, 1_000, high=2.2, low=1.8),
        bar("2024-06-04", 10, 0, 2.4, 1_000, high=2.5, low=2.2),
    ])
    plain = scan(rows, configured(price={}))
    confirmed = scan(rows, configured(price={}, previous_day_high={}))
    assert plain.score == pytest.approx(100)
    assert confirmed.score == pytest.approx(105)
    assert check(confirmed, "previous_day_high").status == "pass"


# -- data service integration --------------------------------------------

def _store(market, symbol, rows, *, coverage_end, asset_class="equity", source="csv"):
    frame = frame_from(rows)
    prov = Provenance(
        source=source, symbol=symbol, asset_class=asset_class, interval="1m",
        coverage_start=str(frame["ts"].iloc[0]), coverage_end=coverage_end,
        row_count=len(frame),
    )
    return market.store(f"scan:{symbol}:{coverage_end}", MarketData(frame, prov))


def test_engine_reads_stored_bars_and_skips_quotes_the_service_cannot_keep(market):
    rows = textbook_rows()
    rows[-1]["bid"] = 1.88
    rows[-1]["ask"] = 1.90
    dataset_id = _store(market, "PASS", rows, coverage_end="2024-06-04T14:00:00Z")
    loaded = market.load_frame(dataset_id)
    assert "bid" not in loaded.columns
    result = ScannerEngine(data=market).scan(dataset_ids=[dataset_id])
    assert result.n_symbols == 1
    row = result.results[0]
    assert row.symbol == "PASS"
    assert row.dataset_id == dataset_id
    assert row.eligible is True
    assert check(row, "spread").status == "skip"
    assert "Bid/ask" in result.limitations[2]


def test_latest_dataset_wins_and_futures_are_not_in_the_default_universe(market):
    early = [bar("2024-06-03", 10, 0, 1.0, 1_000)]
    late = [bar("2024-06-04", 10, 0, 2.0, 1_000)]
    _store(market, "ABCD", early, coverage_end="2024-06-03T16:00:00Z")
    _store(market, "ABCD", late, coverage_end="2024-06-04T16:00:00Z")
    market.fetch_and_store(
        "synthetic", "MNQ", interval="5m", start="2024-06-03", end="2024-06-04")
    cfg = configured(price={})
    result = ScannerEngine(cfg, data=market).scan()
    symbols = {row.symbol for row in result.results}
    assert "ABCD" in symbols
    assert "MNQ" not in symbols
    abcd = next(row for row in result.results if row.symbol == "ABCD")
    assert abcd.snapshot["price"] == pytest.approx(2.0)

    named = ScannerEngine(cfg, data=market).scan(symbols=["MNQ"])
    assert [row.symbol for row in named.results] == ["MNQ"]


def test_universe_as_of_filters_membership(market):
    _store(market, "AAA", [bar("2024-06-04", 10, 0, 2, 100)],
           coverage_end="2024-06-04T16:00:00Z")
    _store(market, "BBB", [bar("2024-06-04", 10, 0, 2, 100)],
           coverage_end="2024-06-04T16:00:00Z")
    universe = Universe(market.db)
    universe.add("AAA", effective_from="2024-01-01", effective_to="2024-12-31")
    result = ScannerEngine(configured(price={}), data=market, universe=universe).scan(
        universe_as_of="2024-06-04")
    assert [row.symbol for row in result.results] == ["AAA"]
    assert "Membership filtered" in result.universe_note

    empty = ScannerEngine(configured(price={}), data=market).scan(
        universe_as_of="2024-06-04")
    assert empty.n_symbols == 0
    assert "no membership is loaded" in empty.universe_note


def test_scan_market_service_and_cli(monkeypatch, tmp_path, capsys, market):
    from pal.api.services import ResearchService
    from pal.cli import main

    _store(market, "ZZZ", textbook_rows(), coverage_end="2024-06-04T14:00:00Z",
           source="synthetic")
    payload = ResearchService(market.db).scan_market(symbols=["ZZZ"])
    assert payload["results"][0]["eligible"] is True
    assert payload["limitations"][0].startswith("Research scan only")

    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    assert main(["init"]) == 0
    assert main([
        "fetch", "--adapter", "synthetic", "--symbol", "QQQ", "--interval", "5m",
        "--start", "2024-06-03", "--end", "2024-06-04",
    ]) == 0
    capsys.readouterr()
    assert main(["scan", "--symbols", "QQQ", "--json"]) == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["n_symbols"] == 1
    assert cli_payload["results"][0]["symbol"] == "QQQ"
    assert cli_payload["limitations"][0].startswith("Research scan only")


def test_scan_aborts_when_the_research_guard_trips(monkeypatch):
    import pal.config as config

    monkeypatch.setattr(config, "FORBIDDEN_BROKER_MODULES", ("sys",))
    with pytest.raises(RuntimeError):
        ScannerEngine().scan(frames={"ABCD": frame_from(textbook_rows())})


def test_frames_cannot_be_combined_with_a_stored_selection():
    with pytest.raises(ValueError):
        ScannerEngine().scan(
            frames={"ABCD": frame_from(textbook_rows())},
            symbols=["ABCD"],
        )
