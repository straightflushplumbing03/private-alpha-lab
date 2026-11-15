"""Research service — orchestration used by both the CLI and the HTTP API.

Keeps the "what does the platform actually do" logic in one place so the API
and the command line cannot drift apart.
"""
from __future__ import annotations

import pandas as pd

from pal.backtest.costs import EQUITY_DEFAULT, FUTURES_DEFAULT, CostModel, equity_cost_model
from pal.backtest.validation import chronological_split, slice_frame
from pal.data.budget import ProviderBudget
from pal.data.coverage import CoverageReport
from pal.data.futures import point_value
from pal.data.ingest import DataIngestor, IngestionManifest
from pal.data.intraday import plan_intraday
from pal.data.pit_sources import PIT_SOURCES, PitSourceClient, build_pit_universe
from pal.data.security_master import SecurityMaster
from pal.data.service import MarketDataService
from pal.data.universe import Universe
from pal.db import Database
from pal.discovery.engine import (
    DiscoveryEngine,
    generate_combination_candidates,
    training_frame,
)
from pal.discovery.patterns import (
    compare_single_vs_combo,
    discover_combinations,
    discover_single_features,
)
from pal.experiments.store import ExperimentStore
from pal.paper.forward import ForwardObserver
from pal.paper.simulator import PaperExecution, PaperTrader, portfolio_exposure
from pal.ranking import rank_experiments, validated
from pal.scanner import Criterion, PRESETS, criteria_for_preset, scan
from pal.scanner.screen_store import ScreenStore
from pal.scanner.store import ScanStore
from pal.strategies.library import by_asset_class, library as strategy_library
from pal.strategies.registry import StrategyRegistry
from pal.strategies.spec import StrategySpec


def cost_for(asset_class: str, frame: pd.DataFrame | None = None) -> CostModel:
    """Cost model for an asset class.

    Futures keep the futures default. Equities with no price sample keep the
    large-cap default. When bars are available the equity tier is chosen from
    the training-sample median price and dollar volume, so a sub-$5 name does
    not inherit the 2 bp / 3 bp large-cap assumption and the holdout does not
    choose the tier.
    """
    if asset_class == "futures":
        return FUTURES_DEFAULT
    if frame is None or frame.empty or "close" not in frame.columns:
        return EQUITY_DEFAULT
    sample = frame
    if len(frame) >= 20:
        split = chronological_split(len(frame), purge=0)
        train = slice_frame(frame, split.train)
        if not train.empty:
            sample = train
    close = pd.to_numeric(sample["close"], errors="coerce")
    price = float(close.median()) if close.notna().any() else float("nan")
    dollar_volume = None
    if "volume" in sample.columns:
        volume = pd.to_numeric(sample["volume"], errors="coerce")
        dv = close * volume
        if dv.notna().any():
            dollar_volume = float(dv.median())
    return equity_cost_model(price, avg_dollar_volume=dollar_volume)


class ResearchService:
    def __init__(self, db: Database):
        self.db = db
        self.data = MarketDataService(db)
        self.experiments = ExperimentStore(db)
        self.registry = StrategyRegistry(db)
        self.discovery = DiscoveryEngine(db, store=self.experiments, registry=self.registry)
        self.paper = PaperTrader(db)
        self.forward = ForwardObserver(db)
        self.universe = Universe(db)
        self.budget = ProviderBudget(db=db)
        self.master = SecurityMaster(db)
        self.ingest = DataIngestor(db)
        self.manifest = IngestionManifest(db)
        self.coverage = CoverageReport(db)
        self.scans = ScanStore(db)
        self.screens = ScreenStore(db)

    # -- data foundation -------------------------------------------------
    def data_coverage(self) -> dict:
        return self.coverage.build()

    def data_coverage_text(self) -> str:
        return self.coverage.render_text()

    def security_master_stats(self) -> dict:
        return self.master.stats()

    def resolve_symbol(self, symbol: str, as_of: str) -> dict | None:
        return self.master.resolve(symbol, as_of)

    def ingestion_history(self, limit: int = 50) -> dict:
        return {"recent": self.manifest.recent(limit=limit),
                "summary": self.manifest.summary()}

    def catalysts_for(self, tickers, *, start: str | None = None,
                      end: str | None = None,
                      freshness_hours: float | None = None,
                      lookback_days: int | None = None,
                      sources=None, now=None) -> dict:
        """Catalysts for one or more tickers. ``sources`` is injectable for tests."""
        from datetime import timedelta

        from pal.catalyst.engine import build_default_sources, get_catalysts
        from pal.config import load_settings

        settings = load_settings()
        if sources is None:
            sources = build_default_sources(settings)
        if freshness_hours is None:
            freshness = timedelta(hours=settings.catalyst_freshness_hours)
        else:
            freshness = timedelta(hours=float(freshness_hours))
        lookback = (settings.catalyst_lookback_days if lookback_days is None
                    else int(lookback_days))
        result = get_catalysts(
            tickers, start=start, end=end, sources=sources, now=now,
            freshness=freshness, lookback_days=lookback,
            user_agent=settings.sec_user_agent or None)
        return result.to_dict()

    def plan_intraday(self, *, symbol: str, asset_class: str, interval: str,
                      start: str, end: str,
                      extended_hours: bool = False) -> dict:
        return plan_intraday(symbol, asset_class=asset_class, interval=interval,
                             start=start, end=end,
                             extended_hours=extended_hours).to_dict()

    # -- data ------------------------------------------------------------
    def fetch_dataset(self, *, adapter: str, symbol: str, interval: str,
                      start: str, end: str, name: str | None = None,
                      est_cost_usd: float = 0.0) -> dict:
        dataset_id, md = self.data.fetch_and_store(
            adapter, symbol, interval=interval, start=start, end=end,
            dataset_name=name, est_cost_usd=est_cost_usd)
        return {
            "dataset_id": dataset_id,
            "provenance": md.provenance.to_dict(),
            "quality": md.extras.get("quality", {}),
        }

    def provider_budget(self) -> dict:
        return self.budget.usage_report()

    def universe_note(self) -> str:
        return self.universe.coverage_note()

    # -- point-in-time universe sources ----------------------------------
    def pit_sources(self) -> list[dict]:
        return [
            {"key": s.key, "title": s.title, "page": s.page, "license": s.license,
             "redistributable": s.redistributable, "kind": s.kind,
             "coverage": s.coverage, "limitations": s.limitations}
            for s in PIT_SOURCES.values()
        ]

    def build_pit_universe(self, *, sources: list[str] | None = None,
                           cache_dir: str | None = None,
                           export_csv: str | None = None,
                           allow_unlicensed: bool = False) -> dict:
        client = PitSourceClient(cache_dir=cache_dir)
        return build_pit_universe(db=self.db, sources=sources, client=client,
                                  export_csv=export_csv,
                                  allow_unlicensed=allow_unlicensed)

    def enrich_pit_cik(self) -> dict:
        from pal.data.pit_sources import enrich_with_cik

        return enrich_with_cik(db=self.db, edgar=self.ingest.edgar)

    def scan_market(self, *, config=None, frames=None, dataset_ids=None,
                    symbols=None, as_of=None, universe_as_of=None,
                    save: bool = False, preset: str | None = None) -> dict:
        """Rank symbols with the research scanner.

        Reads stored bars (or caller-supplied frames). Does not fetch and
        does not place orders. ``save`` appends the run to scan history.
        """
        from pal.scanner import ScannerConfig, ScannerEngine
        from pal.scanner.store import ScanStore

        if isinstance(config, dict):
            cfg = ScannerConfig.from_env().overridden(config)
        elif config is None:
            cfg = ScannerConfig.from_env()
        else:
            cfg = config
        engine = ScannerEngine(cfg, data=self.data, universe=self.universe)
        payload = engine.scan(
            frames=frames,
            dataset_ids=dataset_ids,
            symbols=symbols,
            as_of=as_of,
            universe_as_of=universe_as_of,
        ).to_dict()
        if save:
            payload["scan_id"] = ScanStore(self.db).record(payload, preset=preset)
        return payload

    def scan_history(self, *, limit: int = 25, scan_id: str | None = None) -> dict:
        """List saved scans, or one scan including its symbol results."""
        from pal.scanner.store import ScanStore

        store = ScanStore(self.db)
        if scan_id:
            found = store.get(scan_id)
            if found is None:
                raise KeyError(scan_id)
            return found
        return {"scans": store.recent(limit)}

    # -- strategies ------------------------------------------------------
    def strategies(self) -> list[dict]:
        out = []
        for key, spec in strategy_library().items():
            out.append({
                "key": key, "description": spec.description,
                "hypothesis": spec.hypothesis, "direction": spec.direction,
                "family": spec.family, "asset_class": spec.asset_class,
                "config": spec.config(),
            })
        return out

    # -- campaigns -------------------------------------------------------
    def run_campaign(self, *, dataset_id: int, include_generated: bool = True,
                     quantile: float = 0.8, asset_class: str | None = None,
                     notes: str = "", candidate_family: str | None = None) -> dict:
        ds = self.data.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"dataset {dataset_id} not found")
        frame = self.data.load_frame(dataset_id)
        if frame.empty:
            raise ValueError("dataset has no bars")
        asset_class = asset_class or ds["asset_class"] or "equity"
        cost = cost_for(asset_class, frame)

        # Prefer the hypotheses written for this asset class so equities and
        # futures are researched separately, as required.
        pool = by_asset_class(asset_class) or strategy_library()
        candidates = list(pool.values())
        if candidate_family:
            candidates = [c for c in candidates if c.family == candidate_family]
        if include_generated:
            # Quantiles come from the training rows only. Altering the holdout
            # must not change a candidate's thresholds.
            candidates += generate_combination_candidates(
                training_frame(frame), quantile=quantile)

        result = self.discovery.run_campaign(
            frame=frame, dataset_id=dataset_id, cost=cost,
            symbol=ds["symbol"], asset_class=asset_class,
            candidates=candidates, notes=notes,
            data_provider=ds.get("provider"), dataset_hash=ds.get("normalized_hash"),
        )
        result["dataset"] = ds
        result["asset_class"] = asset_class
        return result

    def run_single_experiment(self, *, dataset_id: int, strategy_key: str,
                              strategy_version: int | None = None) -> dict:
        ds = self.data.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"dataset {dataset_id} not found")
        frame = self.data.load_frame(dataset_id)
        if strategy_version is not None:
            row = self.registry.get(strategy_key, strategy_version)
            if not row:
                raise ValueError("strategy version not found")
            import json
            cfg = json.loads(row["config_json"])
            spec = StrategySpec.from_config(
                cfg, description=cfg.get("description", ""),
                hypothesis=cfg.get("hypothesis", ""))
        else:
            spec = strategy_library().get(strategy_key)
            if spec is None:
                raise ValueError(f"unknown strategy: {strategy_key}")
        cost = cost_for(ds["asset_class"], frame)
        split = chronological_split(len(frame), purge=5)
        # A pre-specified run on a fresh dataset is one trial. Once other
        # strategies have already been evaluated on this dataset, those trials
        # count: reporting n_trials=1 would ignore the search that preceded
        # this run. The unused strategy menu is not itself a completed search.
        prior = self.experiments.distinct_strategy_keys(dataset_id)
        n_trials = max(1, len(prior | {strategy_key}))
        return self.discovery.run_experiment(
            spec=spec, frame=frame, dataset_id=dataset_id, cost=cost,
            symbol=ds["symbol"], asset_class=ds["asset_class"], split=split,
            walk_forward=True, n_trials=n_trials, starting_equity=100_000.0,
            notes="single experiment", data_provider=ds.get("provider"),
            dataset_hash=ds.get("normalized_hash"),
        )

    def invalidate_experiment(self, run_id: str, reason: str) -> dict:
        self.experiments.invalidate(run_id, reason)
        return {"run_id": run_id, "status": "invalidated", "reason": reason}

    def search_history(self) -> list[dict]:
        return self.experiments.search_history()

    # -- pattern discovery ----------------------------------------------
    def discover_patterns(self, *, dataset_id: int, horizon: int = 5,
                          quantile: float = 0.8) -> dict:
        frame = self.data.load_frame(dataset_id)
        if frame.empty:
            raise ValueError("dataset has no bars")
        singles = discover_single_features(frame, horizon=horizon, quantile=quantile)
        combos = discover_combinations(frame, horizon=horizon, quantile=quantile)
        return {
            "single_features": [s.to_dict() for s in singles],
            "combinations": [c.to_dict() for c in combos],
            "comparison": compare_single_vs_combo(singles, combos),
        }

    # -- paper -----------------------------------------------------------
    def run_paper(self, *, dataset_id: int, strategy_key: str) -> dict:
        ds = self.data.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"dataset {dataset_id} not found")
        frame = self.data.load_frame(dataset_id)
        spec = strategy_library().get(strategy_key)
        if spec is None:
            raise ValueError(f"unknown strategy: {strategy_key}")
        cost = cost_for(ds["asset_class"], frame)
        mult = point_value(ds["symbol"]) if ds["asset_class"] == "futures" else 1.0
        result = self.paper.run(spec=spec, frame=frame, symbol=ds["symbol"],
                                cost=cost, dataset_id=dataset_id, multiplier=mult)
        return result.to_dict()

    def run_forward_observation(self, *, dataset_id: int, strategy_key: str) -> dict:
        """Forward paper observation over a feed — distinct from replay."""
        ds = self.data.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"dataset {dataset_id} not found")
        frame = self.data.load_frame(dataset_id)
        spec = strategy_library().get(strategy_key)
        if spec is None:
            raise ValueError(f"unknown strategy: {strategy_key}")
        cost = cost_for(ds["asset_class"], frame)
        feed = frame.to_dict("records")
        obs = self.forward.observe(spec=spec, symbol=ds["symbol"], feed=feed,
                                   cost=cost, feed_name=f"dataset:{dataset_id}")
        return obs.to_dict()

    def forward_observations(self) -> dict:
        return {"observations": self.forward.list_observations()}

    def exposure(self) -> dict:
        details = []
        for r in self.paper.list_runs(limit=50):
            d = self.paper.run_detail(r["run_id"])
            if d:
                details.append(d)
        return portfolio_exposure(details)

    # -- screener (declarative criteria) ---------------------------------
    def screen(self, *, preset: str | None = None, criteria: list[dict] | None = None,
               symbols: list[str] | None = None, dataset_ids: list[int] | None = None,
               record: bool = True, notes: str = "") -> dict:
        """Screen the loaded datasets and optionally record the screen.

        ``preset`` names a built-in universe (see ``pal.scanner.PRESETS``);
        ``criteria`` overrides it with explicit rules. ``symbols`` restricts the
        screen to named symbols; ``dataset_ids`` restricts it to specific
        datasets. The report is always honest about criteria it could not
        evaluate (see ``pal.scanner``). This is the declarative screener, kept
        separate from ``scan_market`` (the ranking scanner).
        """
        if criteria:
            rules = [Criterion.from_dict(d) for d in criteria]
        elif preset:
            rules = criteria_for_preset(preset)
        else:
            raise ValueError("screen needs a preset or explicit criteria")

        want = {s.upper() for s in symbols} if symbols else None
        wanted_ids = set(dataset_ids) if dataset_ids else None

        items: list[tuple[dict, object]] = []
        used_ids: list[int] = []
        for ds in self.data.list_datasets():
            sym = (ds.get("symbol") or "").upper()
            if want is not None and sym not in want:
                continue
            if wanted_ids is not None and ds["id"] not in wanted_ids:
                continue
            items.append((ds, self.data.load_frame(ds["id"])))
            used_ids.append(ds["id"])

        report = scan(items, rules)
        report["preset"] = preset
        report["screened_datasets"] = used_ids
        if record:
            report["scan_id"] = self.screens.record(
                report=report, preset=preset, dataset_ids=used_ids, notes=notes)
        return report

    def screen_history(self, limit: int = 25) -> dict:
        return {"scans": self.screens.recent(limit=limit),
                "presets": sorted(PRESETS.keys())}

    # -- ranking ---------------------------------------------------------
    def ranking(self, *, limit: int = 25) -> dict:
        exps = self.experiments.list(limit=1000)
        runs = self.paper.list_runs(limit=1000)
        paper_returns = {}
        for r in runs:
            start = r["starting_equity"] or 1
            paper_returns[r["strategy_key"]] = (r["last_equity"] - start) / start
        ranked = rank_experiments(exps, paper_by_strategy=paper_returns)
        return {
            "ranked": [r.to_dict() for r in ranked[:limit]],
            "validated": [r.to_dict() for r in validated(ranked)[:limit]],
        }

    def rank_setups(self, scan, *, catalysts=None, ldms_by_symbol=None,
                    config=None) -> dict:
        """Rank a scanner payload with catalyst events and LDMS components.

        ``scan`` is a scanner ``ScanResult`` or the dict from its
        ``to_dict()``. This does not place orders. Strategy ranking stays on
        :meth:`ranking`.
        """
        from pal.ranking.setups import rank_scan

        ranked, skipped = rank_scan(
            scan, catalysts=catalysts, ldms_by_symbol=ldms_by_symbol, config=config)
        return {
            "live_trading": False,
            "note": "Setup ranks are research scores. They do not place orders.",
            "skipped": skipped,
            "ranked": [row.to_dict() for row in ranked],
        }

    # -- LDMS ------------------------------------------------------------
    def ldms(self, *, dataset_id: int | None = None) -> dict:
        from pal.ldms.service import LDMSResearch
        return LDMSResearch(self.db).dashboard(dataset_id=dataset_id)

    def ldms_glossary(self) -> dict:
        from pal.ldms.glossary import glossary
        return glossary()

    def ldms_journal_signals(self, *, dataset_id: int,
                             families: list[str] | None = None) -> dict:
        """Record every LDMS setup (taken and skipped) for a dataset."""
        from pal.ldms.service import LDMSResearch
        return LDMSResearch(self.db).journal_signals(dataset_id=dataset_id,
                                                     families=families)

    def ldms_journal_list(self, *, limit: int = 100,
                          strategy_key: str | None = None) -> dict:
        from pal.ldms.journal import list_signals, summary
        return {"signals": list_signals(self.db, limit=limit,
                                        strategy_key=strategy_key),
                "summary": summary(self.db)}

    def ldms_paper_trade(self, *, dataset_id: int, strategy_key: str,
                         starting_equity: float = 100_000.0) -> dict:
        """Paper-trade one LDMS variant through the simulated execution engine.

        Simulation only. No brokerage connection, no live order routing.
        """
        from pal.ldms.strategies import ldms_library
        from pal.paper.simulator import PaperExecution, PaperTrader

        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"error": f"dataset {dataset_id} not found or empty"}
        ds = self.data.get_dataset(dataset_id)
        cls = (ds.get("asset_class") if ds else "equity") or "equity"
        spec = ldms_library(asset_class=cls).get(strategy_key)
        if spec is None:
            return {"error": f"unknown LDMS strategy_key: {strategy_key}"}
        mult = point_value(ds["symbol"]) if cls == "futures" else 1.0
        cost = cost_for(cls, frame)
        execution = PaperExecution.from_cost(cost,
                                             starting_equity=starting_equity,
                                             multiplier=mult)
        result = PaperTrader(self.db).run(
            spec=spec, frame=frame, symbol=(ds.get("symbol") if ds else "") or "",
            cost=cost, execution=execution, dataset_id=dataset_id,
            multiplier=mult)
        return {"live_trading": False, "simulated": True,
                "strategy_key": strategy_key, **result.to_dict()}

    def ldms_run_campaign(self, *, dataset_id: int, asset_class: str | None = None,
                          families: list[str] | None = None,
                          include_ablations: bool = False,
                          notes: str = "") -> dict:
        """Run the LDMS variants through the existing discovery engine.

        Reuses ``DiscoveryEngine.run_campaign`` unchanged, so LDMS experiments
        get the same chronological split, walk-forward folds, deflated Sharpe,
        robustness battery and immutable persistence as every other strategy.
        """
        from pal.ldms.strategies import ablation_variants, ldms_library

        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"error": f"dataset {dataset_id} not found or empty"}
        ds = self.data.get_dataset(dataset_id)
        cls = asset_class or (ds.get("asset_class") if ds else "equity") or "equity"
        fams = families or ["ldms_sweep_reversal", "ldms_continuation",
                            "ldms_compression_expansion"]
        pool = ldms_library(asset_class=cls)
        candidates = [s for s in pool.values() if s.family in fams]
        if include_ablations:
            candidates += [s for s in ablation_variants(asset_class=cls)
                           if s.family in fams]
        out = self.discovery.run_campaign(
            frame=frame, dataset_id=dataset_id, cost=cost_for(cls, frame),
            symbol=(ds.get("symbol") if ds else "") or "", asset_class=cls,
            candidates=candidates, notes=notes or "ldms campaign",
            data_provider=(ds.get("source") if ds else None),
        )
        out["families"] = fams
        out["asset_class"] = cls
        return out

