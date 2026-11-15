"""LDMS service and dashboard integration tests.

Exercises the real service, the real discovery engine and the real database:
the dashboard payload, the live map, environment classification, the setup
score, an LDMS campaign end-to-end, and the safety guarantee that no live
trading path exists.
"""
from __future__ import annotations

import pytest

import pal.ldms  # noqa: F401
from pal.api.services import ResearchService
from pal.data.service import MarketDataService
from pal.db import Database
from pal.ldms.selection import classify_environment, select_strategy
from pal.ldms.service import LDMSResearch


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    path = tmp_path_factory.mktemp("ldms_svc") / "pal.sqlite3"
    db = Database(path)
    db.initialize()
    mds = MarketDataService(db)
    did, md = mds.fetch_and_store("synthetic", "MNQ", interval="5m",
                                  start="2024-01-01", end="2024-03-01")
    return db, did, md.frame


def test_dashboard_payload_has_all_sections(dataset):
    db, did, _ = dataset
    out = LDMSResearch(db).dashboard(dataset_id=did)
    for key in ("status", "variants", "experiments", "paper", "risk",
                "glossary", "live_map", "environment", "score", "journal"):
        assert key in out
    assert out["status"]["live_trading"] is False
    assert out["variants"]["count"] >= 6


def test_live_map_reports_real_detections(dataset):
    db, did, _ = dataset
    lm = LDMSResearch(db).live_map(did)
    assert lm["available"] is True
    assert lm["bars_used"] > 0
    assert lm["liquidity_level_count"] > 0
    # Every reported level is a real price with a timestamp.
    for lv in lm["liquidity_levels"]:
        assert lv["price"] > 0 and lv["ts"]


def test_environment_classification_and_selection(dataset):
    db, did, frame = dataset
    env = LDMSResearch(db).environment_and_selection(did)
    assert env["available"] is True
    assert env["environment"] in {
        "bullish_trend", "bearish_trend", "sideways", "high_volatility",
        "low_volatility", "momentum_expansion", "unclear"}
    assert env["decision"] in {
        "ldms_sweep_reversal", "ldms_continuation",
        "ldms_compression_expansion", "NO_TRADE"}


def test_no_trade_is_returned_when_environment_is_unclear():
    decision = select_strategy("unclear")
    assert decision["decision"] == "NO_TRADE"


def test_selection_requires_score_threshold():
    # High-volatility favours sweep reversal / compression; a low score -> NO TRADE.
    low = select_strategy("high_volatility",
                          scores={"ldms_sweep_reversal": 40.0,
                                  "ldms_compression_expansion": 50.0})
    assert low["decision"] == "NO_TRADE"
    high = select_strategy("high_volatility",
                           scores={"ldms_sweep_reversal": 90.0})
    assert high["decision"] == "ldms_sweep_reversal"


def test_short_frame_is_unclear_not_a_crash():
    import pandas as pd
    tiny = pd.DataFrame({"ts": ["2024-01-01T13:30:00Z"], "open": [1.0],
                         "high": [1.1], "low": [0.9], "close": [1.0],
                         "volume": [100]})
    assert classify_environment(tiny)["environment"] == "unclear"


def test_setup_score_reports_missing_catalyst(dataset):
    db, did, _ = dataset
    sc = LDMSResearch(db).setup_score(did)
    assert sc["available"] is True
    # No free catalyst feed: it must be recorded as missing, not as a pass.
    assert "verified_catalyst" in sc["missing"]


def test_ldms_campaign_runs_and_persists(dataset):
    db, did, _ = dataset
    svc = ResearchService(db)
    out = svc.ldms_run_campaign(dataset_id=did, asset_class="futures",
                                families=["ldms_sweep_reversal"])
    assert out["n_candidates"] >= 2
    assert out["asset_class"] == "futures"
    for r in out["results"]:
        assert r["strategy_key"].startswith("ldms_")
        # Every experiment is recorded, even a no-trade one.
        assert r["status"] in {"completed", "no_trades", "no_oos_trades", "failed"}
    exps = svc.experiments.list(limit=100)
    assert any(str(e["strategy_key"]).startswith("ldms_") for e in exps)


def test_campaign_uses_chronological_split_and_holdout(dataset):
    db, did, _ = dataset
    svc = ResearchService(db)
    out = svc.ldms_run_campaign(dataset_id=did, asset_class="futures",
                                families=["ldms_continuation"])
    run = out["results"][0]
    # A holdout is evaluated for the record, never used for selection.
    assert "holdout" in run
    folds = run.get("folds", [])
    for f in folds:
        assert f["train_range"][1] <= f["test_range"][0]


def test_dashboard_section_route_has_ldms():
    from pal.api.app import create_app
    import inspect
    src = inspect.getsource(create_app)
    assert '"ldms": dashboard.ldms' in src
    assert "/api/ldms/run" in src
    assert "/api/ldms/journal" in src
    assert "/api/ldms/paper" in src


def test_service_journal_records_skipped_setups(dataset):
    db, did, _ = dataset
    svc = ResearchService(db)
    out = svc.ldms_journal_signals(dataset_id=did,
                                   families=["ldms_sweep_reversal"])
    assert out["recorded"] >= 0
    listing = svc.ldms_journal_list(limit=50)
    assert listing["summary"]["total"] == out["recorded"]
    # The strict reward/risk rule should reject most setups, and those
    # rejections must be kept, not dropped.
    for sig in listing["signals"]:
        assert sig["decision"] in {"trade", "skip"}
        assert sig["detail_json"]


def test_journal_is_append_only(dataset):
    import pytest
    db, did, _ = dataset
    ResearchService(db).ldms_journal_signals(dataset_id=did,
                                             families=["ldms_continuation"])
    row = db.query_one("SELECT id FROM ldms_signals LIMIT 1")
    if row is None:
        pytest.skip("no journaled signals for this dataset")
    with pytest.raises(Exception):
        db.execute("DELETE FROM ldms_signals WHERE id = ?", (row["id"],))
    with pytest.raises(Exception):
        db.execute("UPDATE ldms_signals SET decision = 'x' WHERE id = ?", (row["id"],))


def test_service_paper_trade_is_simulated_only(dataset):
    db, did, _ = dataset
    out = ResearchService(db).ldms_paper_trade(
        dataset_id=did, strategy_key="ldms_continuation_L_fvg_vwap_rvol_htf")
    assert out["simulated"] is True
    assert out["live_trading"] is False
    for o in out["orders"]:
        assert o["status"] in {"filled", "open"}
        assert o["status"] != "live"
