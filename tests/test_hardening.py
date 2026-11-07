"""Phase-2 hardening tests.

Covers the specific safeguards added in the hardening pass: append-only
experiment records, experiment lifecycle, provider budget enforcement, forward
observation isolation, session-aware data quality, point-in-time universes and
validation robustness (purge/embargo, sensitivity, block bootstrap).
"""
import sqlite3

import numpy as np
import pandas as pd
import pytest

from pal.backtest.costs import EQUITY_DEFAULT, FUTURES_DEFAULT
from pal.backtest.metrics import block_bootstrap_ci, compute
from pal.backtest.validation import (
    chronological_split,
    perturb_value,
    sensitivity_report,
    walk_forward_folds,
)
from pal.data.budget import ProviderBudget
from pal.data.calendar import sessions_for
from pal.data.quality import validate
from pal.data.service import MarketDataService, get_adapter, is_paid_adapter
from pal.data.universe import Universe
from pal.db import Database
from pal.discovery.engine import DiscoveryEngine
from pal.experiments.store import ExperimentStore
from pal.paper.forward import ForwardObserver
from pal.strategies.library import by_asset_class, library
from pal.strategies.registry import StrategyRegistry


# -- append-only experiment records -------------------------------------
def _run_one(db, frame, dataset_id, key):
    store = ExperimentStore(db)
    engine = DiscoveryEngine(db, store=store, registry=StrategyRegistry(db))
    return engine.run_experiment(
        spec=library()[key], frame=frame, dataset_id=dataset_id,
        cost=FUTURES_DEFAULT, symbol="MNQ", asset_class="futures",
        split=chronological_split(len(frame), purge=5),
        walk_forward=False, n_trials=1, starting_equity=100_000.0,
        sensitivity=False)


def test_experiment_rows_cannot_be_deleted(db, futures_frame):
    dataset_id, frame = futures_frame
    out = _run_one(db, frame, dataset_id, "fut_opening_range_breakout")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM experiments WHERE run_id=?", (out["run_id"],))
    assert ExperimentStore(db).get(out["run_id"]) is not None


def test_experiment_metrics_are_immutable(db, futures_frame):
    dataset_id, frame = futures_frame
    out = _run_one(db, frame, dataset_id, "fut_opening_range_breakout")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE experiments SET metrics_json='{}' WHERE run_id=?",
                   (out["run_id"],))
    # A lifecycle-only update is permitted.
    store = ExperimentStore(db)
    store.set_status(out["run_id"], "invalidated", reason="manual review")
    assert store.get(out["run_id"])["status"] == "invalidated"


def test_experiment_lifecycle_events_are_recorded(db, futures_frame):
    dataset_id, frame = futures_frame
    out = _run_one(db, frame, dataset_id, "fut_opening_range_breakout")
    store = ExperimentStore(db)
    store.invalidate(out["run_id"], "spurious correlation")
    events = store.events(out["run_id"])
    kinds = [e["event"] for e in events]
    assert "created" in kinds
    assert "status_changed" in kinds
    assert store.get(out["run_id"])["termination_reason"] == "spurious correlation"


def test_failed_experiment_is_preserved(db, futures_frame):
    dataset_id, frame = futures_frame
    store = ExperimentStore(db)
    engine = DiscoveryEngine(db, store=store, registry=StrategyRegistry(db))
    # A strategy whose required feature does not exist must fail without losing
    # the record.
    from pal.strategies.spec import Condition, StrategySpec
    bad = StrategySpec(key="bad_missing_feature", entry=[Condition("no_such_feature", ">", 1)])
    res = engine.run_campaign(frame=frame, dataset_id=dataset_id,
                              cost=FUTURES_DEFAULT, symbol="MNQ",
                              asset_class="futures", candidates=[bad],
                              walk_forward=False)
    assert res["results"][0]["status"] == "failed"
    stored = store.get(res["results"][0]["run_id"])
    assert stored is not None and stored["status"] == "failed"


def test_experiment_records_hashes_and_revision(db, futures_frame):
    dataset_id, frame = futures_frame
    out = _run_one(db, frame, dataset_id, "fut_opening_range_breakout")
    exp = ExperimentStore(db).get(out["run_id"])
    assert exp["param_hash"]
    assert exp["software_version"]
    assert exp["git_commit"]
    assert exp["validation"] is not None
    assert exp["execution"]["fill_model"]


def test_search_history_includes_invalidated(db, futures_frame):
    dataset_id, frame = futures_frame
    out = _run_one(db, frame, dataset_id, "fut_opening_range_breakout")
    store = ExperimentStore(db)
    store.invalidate(out["run_id"], "review")
    history = store.search_history()
    statuses = {h["status"] for h in history}
    assert "invalidated" in statuses


# -- provider budget -----------------------------------------------------
def test_paid_provider_disabled_by_default(db):
    b = ProviderBudget(db=db)
    d = b.check("polygon", est_cost_usd=1.0)
    assert not d.allowed
    assert d.paid


def test_paid_provider_allowed_within_cap(db, monkeypatch):
    b = ProviderBudget(allow_paid=True, monthly_cap_usd=10.0, db=db)
    assert b.check("polygon", est_cost_usd=1.0).allowed
    b.record("polygon", requests=1, rows=100, est_cost_usd=9.5)
    d = b.check("polygon", est_cost_usd=1.0)
    assert not d.allowed  # would exceed the 10.0 cap


def test_free_provider_always_allowed(db):
    b = ProviderBudget(db=db)
    assert b.check("stooq").allowed
    assert b.check("synthetic").allowed


def test_paid_adapter_is_refused(db):
    with pytest.raises(ValueError):
        get_adapter("polygon")
    assert is_paid_adapter("polygon")
    assert not is_paid_adapter("synthetic")


def test_service_refuses_paid_fetch(db):
    svc = MarketDataService(db)
    with pytest.raises(PermissionError):
        svc.fetch_and_store("polygon", "AAPL", interval="1d",
                            start="2024-01-01", end="2024-01-10",
                            est_cost_usd=5.0)


# -- forward observation isolation --------------------------------------
def test_forward_observation_is_labelled_hypothetical(db, futures_frame):
    dataset_id, frame = futures_frame
    obs = ForwardObserver(db).observe(
        spec=library()["fut_vwap_reversion"], symbol="MNQ",
        feed=frame.to_dict("records"), cost=FUTURES_DEFAULT)
    assert "hypothetical" in obs.label
    d = obs.to_dict()
    assert d["mode"] == "forward_observation"
    assert all("label" in o for o in d["observations"])


def test_forward_observations_stored_separately(db, futures_frame):
    dataset_id, frame = futures_frame
    ForwardObserver(db).observe(spec=library()["fut_vwap_reversion"], symbol="MNQ",
                                feed=frame.to_dict("records"), cost=FUTURES_DEFAULT)
    rows = db.query("SELECT * FROM forward_observations")
    assert len(rows) == 1
    # It must not appear as a paper replay run.
    assert db.query_one("SELECT COUNT(*) AS n FROM paper_runs")["n"] == 0


def test_forward_observation_records_excursions_and_fills(db, futures_frame):
    dataset_id, frame = futures_frame
    obs = ForwardObserver(db).observe(
        spec=library()["fut_vwap_reversion"], symbol="MNQ",
        feed=frame.to_dict("records"), cost=FUTURES_DEFAULT)
    d = obs.to_dict()
    # Signals are counted; fills model the next-bar-open assumption.
    assert d["signals"] >= 1
    entries = [o for o in d["observations"] if o["kind"] == "signal_entry"]
    exits = [o for o in d["observations"] if o["kind"] == "signal_exit"]
    assert entries and exits
    for e in entries:
        assert "signal_ts" in e and e["signal_ts"] != e["ts"]
    for x in exits:
        assert x["mae_pct"] >= 0 and x["mfe_pct"] >= 0
    assert d["mean_mae_pct"] is not None
    assert d["mean_mfe_pct"] is not None


def test_forward_observation_counts_missed_fill_at_series_end(db):
    import pandas as pd
    # A signal on the final bar has no following bar to fill against.
    frame = pd.DataFrame({
        "ts": ["2024-01-02T13:30:00Z", "2024-01-02T13:35:00Z"],
        "open": [1.0, 1.0], "high": [1.1, 1.1], "low": [0.9, 0.9],
        "close": [1.0, 1.2], "volume": [1000, 1000]})
    from pal.strategies.spec import Condition, StrategySpec
    spec = StrategySpec(key="always", direction=1, family="t", asset_class="equity",
                        entry=[Condition("returns_1", ">", -1.0)], exit=[])
    obs = ForwardObserver(db).observe(spec=spec, symbol="X",
                                      feed=frame.to_dict("records"),
                                      cost=FUTURES_DEFAULT)
    d = obs.to_dict()
    assert d["missed_fills"] >= 1
    assert any(o["kind"] == "signal_no_fill" for o in d["observations"])


# -- session-aware quality ----------------------------------------------
def test_quality_counts_zero_volume_separately():
    frame = pd.DataFrame({
        "ts": ["2024-01-02T13:30:00Z", "2024-01-02T13:35:00Z"],
        "open": [1.0, 1.0], "high": [1.1, 1.1], "low": [0.9, 0.9],
        "close": [1.0, 1.0], "volume": [0, 100],
    })
    rep = validate(frame, interval="5m")
    assert rep.zero_volume_bars == 1
    assert rep.ok  # zero volume alone is not a failure


def test_quality_detects_bad_ohlc_and_dupes():
    frame = pd.DataFrame({
        "ts": ["2024-01-02T13:30:00Z", "2024-01-02T13:30:00Z"],
        "open": [1.0, 1.0], "high": [0.5, 1.2], "low": [0.9, 0.8],
        "close": [1.0, 1.0], "volume": [10, 10],
    })
    rep = validate(frame, interval="5m")
    assert not rep.ok
    assert rep.bad_ohlc >= 1
    assert rep.duplicate_ts == 1


def test_session_completeness_uses_calendar():
    # Two 5m bars inside a declared session, with a real gap between them.
    frame = pd.DataFrame({
        "ts": ["2024-01-02T13:30:00Z", "2024-01-02T13:45:00Z"],
        "open": [1, 1], "high": [1.1, 1.1], "low": [0.9, 0.9],
        "close": [1, 1], "volume": [10, 10],
    })
    sessions = sessions_for("equity", "equity_regular", "2024-01-02", "2024-01-02")
    rep = validate(frame, interval="5m", sessions=sessions)
    assert rep.calendar_used
    assert rep.missing_bars >= 2  # 13:35 and 13:40 absent


def test_quality_flags_stale_prices():
    ts = pd.date_range("2024-01-02T13:30:00Z", periods=8, freq="5min").strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    frame = pd.DataFrame({
        "ts": ts, "open": [1.0] * 8, "high": [1.0] * 8, "low": [1.0] * 8,
        "close": [1.0] * 8, "volume": [10] * 8,
    })
    rep = validate(frame, interval="5m")
    assert rep.stale_prices > 0


# -- universe / survivorship --------------------------------------------
def test_universe_point_in_time(db):
    u = Universe(db)
    u.add("DEAD", effective_from="2024-01-01", effective_to="2024-06-01",
          reason="delisted")
    u.add("ALIVE", effective_from="2024-01-01")
    assert "DEAD" in u.as_of("2024-03-01")
    assert "DEAD" not in u.as_of("2024-09-01")  # delisted: drops out
    assert "ALIVE" in u.as_of("2024-09-01")
    assert u.has_membership()
    assert "point-in-time" in u.coverage_note().lower()


def test_universe_reports_missing_calendar(db):
    u = Universe(db)
    assert not u.has_membership()
    assert "survivorship" in u.coverage_note().lower()


def test_universe_load_csv_imports_membership(db, tmp_path):
    csv = tmp_path / "uni.csv"
    csv.write_text(
        "symbol,effective_from,effective_to,reason\n"
        "abcd,2020-01-01,2023-06-30,delisted\n"
        "EFGH,2021-03-01,,listed\n"
    )
    u = Universe(db)
    out = u.load_csv(str(csv))
    assert out["inserted"] == 2
    # Symbols are upper-cased and the delisted one drops out after its end date.
    assert "ABCD" in u.as_of("2021-01-01")
    assert "ABCD" not in u.as_of("2024-01-01")
    assert "EFGH" in u.as_of("2024-01-01")
    assert u.has_membership()


def test_universe_load_csv_rejects_missing_columns(db, tmp_path):
    csv = tmp_path / "bad.csv"
    csv.write_text("ticker,start\nAAA,2020-01-01\n")
    with pytest.raises(ValueError, match="missing required column"):
        Universe(db).load_csv(str(csv))


def test_universe_load_csv_rejects_blank_required_field(db, tmp_path):
    csv = tmp_path / "blank.csv"
    csv.write_text("symbol,effective_from\n,2020-01-01\n")
    with pytest.raises(ValueError, match="required"):
        Universe(db).load_csv(str(csv))


def test_universe_current_symbols_is_labelled_not_point_in_time(db):
    u = Universe(db)
    out = u.load_current_symbols(["AAPL", "MSFT"], as_of="2024-01-01")
    assert out["point_in_time"] is False
    assert "survivorship" in out["note"].lower()
    # It still populates membership, but only from as_of onward.
    assert "AAPL" in u.as_of("2024-06-01")
    assert "AAPL" not in u.as_of("2023-01-01")


def test_universe_add_many_is_idempotent_per_call(db):
    u = Universe(db)
    rows = [{"symbol": "AAA", "effective_from": "2020-01-01"},
            {"symbol": "BBB", "effective_from": "2020-01-01"}]
    assert u.add_many(rows) == 2
    assert u.add_many([]) == 0


# -- validation robustness ----------------------------------------------
def test_block_bootstrap_widens_ci_for_autocorrelated_data():
    rng = np.random.default_rng(0)
    # Positively autocorrelated series (streaks).
    x = np.cumsum(rng.normal(0, 1, 400))
    x = x - x.mean()
    lo_i, hi_i = compute(list(x)).expectancy_ci_low, compute(list(x)).expectancy_ci_high
    lo_b, hi_b = block_bootstrap_ci(x, block=20)
    assert (hi_b - lo_b) >= (hi_i - lo_i) * 0.9


def test_sensitivity_report_flags_fragile_strategy():
    base = {"expectancy": 0.01}
    fragile = [{"expectancy": 0.01}, {"expectancy": -0.02}, {"expectancy": -0.03}]
    robust = [{"expectancy": 0.01}, {"expectancy": 0.012}, {"expectancy": 0.009}]
    assert not sensitivity_report(base, fragile)["robust"]
    assert sensitivity_report(base, robust)["robust"]


def test_perturb_value_grid():
    grid = perturb_value(1.0, rel=0.2, steps=5)
    assert grid[0] == pytest.approx(0.8)
    assert grid[-1] == pytest.approx(1.2)
    assert perturb_value(True) == [True]


def test_walk_forward_embargo_gap():
    folds = list(walk_forward_folds(600, train_size=200, test_size=50, embargo=10))
    assert folds
    for tr, te in folds:
        assert te[0] - tr[1] == 10


def test_metrics_report_min_sample_gate():
    m = compute([0.01, -0.01, 0.02])
    assert m.extra["meets_min_sample"] is False
    m2 = compute([0.01] * 40)
    assert m2.extra["meets_min_sample"] is True


# -- asset class separation ---------------------------------------------
def test_equity_and_futures_hypotheses_are_separate():
    eq = by_asset_class("equity")
    fut = by_asset_class("futures")
    assert eq and fut
    assert set(eq) & set(fut) == set()
    for s in fut.values():
        assert s.asset_class == "futures"
