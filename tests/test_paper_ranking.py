"""Paper trading, ranking and API tests."""
import pytest

from pal.api.dashboard import DashboardService
from pal.api.services import ResearchService
from pal.backtest.costs import FUTURES_DEFAULT
from pal.paper.simulator import PaperExecution, PaperTrader
from pal.ranking import (
    evidence_level,
    rank_experiments,
    validated,
    score_experiment,
)
from pal.strategies.library import library


def test_paper_trader_records_orders_and_equity(db, futures_frame):
    dataset_id, frame = futures_frame
    pt = PaperTrader(db)
    res = pt.run(spec=library()["fut_vwap_reversion"], frame=frame, symbol="MNQ",
                 cost=FUTURES_DEFAULT, dataset_id=dataset_id)
    assert res.run_id.startswith("paper_")
    assert res.orders
    assert res.equity_curve
    # Every filled order records execution assumptions.
    for o in res.orders:
        if o["status"] == "filled":
            assert o["slippage"] is not None
            assert o["commission"] is not None


def test_paper_trader_never_marks_live_orders(db, futures_frame):
    dataset_id, frame = futures_frame
    pt = PaperTrader(db)
    res = pt.run(spec=library()["fut_vwap_reversion"], frame=frame, symbol="MNQ",
                 cost=FUTURES_DEFAULT, dataset_id=dataset_id)
    allowed = {"buy", "sell", "mark"}
    assert {o["side"] for o in res.orders} <= allowed


def test_paper_run_persisted_and_retrievable(db, futures_frame):
    dataset_id, frame = futures_frame
    pt = PaperTrader(db)
    res = pt.run(spec=library()["fut_vwap_reversion"], frame=frame, symbol="MNQ",
                 cost=FUTURES_DEFAULT, dataset_id=dataset_id)
    detail = pt.run_detail(res.run_id)
    assert detail is not None
    assert detail["execution"]["fill_model"] == "next_bar_open"
    assert "orders" in detail
    perf = pt.performance()
    assert perf["runs"] == 1


def test_ranking_scores_and_flags():
    exp = {
        "run_id": "r1", "strategy_key": "s", "strategy_version": 1,
        "metrics": {"trades": 100, "expectancy": 5.0, "avg_return_pct": 0.005,
                    "profit_factor": 1.5, "max_drawdown_pct": 0.1, "extra": {}},
        "oos_metrics": {"trades": 40, "expectancy": 4.0},
        "deflated": {"dsr": 0.8, "bonferroni_p": 0.01,
                     "oos_consistency": {"fraction_positive_oos": 0.7}},
    }
    r = score_experiment(exp)
    assert 0 <= r.score <= 100
    assert "fails_out_of_sample" not in r.flags


def test_ranking_flags_failed_oos():
    exp = {
        "run_id": "r2", "strategy_key": "s", "strategy_version": 1,
        "metrics": {"trades": 100, "expectancy": 5.0, "avg_return_pct": 0.005,
                    "profit_factor": 1.5, "max_drawdown_pct": 0.1, "extra": {}},
        "oos_metrics": {"trades": 40, "expectancy": -4.0},
        "deflated": {"dsr": 0.8, "bonferroni_p": 0.01,
                     "oos_consistency": {"fraction_positive_oos": 0.2}},
    }
    r = score_experiment(exp)
    assert "fails_out_of_sample" in r.flags
    assert r not in validated([r])


def test_ranking_penalises_small_samples():
    exp = {
        "run_id": "r3", "strategy_key": "s", "strategy_version": 1,
        "metrics": {"trades": 3, "expectancy": 5.0, "avg_return_pct": 0.5,
                    "profit_factor": 5.0, "max_drawdown_pct": 0.0, "extra": {}},
        "oos_metrics": {"trades": 1, "expectancy": 5.0},
        "deflated": {"dsr": 1.0, "bonferroni_p": 0.0,
                     "oos_consistency": {"fraction_positive_oos": 1.0}},
    }
    r = score_experiment(exp)
    assert "insufficient_sample" in r.flags


def test_evidence_level_progression():
    base = {"run_id": "e", "strategy_key": "s", "strategy_version": 1,
            "metrics": {"trades": 100}, "oos_metrics": {"trades": 0}}
    assert evidence_level(base) == "in_sample_only"
    base["oos_metrics"] = {"trades": 40, "expectancy": -1.0}
    assert evidence_level(base) == "failed_out_of_sample"
    base["oos_metrics"] = {"trades": 40, "expectancy": 3.0}
    assert evidence_level(base) == "out_of_sample"
    base["validation"] = {"robustness": {"verdict": "robust"}}
    assert evidence_level(base) == "robust_out_of_sample"
    assert evidence_level(base, paper_return_pct=0.05) == "paper_confirmed"
    base["metrics"] = {"trades": 0}
    assert evidence_level(base) == "none"


def test_evidence_level_requires_robust_verdict_for_top_tier():
    exp = {"run_id": "e", "strategy_key": "s", "strategy_version": 1,
           "metrics": {"trades": 100}, "oos_metrics": {"trades": 40, "expectancy": 3.0},
           "validation": {"robustness": {"verdict": "fragile"}}}
    assert evidence_level(exp) == "out_of_sample"


def test_ranking_includes_robustness_component_and_evidence():
    exp = {"run_id": "r", "strategy_key": "s", "strategy_version": 1,
           "metrics": {"trades": 100, "expectancy": 5.0, "avg_return_pct": 0.005,
                       "profit_factor": 1.5, "max_drawdown_pct": 0.1, "extra": {}},
           "oos_metrics": {"trades": 40, "expectancy": 4.0},
           "deflated": {"dsr": 0.8, "bonferroni_p": 0.01,
                        "oos_consistency": {"fraction_positive_oos": 0.7}},
           "validation": {"robustness": {"verdict": "robust"}}}
    r = score_experiment(exp)
    assert "robustness" in r.components
    assert r.components["robustness"] == 1.0
    assert r.evidence == "robust_out_of_sample"
    assert r.robustness_verdict == "robust"


def test_ranking_flags_fragile_robustness():
    exp = {"run_id": "r", "strategy_key": "s", "strategy_version": 1,
           "metrics": {"trades": 100, "expectancy": 5.0, "avg_return_pct": 0.005,
                       "profit_factor": 1.5, "max_drawdown_pct": 0.1, "extra": {}},
           "oos_metrics": {"trades": 40, "expectancy": 4.0},
           "deflated": {"dsr": 0.8, "bonferroni_p": 0.01,
                        "oos_consistency": {"fraction_positive_oos": 0.7}},
           "validation": {"robustness": {"verdict": "fragile"}}}
    r = score_experiment(exp)
    assert "robustness_fragile" in r.flags


def test_ranking_does_not_validate_a_robustness_disqualified_strategy():
    """A strategy the adversarial battery disqualified must never be reported as
    validated, however good its out-of-sample point estimate looks."""
    exp = {"run_id": "r", "strategy_key": "s", "strategy_version": 1,
           "metrics": {"trades": 100, "expectancy": 5.0, "avg_return_pct": 0.005,
                       "profit_factor": 1.5, "max_drawdown_pct": 0.1, "extra": {}},
           "oos_metrics": {"trades": 40, "expectancy": 4.0},
           "deflated": {"dsr": 0.8, "bonferroni_p": 0.01,
                        "oos_consistency": {"fraction_positive_oos": 0.7}},
           "validation": {"robustness": {"verdict": "disqualified"}}}
    r = score_experiment(exp)
    assert "robustness_disqualified" in r.flags
    assert r not in validated([r])


def test_ranking_orders_by_score_descending(db, futures_frame):
    dataset_id, frame = futures_frame
    svc = ResearchService(db)
    svc.run_campaign(dataset_id=dataset_id)
    exps = svc.experiments.list(limit=100)
    ranked = rank_experiments(exps)
    scores = [r.score for r in ranked]
    assert scores == sorted(scores, reverse=True)


def test_dashboard_snapshot_has_all_sections(db):
    dash = DashboardService(db)
    snap = dash.full_snapshot()
    for key in ("market_overview", "discovery", "active_experiments",
                "best_strategies", "paper_trading", "risk", "data_status"):
        assert key in snap
    assert snap["risk"]["live_trading_enabled"] is False


def test_dashboard_data_status_surfaces_identity_and_gaps(db):
    """The dashboard must show identity/ingestion coverage and the free-source
    capability gaps, so a reader cannot mistake missing data for full data."""
    ds = DashboardService(db).data_status()
    assert "identity" in ds and "securities" in ds["identity"]
    assert "ingestion" in ds and "by_status" in ds["ingestion"]
    assert ds["unsatisfied_capabilities"]
    assert any("Delisted" in g["capability"]
               for g in ds["unsatisfied_capabilities"])


def test_research_service_full_flow(db, futures_frame):
    dataset_id, _ = futures_frame
    svc = ResearchService(db)
    camp = svc.run_campaign(dataset_id=dataset_id, include_generated=False)
    # Equities and futures are researched separately: a futures dataset runs
    # only the futures hypotheses.
    from pal.strategies.library import by_asset_class
    assert camp["asset_class"] == "futures"
    assert camp["n_candidates"] == len(by_asset_class("futures"))
    assert camp["n_candidates"] < len(library())
    patterns = svc.discover_patterns(dataset_id=dataset_id, horizon=3)
    assert "single_features" in patterns and "combinations" in patterns
    paper = svc.run_paper(dataset_id=dataset_id, strategy_key="fut_vwap_reversion")
    assert paper["run_id"]
    fwd = svc.run_forward_observation(dataset_id=dataset_id,
                                      strategy_key="fut_vwap_reversion")
    assert fwd["mode"] == "forward_observation"
    assert "hypothetical" in fwd["label"]
    rank = svc.ranking()
    assert "ranked" in rank and "validated" in rank

