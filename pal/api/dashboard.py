"""Dashboard aggregation service.

Collects the figures the research dashboard displays into one payload:
market overview, discovery statistics, active experiments, best validated
strategies, paper-trading performance, risk/drawdown monitoring and data
quality / connection status.

Every figure is sourced from stored records. Where data is missing or
unavailable the payload says so explicitly rather than showing a fabricated
zero.
"""
from __future__ import annotations

import json

from pal.data.budget import ProviderBudget
from pal.data.coverage import CoverageReport
from pal.data.ingest import IngestionManifest
from pal.data.security_master import SecurityMaster
from pal.data.service import MarketDataService
from pal.data.universe import Universe
from pal.db import Database
from pal.experiments.store import ExperimentStore
from pal.paper.forward import ForwardObserver
from pal.paper.simulator import PaperTrader, portfolio_exposure
from pal.ranking import evidence_level, rank_experiments, validated

UNIVERSES = {
    "equities_smallcap": {
        "label": "US small-cap momentum / reversal",
        "criteria": {
            "price": "$0.50 - $5 preferred",
            "float": "below 25M preferred",
            "relative_volume": "2x or higher",
            "premarket_volume": "1M preferred",
            "other": "news catalysts, tight spreads",
        },
    },
    "equities_largecap": {
        "label": "US large-cap (alternative opportunities)",
        "criteria": {"note": "researched separately to find non-small-cap edges"},
    },
    "futures": {
        "label": "Index futures",
        "symbols": ["MNQ", "MES", "NQ", "ES"],
        "note": "intraday and swing studied separately",
    },
}


class DashboardService:
    def __init__(self, db: Database):
        self.db = db
        self.data = MarketDataService(db)
        self.experiments = ExperimentStore(db)
        self.paper = PaperTrader(db)
        self.forward = ForwardObserver(db)
        self.universe = Universe(db)
        self.budget = ProviderBudget(db=db)
        self.master = SecurityMaster(db)
        self.manifest = IngestionManifest(db)
        self.coverage = CoverageReport(db)

    def market_overview(self) -> dict:
        rows = self.db.query(
            "SELECT id, symbol, asset_class, interval, row_count, completeness, "
            "coverage_start, coverage_end, source FROM datasets ORDER BY symbol")
        by_class: dict[str, list] = {}
        for r in rows:
            by_class.setdefault(r["asset_class"], []).append(dict(r))
        return {
            "datasets": [dict(r) for r in rows],
            "by_asset_class": by_class,
            "universes": UNIVERSES,
        }

    def discovery_stats(self) -> dict:
        counts = self.experiments.counts()
        by_status = counts["by_status"]
        total = counts["total"]
        completed = by_status.get("completed", 0)
        no_trades = by_status.get("no_trades", 0)
        exp = self.experiments.list(limit=1000)
        positive_is = sum(1 for e in exp if (e.get("metrics") or {}).get("expectancy", 0) > 0)
        positive_oos = sum(1 for e in exp if (e.get("oos_metrics") or {}).get("expectancy", 0) > 0)
        evidence: dict[str, int] = {}
        robustness: dict[str, int] = {}
        for e in exp:
            lvl = evidence_level(e)
            evidence[lvl] = evidence.get(lvl, 0) + 1
            verdict = ((e.get("validation") or {}).get("robustness") or {}).get("verdict")
            if verdict:
                robustness[verdict] = robustness.get(verdict, 0) + 1
        return {
            "total_experiments": total,
            "by_status": by_status,
            "by_strategy": counts["by_strategy"],
            "completed": completed,
            "no_trade_experiments": no_trades,
            "positive_in_sample": positive_is,
            "positive_out_of_sample": positive_oos,
            "evidence_levels": evidence,
            "robustness_verdicts": robustness,
            "note": (
                "Failed and no-trade experiments are retained. A positive "
                "in-sample count is not evidence of an edge; only the "
                "'robust_out_of_sample' and 'paper_confirmed' evidence levels "
                "represent a surviving result."
            ),
        }

    def active_experiments(self, limit: int = 25) -> list[dict]:
        out = []
        for e in self.experiments.list(limit=limit):
            m = e.get("metrics") or {}
            oos = e.get("oos_metrics") or {}
            out.append({
                "run_id": e["run_id"],
                "strategy_key": e["strategy_key"],
                "strategy_version": e["strategy_version"],
                "status": e["status"],
                "trades": m.get("trades", 0),
                "oos_trades": oos.get("trades", 0),
                "expectancy": round(m.get("expectancy", 0.0), 4),
                "oos_expectancy": round(oos.get("expectancy", 0.0), 4),
                "evidence": evidence_level(e),
                "robustness": ((e.get("validation") or {}).get("robustness")
                               or {}).get("verdict"),
                "created_at": e["created_at"],
            })
        return out

    def best_strategies(self, limit: int = 10) -> dict:
        exps = self.experiments.list(limit=1000)
        paper = {r["strategy_key"]: r for r in self.paper.list_runs(limit=1000)}
        paper_returns = {}
        for key, run in paper.items():
            start = run["starting_equity"] or 1
            paper_returns[key] = (run["last_equity"] - start) / start
        ranked = rank_experiments(exps, paper_by_strategy=paper_returns)
        val = validated(ranked)
        return {
            "ranked": [r.to_dict() for r in ranked[:limit]],
            "validated": [r.to_dict() for r in val[:limit]],
            "validated_count": len(val),
            "note": (
                "A strategy is only listed as validated when it has "
                "out-of-sample support and no disqualifying flag."
            ),
        }

    def paper_performance(self) -> dict:
        perf = self.paper.performance()
        runs = self.paper.list_runs(limit=25)
        details = []
        for r in runs:
            d = self.paper.run_detail(r["run_id"])
            if d:
                details.append(d)
        return {
            "summary": perf,
            "recent_runs": runs,
            "exposure": portfolio_exposure(details),
            "forward_observations": self.forward.list_observations(),
            "mode_note": (
                "Historical replay simulates fills against recorded bars. "
                "Forward observations are hypothetical signals from a feed. "
                "Neither places a real order."
            ),
        }


    def risk_monitoring(self) -> dict:
        exps = self.experiments.list(limit=1000)
        drawdowns = []
        for e in exps:
            m = e.get("metrics") or {}
            if m.get("trades", 0) > 0:
                drawdowns.append({
                    "strategy_key": e["strategy_key"],
                    "max_drawdown_pct": round(m.get("max_drawdown_pct", 0.0), 4),
                    "profit_factor": m.get("profit_factor"),
                    "expectancy": round(m.get("expectancy", 0.0), 4),
                })
        drawdowns.sort(key=lambda d: d["max_drawdown_pct"], reverse=True)
        worst = drawdowns[0]["max_drawdown_pct"] if drawdowns else 0.0
        avg = (sum(d["max_drawdown_pct"] for d in drawdowns) / len(drawdowns)) if drawdowns else 0.0
        return {
            "strategies_with_trades": len(drawdowns),
            "worst_max_drawdown_pct": round(worst, 4),
            "average_max_drawdown_pct": round(avg, 4),
            "top_drawdowns": drawdowns[:10],
            "live_trading_enabled": False,
            "note": "Live order routing does not exist in this release.",
        }

    def data_status(self) -> dict:
        return {
            "connections": self.data.connection_status(),
            "coverage": self.data.coverage_summary(),
            "datasets": self.data.list_datasets()[:50],
            "provider_budget": self.budget.usage_report(),
            "universe_note": self.universe.coverage_note(),
            "universe_coverage": self.universe.coverage_stats(),
            "identity": self.master.stats(),
            "ingestion": self.manifest.summary(),
            "ingestion_failures": self.manifest.failures(limit=10),
            "unsatisfied_capabilities": self.coverage.gaps(),
        }

    def ldms(self, *, dataset_id: int | None = None) -> dict:
        """LDMS section: status, variants, environment, map, score, results."""
        from pal.ldms.service import LDMSResearch
        return LDMSResearch(self.db).dashboard(dataset_id=dataset_id)

    def prebreakout(self) -> dict:
        """Pre-breakout research section: latest study, coverage, and scan.

        Reads the report written by ``pal.prebreakout.pipeline``. When no study
        has been run it says so plainly instead of showing invented numbers.
        """
        import json
        from pathlib import Path

        out_dir = Path("docs/prebreakout")
        result_path = out_dir / "run_result.json"
        if not result_path.exists():
            return {"status": "not_run",
                    "message": "run `python -m pal.cli prebreakout study` to "
                               "generate the pre-breakout research report"}
        try:
            result = json.loads(result_path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            return {"status": "unreadable", "message": str(exc)}

        cov = result.get("coverage", {})
        tour = result.get("tournament", {})
        return {
            "status": "ok",
            "generated_at": result.get("generated_at"),
            "study_window": result.get("study_window"),
            "universe": {
                "symbols_with_data": cov.get("symbols_with_data"),
                "symbols_failed": cov.get("symbols_failed"),
                "sessions_covered": cov.get("sessions_covered"),
                "price_band_rows": cov.get("price_band_rows"),
            },
            "data_limits": {
                "intraday": cov.get("intraday_available"),
                "premarket_volume": cov.get("premarket_volume_available"),
                "float_point_in_time": cov.get("float_pit_available"),
                "delisted_prices": cov.get("delisted_prices_available"),
                "spreads": cov.get("spreads_available"),
            },
            "base_rates": result.get("base_rates"),
            "panel": {
                "rows": result.get("panel_rows"),
                "breakouts": result.get("panel_breakouts"),
            },
            "directional": result.get("directional"),
            "winner": tour.get("winner"),
            "candidates": [
                {"key": c.get("key"), "verdict": c.get("verdict"),
                 "train_lift": c.get("train_lift")}
                for c in tour.get("candidates", [])
            ],
            "survivorship_note": cov.get("survivorship_note"),
        }

    def qqq_options(self) -> dict:
        """QQQ options research section: latest study, validation and readiness.

        Reads the report written by ``pal.qqq_options.pipeline``. It reports the
        shadow label and refuses to imply an option P&L exists.
        """
        import json
        from pathlib import Path

        result_path = Path("docs/qqq_options/run_result.json")
        if not result_path.exists():
            return {"status": "not_run",
                    "message": "run `python -m pal.cli qqq-options study` to "
                               "generate the QQQ options research report"}
        try:
            r = json.loads(result_path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            return {"status": "unreadable", "message": str(exc)}

        rd = r.get("readiness", {})
        val = r.get("validation", {})
        return {
            "status": "ok",
            "generated_at": r.get("generated_at"),
            "session": r.get("session"),
            "label": r.get("label"),
            "option_pnl_available": False,
            "data": r.get("data"),
            "sessions": r.get("sessions"),
            "signals": r.get("signals"),
            "signals_by_strategy": r.get("signals_by_strategy"),
            "shadow": {k: v for k, v in r.get("shadow_summary", {}).items()
                       if k != "by_strategy"},
            "validation_verdict": val.get("verdict"),
            "validation_reasons": val.get("reasons"),
            "holdout": val.get("holdout"),
            "stability": {k: r.get("stability", {}).get(k)
                          for k in ("assessed", "positive_sets", "sets", "stable")},
            "profitability": r.get("profitability"),
            "readiness": {
                "verdict": rd.get("verdict"),
                "ready_for_signal": rd.get("ready_for_signal"),
                "ready_for_option_fill": rd.get("ready_for_option_fill"),
                "blockers": rd.get("blockers"),
                "risk": rd.get("risk"),
            },
        }

    def full_snapshot(self) -> dict:
        latest = self.db.query_one(
            "SELECT id FROM datasets ORDER BY id DESC LIMIT 1")
        dataset_id = int(latest["id"]) if latest else None
        return {
            "market_overview": self.market_overview(),
            "discovery": self.discovery_stats(),
            "active_experiments": self.active_experiments(),
            "best_strategies": self.best_strategies(),
            "paper_trading": self.paper_performance(),
            "risk": self.risk_monitoring(),
            "data_status": self.data_status(),
            "ldms": self.ldms(dataset_id=dataset_id),
            "prebreakout": self.prebreakout(),
            "qqq_options": self.qqq_options(),
            "search_history": self.experiments.search_history(),
        }

