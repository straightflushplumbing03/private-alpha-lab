"""Regression tests for the session, feature, threshold, cost and packaging fixes."""
from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pal.api.services import ResearchService
from pal.backtest.costs import EQUITY_DEFAULT, equity_cost_model
from pal.backtest.engine import run_backtest
from pal.backtest.lookahead import audit_features
from pal.data.calendar import sessions_for
from pal.data.sessions import (
    KILLZONES,
    MORNING_END,
    REGULAR_OPEN,
    clear_caches,
    is_us_market_holiday,
    killzone_name,
    minute_et,
    rth_close_minute,
    session_id,
)
from pal.data.yfinance_adapter import YfinanceAdapter
from pal.discovery.engine import generate_combination_candidates, training_frame
from pal.features import compute, register, unregister
from pal.strategies.spec import Condition, StrategySpec

ROOT = Path(__file__).resolve().parents[1]


def _bars(rows: list[tuple[str, float, float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def _et(day: str, hour: int, minute: int) -> str:
    """UTC timestamp for a New York wall-clock time."""
    ts = pd.Timestamp(f"{day} {hour:02d}:{minute:02d}", tz="America/New_York")
    return ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


# -- sessions and DST ----------------------------------------------------
def test_monday_2026_11_16_premarket_and_open_are_eastern_standard_time():
    """The session before the Monday open, and the open itself, in EST."""
    from pal.data.sessions import market_clock

    premarket = sessions_for("equity", "equity_premarket", "2026-11-16", "2026-11-16")
    regular = sessions_for("equity", "equity_regular", "2026-11-16", "2026-11-16")
    assert premarket == [("2026-11-16T09:00:00Z", "2026-11-16T14:30:00Z")]
    assert regular == [("2026-11-16T14:30:00Z", "2026-11-16T21:00:00Z")]
    before = market_clock("2026-11-16T14:29:00Z")
    opened = market_clock("2026-11-16T14:30:00Z")
    sunday = market_clock("2026-11-15T15:00:00Z")
    assert before["phase"] == "premarket"
    assert before["timezone"] == "America/New_York"
    assert before["regular_open_et"] == "09:30"
    assert before["regular_close_et"] == "16:00"
    assert before["live_trading"] is False
    assert opened["phase"] == "regular"
    assert sunday["phase"] == "closed"
    assert sunday["weekend"] is True
    early = market_clock("2026-11-27T17:59:00Z")  # 12:59 ET
    closed = market_clock("2026-11-27T18:00:00Z")  # 13:00 ET
    assert early["phase"] == "regular"
    assert early["early_close"] is True
    assert early["regular_close_et"] == "13:00"
    assert closed["phase"] == "afterhours"


def test_cash_open_and_close_follow_dst_on_both_sides():
    """09:30 and 16:00 New York, not a fixed UTC offset."""
    winter_before = sessions_for("equity", "equity_regular", "2024-03-08", "2024-03-08")
    summer_after = sessions_for("equity", "equity_regular", "2024-03-11", "2024-03-11")
    summer_before = sessions_for("equity", "equity_regular", "2024-11-01", "2024-11-01")
    winter_after = sessions_for("equity", "equity_regular", "2024-11-04", "2024-11-04")
    assert winter_before == [("2024-03-08T14:30:00Z", "2024-03-08T21:00:00Z")]
    assert summer_after == [("2024-03-11T13:30:00Z", "2024-03-11T20:00:00Z")]
    assert summer_before == [("2024-11-01T13:30:00Z", "2024-11-01T20:00:00Z")]
    assert winter_after == [("2024-11-04T14:30:00Z", "2024-11-04T21:00:00Z")]


def test_opening_and_closing_flags_follow_new_york_across_dst():
    rows = [
        # 13:30 UTC is 08:30 EST (before the open) and 09:30 EDT (the open).
        _et("2024-03-08", 8, 30),
        _et("2024-03-08", 9, 30),
        _et("2024-03-08", 9, 44),
        _et("2024-03-08", 15, 30),
        _et("2024-03-08", 14, 30),
        _et("2024-03-11", 9, 30),
        _et("2024-03-11", 10, 30),
        _et("2024-03-11", 15, 30),
        _et("2024-11-01", 9, 30),
        _et("2024-11-01", 15, 30),
        _et("2024-11-04", 8, 30),
        _et("2024-11-04", 9, 30),
        _et("2024-11-04", 15, 30),
    ]
    frame = _bars([(ts, 1, 1, 1, 1, 1) for ts in rows])
    feats = compute(frame, ["is_opening_15m", "is_closing_30m", "minute_of_day"])
    opening = list(feats["is_opening_15m"].astype(int))
    closing = list(feats["is_closing_30m"].astype(int))
    assert opening == [0, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0]
    assert closing == [0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 0, 0, 1]
    # 09:30 New York is minute 570 on both sides of the change.
    assert int(feats["minute_of_day"].iloc[1]) == REGULAR_OPEN
    assert int(feats["minute_of_day"].iloc[5]) == REGULAR_OPEN


def test_early_close_moves_the_closing_window_and_the_session_end():
    windows = sessions_for("equity", "equity_regular", "2024-11-29", "2024-11-29")
    assert windows == [("2024-11-29T14:30:00Z", "2024-11-29T18:00:00Z")]
    assert rth_close_minute(pd.Timestamp("2024-11-29").date()) == 13 * 60
    frame = _bars([
        (_et("2024-11-29", 12, 30), 1, 1, 1, 1, 1),
        (_et("2024-11-29", 15, 30), 1, 1, 1, 1, 1),
    ])
    flags = compute(frame, ["is_closing_30m"])["is_closing_30m"].astype(int)
    assert list(flags) == [1, 0]


def test_dst_clock_still_holds_when_exchange_calendars_is_unavailable(monkeypatch):
    import pal.data.sessions as sessions

    clear_caches()
    monkeypatch.setattr(sessions, "_calendar", lambda name: None)
    clear_caches()
    winter = sessions.named_windows("equity_regular", "2024-03-08", "2024-03-08")
    summer = sessions.named_windows("equity_regular", "2024-03-11", "2024-03-11")
    early = sessions.named_windows("equity_regular", "2024-11-29", "2024-11-29")
    futures = sessions.futures_windows("2024-01-01", "2024-01-14")
    assert winter == [("2024-03-08T14:30:00Z", "2024-03-08T21:00:00Z")]
    assert summer == [("2024-03-11T13:30:00Z", "2024-03-11T20:00:00Z")]
    assert early == [("2024-11-29T14:30:00Z", "2024-11-29T18:00:00Z")]
    assert "2024-01-07" in {w[0][:10] for w in futures}
    assert is_us_market_holiday(pd.Timestamp("2024-07-04").date())
    clear_caches()


def test_cme_sessions_include_the_sunday_open():
    windows = sessions_for("futures", "futures_cme", "2024-01-01", "2024-01-14")
    assert "2024-01-07" in {w[0][:10] for w in windows}


def test_killzones_are_new_york_minutes():
    assert set(KILLZONES) == {"asia", "london", "ny_am", "ny_pm"}
    # 09:00 ET is 14:00 UTC in winter and 13:00 UTC in summer; both are NY AM.
    winter = minute_et(pd.Series([_et("2024-03-08", 9, 0)]))
    summer = minute_et(pd.Series([_et("2024-03-11", 9, 0)]))
    assert killzone_name(winter).iloc[0] == "ny_am"
    assert killzone_name(summer).iloc[0] == "ny_am"
    assert killzone_name(pd.Series([3 * 60])).iloc[0] == "london"
    assert killzone_name(pd.Series([21 * 60])).iloc[0] == "asia"
    assert killzone_name(pd.Series([14 * 60])).iloc[0] == "ny_pm"
    assert killzone_name(pd.Series([12 * 60])).iloc[0] == "none"
    assert MORNING_END == 12 * 60


# -- prior session and opening range ------------------------------------
def test_prior_session_levels_are_not_the_same_day_running_high():
    """A CME session crosses midnight UTC. Prior levels come from the previous session."""
    rows = [
        # Monday session: Sunday 19:00 ET and Monday 10:00 ET.
        (_et("2024-01-07", 19, 0), 40, 50, 40, 45, 10),
        (_et("2024-01-08", 10, 0), 45, 60, 44, 55, 10),
        # Tuesday session starts Monday 19:00 ET (00:00 UTC Tuesday).
        (_et("2024-01-08", 19, 0), 70, 80, 50, 55, 10),
        (_et("2024-01-09", 10, 0), 75, 78, 70, 76, 10),
    ]
    frame = _bars(rows)
    feats = compute(frame, [
        "prior_session_high", "prior_session_low", "liquidity_sweep", "failed_breakout",
    ])
    # Same session: the Monday 10:00 bar does not treat Sunday's high as "prior".
    assert pd.isna(feats["prior_session_high"].iloc[0])
    assert pd.isna(feats["prior_session_high"].iloc[1])
    # Tuesday's session sees Monday's high (60) and low (40), not its own running high.
    assert feats["prior_session_high"].iloc[2] == pytest.approx(60)
    assert feats["prior_session_high"].iloc[3] == pytest.approx(60)
    assert feats["prior_session_low"].iloc[2] == pytest.approx(40)
    # Sweep of the prior high: trade 80 then close back below 60.
    assert int(feats["liquidity_sweep"].iloc[2]) == 1
    assert int(feats["failed_breakout"].iloc[2]) == 1
    # A bar that does not exceed the prior session is not a same-day breakout.
    assert int(feats["liquidity_sweep"].iloc[3]) == 0
    ids = list(session_id(frame["ts"]))
    assert ids[0] == ids[1] == "2024-01-08"
    assert ids[2] == ids[3] == "2024-01-09"


def test_opening_range_is_the_first_15_minutes_not_the_running_high():
    frame = _bars([
        (_et("2024-01-08", 9, 30), 1, 5, 1, 4, 10),
        (_et("2024-01-08", 9, 40), 4, 6, 3, 5, 10),
        (_et("2024-01-08", 9, 50), 5, 7, 4, 6.5, 10),
        (_et("2024-01-08", 10, 0), 6.5, 8, 6, 7, 10),
        (_et("2024-01-08", 10, 5), 7, 9, 6, 8, 10),
    ])
    feats = compute(frame, ["opening_range_high", "opening_range_low", "opening_range_breakout"])
    assert pd.isna(feats["opening_range_high"].iloc[0])
    assert pd.isna(feats["opening_range_high"].iloc[1])
    # Window high is 6, not the later running high of 9.
    assert feats["opening_range_high"].iloc[2] == pytest.approx(6)
    assert feats["opening_range_high"].iloc[4] == pytest.approx(6)
    assert feats["opening_range_low"].iloc[2] == pytest.approx(1)
    # Cross on the first close above the range, not on every later bar.
    assert list(feats["opening_range_breakout"].astype(int)) == [0, 0, 1, 0, 0]


def test_session_features_are_causal():
    idx = pd.date_range("2024-01-08 14:30", periods=80, freq="5min", tz="UTC")
    rng = np.random.default_rng(0)
    close = 10 + np.cumsum(rng.normal(0, 0.1, len(idx)))
    frame = pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close + 0.2, "low": close - 0.2, "close": close,
        "volume": np.full(len(idx), 100.0),
        "premarket_volume": np.where(np.arange(len(idx)) < 3, 50.0, 0.0),
    })
    names = [
        "minute_of_day", "is_opening_15m", "is_closing_30m", "vwap_deviation",
        "opening_range_high", "opening_range_breakout", "prior_session_high",
        "liquidity_sweep", "failed_breakout", "premarket_volume",
    ]
    report = audit_features(frame, names)
    assert report["clean"], report["leaks"]


# -- thresholds ----------------------------------------------------------
def _price_frame(n: int = 200, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 10 + np.cumsum(rng.normal(0, 0.05, n))
    idx = pd.date_range("2024-01-02 14:30", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close + 0.1, "low": close - 0.1, "close": close,
        "volume": rng.integers(100, 1000, n).astype(float),
    })


def test_generated_thresholds_ignore_holdout_rows():
    frame = _price_frame()
    base = generate_combination_candidates(
        training_frame(frame), feature_sets=[("momentum_5",)], limit=1)
    altered = frame.copy()
    holdout_start = int(len(frame) * 0.85)
    altered.loc[altered.index[holdout_start:], "close"] = 10_000.0
    other = generate_combination_candidates(
        training_frame(altered), feature_sets=[("momentum_5",)], limit=1)
    assert base and other
    assert base[0].entry[0].value == other[0].entry[0].value
    # Fitting on the full altered frame would move the threshold.
    leaked = generate_combination_candidates(
        altered, feature_sets=[("momentum_5",)], limit=1)
    assert leaked[0].entry[0].value != base[0].entry[0].value


def test_sparse_binary_conditions_are_not_vacuous():
    frame = _price_frame(120)

    @register("_sparse_flag", "test only")
    def _sparse_flag(f):
        return pd.Series(np.where(np.arange(len(f)) % 20 == 0, 1, 0), index=f.index)

    @register("_always_zero", "test only")
    def _always_zero(f):
        return pd.Series(0, index=f.index)

    try:
        cands = generate_combination_candidates(
            frame, feature_sets=[("_sparse_flag",)], limit=1)
        assert len(cands) == 1
        assert cands[0].entry[0].op == "==" and cands[0].entry[0].value == 1
        assert cands[0].exit[0].op == "==" and cands[0].exit[0].value == 0
        assert generate_combination_candidates(
            frame, feature_sets=[("_always_zero",)], limit=1) == []
    finally:
        unregister("_sparse_flag")
        unregister("_always_zero")


def test_single_experiment_counts_trials_already_run_on_the_dataset(db, market):
    dataset_id, _ = market.fetch_and_store(
        "synthetic", "MNQ", interval="1d", start="2024-01-01", end="2024-06-01")
    svc = ResearchService(db)
    first = svc.run_single_experiment(
        dataset_id=dataset_id, strategy_key="eq_largecap_trend_momentum")
    assert first["deflated"]["n_trials"] == 1
    second = svc.run_single_experiment(
        dataset_id=dataset_id, strategy_key="fut_vwap_reversion")
    assert second["deflated"]["n_trials"] == 2


# -- premarket volume ----------------------------------------------------
def test_cumulative_premarket_volume_is_causal():
    frame = _bars([
        (_et("2024-01-08", 8, 0), 1, 1, 1, 1, 100),
        (_et("2024-01-08", 8, 30), 1, 1, 1, 1, 250),
        (_et("2024-01-08", 9, 0), 1, 1, 1, 1, 400),
        (_et("2024-01-08", 10, 0), 1, 1, 1, 1, 999),
        (_et("2024-01-09", 8, 0), 1, 1, 1, 1, 5),
    ])
    frame["premarket_volume"] = [100, 250, 400, 0, 5]
    full = compute(frame, ["premarket_volume"])["premarket_volume"]
    assert list(full.round(0).astype(int)) == [100, 350, 750, 750, 5]
    # A later premarket bar must not change the cumulative value already known.
    prefix = compute(frame.iloc[:2], ["premarket_volume"])["premarket_volume"]
    assert float(prefix.iloc[1]) == pytest.approx(float(full.iloc[1]))


def test_yfinance_keeps_per_bar_premarket_and_adds_a_cumulative():
    class _Fake:
        def download(self, ticker, **kwargs):
            idx = pd.DatetimeIndex([
                pd.Timestamp(_et("2024-06-03", 8, 0)),
                pd.Timestamp(_et("2024-06-03", 8, 30)),
                pd.Timestamp(_et("2024-06-03", 10, 0)),
            ])
            cols = pd.MultiIndex.from_product(
                [["Open", "High", "Low", "Close", "Volume"], ["TEST"]])
            data = np.array([
                [2, 2, 2, 2, 100],
                [2, 2, 2, 2, 50],
                [2, 2, 2, 2, 999],
            ], dtype=float)
            return pd.DataFrame(data, index=idx, columns=cols)

        def Ticker(self, ticker):
            return type("T", (), {"info": {}})()

    md = YfinanceAdapter(include_premarket=True, _yf=_Fake()).fetch(
        "ABCD", interval="30m", start="2024-06-03", end="2024-06-04")
    assert list(md.frame["premarket_volume"]) == [100.0, 50.0, 0.0]
    assert list(md.frame["premarket_volume_cum"]) == [100.0, 150.0, 150.0]


# -- costs and float -----------------------------------------------------
def test_sub_five_dollar_costs_scale_and_large_caps_stay_put():
    large = equity_cost_model(50.0, avg_dollar_volume=20_000_000)
    assert large.spread_bps == EQUITY_DEFAULT.spread_bps
    assert large.slippage_bps == EQUITY_DEFAULT.slippage_bps
    assert large is EQUITY_DEFAULT
    cheap = equity_cost_model(3.0)
    assert cheap.spread_bps >= 10
    assert cheap.slippage_bps >= 25
    thinner = equity_cost_model(3.0, avg_dollar_volume=50_000)
    assert thinner.slippage_bps > cheap.slippage_bps
    penny = equity_cost_model(0.75)
    assert penny.slippage_bps > cheap.slippage_bps


def test_backtest_marks_a_float_that_is_not_point_in_time():
    idx = pd.date_range("2024-01-02", periods=40, freq="1D", tz="UTC")
    close = np.linspace(2, 3, len(idx))
    frame = pd.DataFrame({
        "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close + 0.1, "low": close - 0.1, "close": close,
        "volume": np.full(len(idx), 1_000_000.0),
        "float": np.full(len(idx), 8_000_000.0),
    })
    spec = StrategySpec(
        key="float_check", direction=1,
        entry=[Condition("float_rotation", ">=", 0)],
        exit=[Condition("float_rotation", "<", 0)],
    )
    warned = run_backtest(frame, compute(frame, spec.required_features), spec, EQUITY_DEFAULT)
    assert "float not point-in-time" in warned.warnings
    assert warned.metrics.extra["float_point_in_time"] is False
    marked = frame.copy()
    marked["float_point_in_time"] = 1
    clean = run_backtest(marked, compute(marked, spec.required_features), spec, EQUITY_DEFAULT)
    assert clean.warnings == []


# -- packaging -----------------------------------------------------------
def test_pyproject_lists_every_subpackage_and_runtime_deps():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    listed = set(project["tool"]["setuptools"]["packages"])
    found = set()
    for init in (ROOT / "pal").rglob("__init__.py"):
        found.add(".".join(init.parent.relative_to(ROOT).parts))
    assert found <= listed
    assert {"pal.scanner", "pal.ldms", "pal.catalyst", "pal.data"} <= listed
    deps = " ".join(project["project"]["dependencies"])
    for name in ("scipy", "yfinance", "exchange_calendars", "gunicorn"):
        assert name in deps
    requirements = (ROOT / "requirements.txt").read_text()
    for name in ("scipy", "yfinance", "exchange_calendars"):
        assert name in requirements


def test_pip_install_includes_subpackages(tmp_path):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(tmp_path), str(ROOT)],
        stdout=subprocess.DEVNULL,
    )
    code = (
        "import pal, pal.scanner, pal.ldms, pal.catalyst, pal.data.sessions, "
        "pal.discovery.thresholds, pal.backtest.costs\n"
        "import pal.data, pal.features, pal.api, pal.strategies\n"
    )
    env["PYTHONPATH"] = str(tmp_path)
    subprocess.check_call([sys.executable, "-c", code], env=env)
