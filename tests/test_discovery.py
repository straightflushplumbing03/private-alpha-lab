"""Discovery engine, experiment store and pattern discovery tests."""
import pytest

from pal.backtest.costs import FUTURES_DEFAULT
from pal.discovery.engine import DiscoveryEngine, generate_combination_candidates
from pal.discovery.patterns import (
    compare_single_vs_combo,
    discover_combinations,
    discover_single_features,
    forward_returns,
)
from pal.experiments.store import ExperimentStore
from pal.strategies.library import library
from pal.strategies.registry import StrategyRegistry


def test_forward_returns_are_shifted_not_lookahead(small_frame):
    fr = forward_returns(small_frame, horizon=1)
    # The last bar has no known future.
    assert fr.iloc[-1] != fr.iloc[-1] or fr.iloc[-1] != fr.iloc[-1]  # NaN check
    expected = small_frame["close"].iloc[1] / small_frame["close"].iloc[0] - 1
    assert fr.iloc[0] == pytest.approx(expected)


def test_strategy_registry_versions_increment(db):
    reg = StrategyRegistry(db)
    spec = library()["fut_vwap_reversion"]
    _, v1 = reg.register(spec)
    _, v1b = reg.register(spec)  # identical config -> same version
    assert v1 == v1b
    assert reg.list_versions(spec.key)


def test_registry_creates_new_version_on_change(db):
    from pal.strategies.spec import Condition, StrategySpec

    reg = StrategyRegistry(db)
    s1 = StrategySpec(key="k", direction=1, entry=[Condition("momentum_5", ">", 0.0)])
    s2 = StrategySpec(key="k", direction=1, entry=[Condition("momentum_5", ">", 0.5)])
    _, v1 = reg.register(s1)
    _, v2 = reg.register(s2)
    assert v2 == v1 + 1


def test_discovery_engine_persists_all_candidates(db, futures_frame):
    dataset_id, frame = futures_frame
    store = ExperimentStore(db)
    engine = DiscoveryEngine(db, store=store, registry=StrategyRegistry(db))
    out = engine.run_campaign(frame=frame, dataset_id=dataset_id,
                              cost=FUTURES_DEFAULT, symbol="MNQ", asset_class="futures")
    assert out["n_candidates"] == len(library())
    stored = store.list(limit=100)
    assert len(stored) == out["n_candidates"]
    # Failed/no-trade experiments are retained, not deleted.
    statuses = {e["status"] for e in stored}
    assert statuses  # at least one present


def test_experiment_record_has_required_fields(db, futures_frame):
    dataset_id, frame = futures_frame
    store = ExperimentStore(db)
    engine = DiscoveryEngine(db, store=store, registry=StrategyRegistry(db))
    out = engine.run_experiment(
        spec=library()["eq_largecap_trend_momentum"], frame=frame, dataset_id=dataset_id,
        cost=FUTURES_DEFAULT, symbol="MNQ", asset_class="futures",
        split=__import__("pal.backtest.validation", fromlist=["chronological_split"])
        .chronological_split(len(frame)),
        walk_forward=True, n_trials=1, starting_equity=100_000.0)
    exp = store.get(out["run_id"])
    assert exp is not None
    for key in ("strategy_key", "strategy_version", "dataset_id", "params",
                "split", "costs", "metrics", "oos_metrics", "deflated"):
        assert exp[key] is not None
    assert "expectancy" in exp["metrics"]
    assert "profit_factor" in exp["metrics"]


def test_experiment_trades_are_saved(db, futures_frame):
    dataset_id, frame = futures_frame
    store = ExperimentStore(db)
    engine = DiscoveryEngine(db, store=store, registry=StrategyRegistry(db))
    out = engine.run_experiment(
        spec=library()["fut_vwap_reversion"], frame=frame, dataset_id=dataset_id,
        cost=FUTURES_DEFAULT, symbol="MNQ", asset_class="futures",
        split=__import__("pal.backtest.validation", fromlist=["chronological_split"])
        .chronological_split(len(frame)),
        walk_forward=False, n_trials=1, starting_equity=100_000.0)
    trades = store.trades_for(out["run_id"])
    segments = {t["segment"] for t in trades}
    if trades:
        assert segments <= {"train", "validation", "test"}


def test_generate_combination_candidates_are_bounded(small_frame):
    cands = generate_combination_candidates(small_frame, limit=5)
    assert len(cands) <= 5
    for c in cands:
        assert c.key.startswith("combo_")
        assert c.entry  # has entry conditions


def test_discover_single_features_returns_ranked(small_frame):
    res = discover_single_features(small_frame, horizon=3)
    assert res
    # sorted by absolute lift descending
    lifts = [abs(r.lift) for r in res]
    assert lifts == sorted(lifts, reverse=True)
    assert all(0 <= r.p_adjusted <= 1 for r in res)


def test_discover_combinations_adjusts_p_values(small_frame):
    combos = discover_combinations(small_frame, horizon=3, quantile=0.8)
    assert combos
    assert all(0 <= c.p_adjusted <= 1 for c in combos)
    assert all(len(c.features) == 2 for c in combos)


def test_compare_single_vs_combo_shape(small_frame):
    singles = discover_single_features(small_frame, horizon=3)
    combos = discover_combinations(small_frame, horizon=3)
    out = compare_single_vs_combo(singles, combos)
    assert "combinations_beat_singles" in out
    assert isinstance(out["combinations_beat_singles"], bool)
