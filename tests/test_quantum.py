"""Edge discovery, false-discovery control, and the forward-paper window."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pal.backtest.lookahead import audit_features
from pal.backtest.metrics import MIN_TRADES_FOR_VALIDATION
from pal.db import Database
from pal.quantum.data_foundation import inspect_frame
from pal.quantum.discover import (
    benjamini_hochberg_q,
    explain_trial,
    rank_top,
    run_search,
    trial_budget,
)
from pal.quantum.lifecycle import evaluate_progress
from pal.quantum.service import QuantumService
from pal.ranking import RankedStrategy, validated
from pal.strategies.library import library


def _frame(n=240, seed=3, drift_when_up=False) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    # 5-minute stamps across weekdays so session features resolve.
    start = pd.Timestamp("2024-01-02 14:30", tz="UTC")
    ts = []
    cursor = start
    while len(ts) < n:
        et = cursor.tz_convert("America/New_York")
        if et.weekday() < 5 and 14 * 60 + 30 <= (cursor.hour * 60 + cursor.minute) % (24 * 60):
            # cursor is UTC; 14:30 UTC is 09:30 ET in January.
            minute_et = et.hour * 60 + et.minute
            if 9 * 60 + 30 <= minute_et < 16 * 60:
                ts.append(cursor)
        cursor += pd.Timedelta(minutes=5)
        if cursor > start + pd.Timedelta(days=40):
            break
    close = np.empty(len(ts))
    price = 100.0
    for i in range(len(ts)):
        shock = rng.normal(0, 0.001)
        if drift_when_up and i > 0 and close[i - 1] > price:
            shock += 0.01
        price = max(1.0, price * (1 + shock))
        close[i] = price
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, len(ts))))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = rng.integers(1000, 5000, len(ts)).astype(float)
    return pd.DataFrame({
        "ts": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in ts[:n]],
        "open": open_[:n], "high": high[:n], "low": low[:n],
        "close": close[:n], "volume": volume[:n],
    })


def test_trial_budget_is_thousands_on_five_minute_bars():
    budget = trial_budget(5.0)
    assert budget["tested_trials"] >= 2000


def test_benjamini_hochberg_rejects_only_the_small_p_values():
    p = np.array([0.001, 0.04, 0.2, 0.8])
    q = benjamini_hochberg_q(p)
    assert q[0] <= 0.05
    assert q[3] > 0.05


def test_rank_includes_a_failure_and_states_why():
    trials = []
    for i, oos in enumerate((0.2, -0.4, 0.1)):
        trials.append({
            "hypothesis_key": f"long|example_{i}|5m",
            "expression": f"example_{i}",
            "side": "long",
            "horizon": "5m",
            "horizon_bars": 1,
            "status": "failed_screen",
            "train_trades": 40,
            "train_expectancy": 0.5,
            "train_t": 3.0 - i,
            "p_value": 0.2,
            "q_value": 0.4,
            "bh_reject": False,
            "dsr": 0.01,
            "validation_trades": 12,
            "validation_expectancy": oos,
            "oos_trades": 11,
            "oos_expectancy": oos,
            "oos_profit_factor": 0.8,
            "oos_win_rate": 0.4,
            "oos_max_drawdown": 1.5,
            "holdout_trades": 4,
            "holdout_expectancy": -0.2,
            "holdout_profit_factor": 0.5,
            "holdout_win_rate": 0.25,
            "holdout_max_drawdown": 0.8,
            "walk_forward_fraction": 0.25,
            "n_trials": 100,
            "selected": False,
            "reason": explain_trial({
                "status": "failed_screen", "bh_reject": False, "q_value": 0.4,
                "dsr": 0.01, "n_trials": 100, "oos_trades": 11, "oos_expectancy": oos,
                "oos_profit_factor": 0.8, "oos_win_rate": 0.4, "oos_max_drawdown": 1.5,
                "holdout_trades": 4, "holdout_expectancy": -0.2,
                "train_expectancy": 0.5, "validation_trades": 12,
                "validation_expectancy": oos, "walk_forward_fraction": 0.25,
            }),
        })
    ranked = rank_top(trials, k=3)
    assert len(ranked) == 3
    assert any(not row["passed"] for row in ranked)
    assert "Failed" in ranked[0]["reason"]
    assert "Benjamini-Hochberg" in ranked[0]["reason"]
    for row in ranked:
        for field in ("oos_trades", "oos_expectancy", "oos_profit_factor",
                      "oos_win_rate", "oos_max_drawdown", "dsr", "q_value"):
            assert field in row


def test_search_persists_every_tested_and_skipped_trial(tmp_path):
    frame = _frame(180)
    result = run_search(frame, symbol="QQQ", interval="5m", permutations=1,
                        max_hypotheses=8, seed=1)
    assert result["ok"]
    assert result["truncated"]
    assert result["n_tested"] + result["n_skipped"] == len(result["trials"])
    assert result["n_tested"] > 0
    # Holdout columns exist, but the pass flag does not require them.
    assert "holdout_expectancy" in result["trials"][0]


def test_alignment_does_not_use_a_future_print():
    frame = _frame(30)
    other = frame.copy()
    # Every comparison print is after the bar. A backward as-of join must not take it.
    shifted = pd.to_datetime(other["ts"], utc=True) + pd.Timedelta(minutes=30)
    other["ts"] = shifted.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    report = inspect_frame(frame, other, other_symbol="NQ")
    # Backward as-of never attaches a later print. Bars before the first
    # shifted print stay unmatched.
    assert report["cross_market"]["lookahead_violations"] == 0
    assert report["cross_market"]["matched_bars"] < report["rows"]


def test_window_completion_does_not_promote_or_validate():
    early = evaluate_progress(
        research_validated=True, trading_days=60, forward_trades=0,
        forward_expectancy=None, backtest_expectancy=1.0)
    assert early["state"] == "window_min_met"
    assert early["promoted"] is False
    done_bad = evaluate_progress(
        research_validated=True, trading_days=90, forward_trades=12,
        forward_expectancy=-0.2, backtest_expectancy=1.0)
    assert done_bad["state"] == "retired"
    done_flat = evaluate_progress(
        research_validated=False, trading_days=90, forward_trades=0,
        forward_expectancy=None, backtest_expectancy=None)
    assert done_flat["state"] == "not_enrolled"
    milestone = evaluate_progress(
        research_validated=True, trading_days=90, forward_trades=4,
        forward_expectancy=0.1, backtest_expectancy=0.2, critic_rejects=True)
    assert milestone["state"] == "window_complete"
    assert milestone["promoted"] is False
    assert milestone["window_complete"] is True


def test_decay_retires_before_the_window_ends():
    decision = evaluate_progress(
        research_validated=True, trading_days=20, forward_trades=8,
        forward_expectancy=-0.05, backtest_expectancy=0.4)
    assert decision["state"] == "retired"


def test_platform_validation_threshold_is_unchanged():
    assert MIN_TRADES_FOR_VALIDATION == 30
    failed = RankedStrategy(
        run_id="x", strategy_key="x", strategy_version=1, score=1,
        components={}, flags=["fails_out_of_sample"], evidence="out_of_sample")
    assert validated([failed]) == []
    ok = RankedStrategy(
        run_id="y", strategy_key="y", strategy_version=1, score=1,
        components={}, flags=["no_major_flags"], evidence="robust_out_of_sample")
    assert validated([ok]) == [ok]


def test_discovery_keys_are_not_in_the_default_library():
    assert "qqq_orb15_trend" not in library()


def test_qqq_proxy_features_are_causal():
    frame = _frame(160)
    names = [n for n in (
        "qqq_rth", "qqq_new_session", "qqq_liq_compression", "qqq_or15_break",
        "qqq_vwap_pullback", "qqq_failed_auction_up", "qqq_vix_calm",
    )]
    report = audit_features(frame, names)
    assert report["clean"], report["leaks"]


def test_published_search_keeps_failures_and_does_not_claim_a_pass():
    path = Path(__file__).resolve().parents[1] / "pal" / "quantum" / "published_top10.json"
    data = json.loads(path.read_text())
    assert data["live_trading"] is False
    assert data["truncated"] is False
    assert data["n_selected"] == 0
    assert data["n_tested"] >= 2000
    assert len(data["top"]) == 10
    assert all(not row["passed"] for row in data["top"])
    for row in data["top"]:
        for field in ("oos_trades", "oos_expectancy", "oos_profit_factor",
                      "oos_win_rate", "oos_max_drawdown", "dsr", "q_value", "reason"):
            assert field in row
        assert "Failed" in row["reason"]


def test_api_top_and_dry_run(tmp_path, monkeypatch):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    from pal.api.app import create_app
    from pal.cli import main
    from pal.config import Settings
    from pal.data.service import MarketDataService
    from pal.security.auth import AuthService

    db = Database(tmp_path / "q.sqlite3")
    db.initialize()
    MarketDataService(db).fetch_and_store(
        "synthetic", "QQQ", interval="5m", start="2024-01-02", end="2024-01-05",
        dataset_name="synthetic:QQQ:5m")
    svc = QuantumService(db)
    # The synthetic adapter emits a continuous clock, which is enough to store trials.
    datasets = svc.data.list_datasets()
    out = svc.discover(datasets[0]["id"], permutations=1, max_hypotheses=4, allow_large=True)
    assert out["ok"]
    assert out["live_trading"] is False
    top = svc.top()
    assert top["source"] == "database"
    assert "top" in top

    settings = Settings(data_dir=tmp_path, auth_required=True)
    app = create_app(db, settings)
    app.config.update(TESTING=True)
    client = app.test_client()
    assert client.get("/api/quantum/top").status_code == 401
    AuthService(db).create_user("r@pal.local", "research-only-123")
    client.post("/api/login", json={"email": "r@pal.local", "password": "research-only-123"})
    page = client.get("/quantum")
    assert page.status_code == 200
    assert b"including failures" in page.data
    body = client.get("/api/quantum/top").get_json()
    assert body["live_trading"] is False
    assert isinstance(body["top"], list)
    assert main(["quantum", "discover", "--dry-run"]) == 0
