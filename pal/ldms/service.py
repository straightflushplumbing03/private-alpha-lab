"""LDMS research service.

Assembles the LDMS view for the dashboard and the CLI: the registered variants,
the current market environment and selection, the live liquidity / FVG / order
block map for a dataset, a setup score for the latest bar, and the recorded
backtest, out-of-sample, walk-forward, paper-trading and risk results.

Everything is sourced from real stored records or real detectors. Where data is
missing the payload says so rather than showing a fabricated figure.
"""
from __future__ import annotations

import pandas as pd

from pal.data.service import MarketDataService
from pal.db import Database
from pal.experiments.store import ExperimentStore
from pal.ldms import concepts as C
from pal.ldms.glossary import glossary
from pal.ldms.selection import select_for_frame
from pal.ldms.scoring import score_setup
from pal.ranking import evidence_level
from pal.strategies.library import by_family_prefix

LDMS_FAMILIES = {
    "ldms_sweep_reversal": "Strategy A — liquidity sweep reversal",
    "ldms_continuation": "Strategy B — liquidity continuation",
    "ldms_compression_expansion": "Strategy C — liquidity compression and expansion",
}


class LDMSResearch:
    def __init__(self, db: Database):
        self.db = db
        self.experiments = ExperimentStore(db)
        self.data = MarketDataService(db)

    # -- strategy inventory ---------------------------------------------
    def variants(self) -> dict:
        lib = {}
        for fam in LDMS_FAMILIES:
            lib.update(by_family_prefix(fam))
        rows = []
        for key, spec in lib.items():
            rows.append({
                "key": key, "family": spec.family, "direction": spec.direction,
                "asset_class": spec.asset_class, "entry_model": self._entry_model(key),
                "stop_feature": spec.stop_feature,
                "target_feature": spec.target_feature,
                "min_reward_risk": spec.min_reward_risk,
                "description": spec.description, "hypothesis": spec.hypothesis,
            })
        return {"count": len(rows), "families": LDMS_FAMILIES, "variants": rows}

    @staticmethod
    def _entry_model(key: str) -> str:
        if "confluence" in key:
            return "fvg+ob"
        if key.endswith("_ob") or "_ob_" in key:
            return "order_block"
        return "fvg"

    # -- experiment results ----------------------------------------------
    def experiments_summary(self, *, limit: int = 200) -> dict:
        rows = self.experiments.list(limit=limit)
        ldms = [e for e in rows if str(e.get("strategy_key", "")).startswith("ldms_")]
        by_status: dict[str, int] = {}
        evidence: dict[str, int] = {}
        oos_positive = 0
        wf_positive = 0
        for e in ldms:
            by_status[e["status"]] = by_status.get(e["status"], 0) + 1
            evidence[evidence_level(e)] = evidence.get(evidence_level(e), 0) + 1
            if (e.get("oos_metrics") or {}).get("expectancy", 0) > 0:
                oos_positive += 1
            folds = e.get("fold_metrics") or []
            if folds and all(f.get("test_expectancy", 0) > 0 for f in folds):
                wf_positive += 1
        return {
            "total": len(ldms),
            "by_status": by_status,
            "evidence_levels": evidence,
            "out_of_sample_positive": oos_positive,
            "walk_forward_consistent": wf_positive,
            "recent": [{
                "run_id": e["run_id"], "strategy_key": e["strategy_key"],
                "status": e["status"],
                "in_sample_expectancy": round((e.get("metrics") or {}).get("expectancy", 0), 4),
                "oos_expectancy": round((e.get("oos_metrics") or {}).get("expectancy", 0), 4),
                "oos_trades": (e.get("oos_metrics") or {}).get("trades", 0),
                "evidence": evidence_level(e),
                "robustness": ((e.get("validation") or {}).get("robustness") or {}).get("verdict"),
            } for e in ldms[:25]],
            "note": ("Historical backtest, out-of-sample and walk-forward results are "
                     "kept separate. A positive in-sample number is not evidence of "
                     "an edge; only out-of-sample support with no disqualifying flag "
                     "is treated as surviving."),
        }

    def paper_summary(self, *, limit: int = 50) -> dict:
        runs = self.db.query(
            "SELECT run_id, strategy_key, starting_equity, status, updated_at "
            "FROM paper_runs ORDER BY id DESC LIMIT ?", (limit,))
        ldms_runs = [dict(r) for r in runs if str(r["strategy_key"]).startswith("ldms_")]
        return {"runs": ldms_runs, "count": len(ldms_runs),
                "note": ("Paper runs replay recorded bars. No real order is placed.")}

    # -- live map for a dataset ------------------------------------------
    def live_map(self, dataset_id: int, *, tail: int = 400) -> dict:
        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"available": False,
                    "reason": f"dataset {dataset_id} not found or empty"}
        f = frame.tail(tail).reset_index(drop=True)
        levels = C.liquidity_levels(f)
        fvgs = [g.to_dict() for g in C.detect_fvg(f)]
        obs = [b.to_dict() for b in C.detect_order_blocks(f)]
        sweeps = C.detect_sweeps(f)
        ms = C.market_structure(f)
        last = f.iloc[-1]
        recent_levels = [l for l in levels if l["known_at_index"] >= len(f) - 5][-12:]
        active_fvgs = [g for g in fvgs if not g["filled"]][-8:]
        active_obs = [b for b in obs if not b["invalidated"]][-8:]
        return {
            "available": True,
            "dataset_id": dataset_id,
            "as_of": str(last["ts"]),
            "bars_used": len(f),
            "last_close": float(last["close"]),
            "liquidity_levels": recent_levels,
            "liquidity_level_count": len(levels),
            "active_fvgs": active_fvgs,
            "active_order_blocks": active_obs,
            "recent_sweeps": sweeps.tail(8).to_dict("records") if not sweeps.empty else [],
            "recent_structure": ms.tail(8).to_dict("records") if not ms.empty else [],
            "note": ("Levels are read from the most recent bars of the stored dataset. "
                     "This is historical data, not a live feed."),
        }

    def environment_and_selection(self, dataset_id: int) -> dict:
        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"available": False, "reason": "dataset not found or empty"}
        f = frame.reset_index(drop=True)
        sel = select_for_frame(f)
        return {"available": True, "dataset_id": dataset_id, **sel}

    def setup_score(self, dataset_id: int, *, catalysts=None) -> dict:
        """Score the most recent bar's setup from measurable inputs.

        ``catalysts`` is a sequence of :class:`pal.contracts.CatalystEvent`.
        ``None`` leaves ``verified_catalyst`` missing. A sequence is a real
        observation: the component is awarded only for a verified,
        non-promotional event that was usable at the last bar.
        """
        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"available": False, "reason": "dataset not found or empty"}
        f = frame.reset_index(drop=True)
        from pal.ldms.mtf import htf_trend_flags
        up, down = htf_trend_flags(f)
        i = len(f) - 1
        last = f.iloc[i]
        sweeps = C.detect_sweeps(f)
        sweep_quality = None
        if not sweeps.empty:
            recent = sweeps[sweeps["index"] >= i - 12]
            if not recent.empty:
                a = float(C.atr(f).iloc[i])
                depth = float(recent["depth"].abs().max())
                sweep_quality = min(1.0, depth / (a / float(last["close"]))) if a else 0.0
        ms = C.market_structure(f)
        disp = C.displacement(f)
        has_disp = bool(disp[0].iloc[i] or disp[1].iloc[i]
                        or disp[0].iloc[max(0, i - 12):i].max()
                        or disp[1].iloc[max(0, i - 12):i].max())
        fvgs = C.detect_fvg(f)
        obs = C.detect_order_blocks(f)
        conf = None
        if fvgs and obs:
            conf = any((not g.filled) and (not b.invalidated)
                       and not (g.upper < b.lower or b.upper < g.lower)
                       for g in fvgs for b in obs)
        rvol = None
        if "volume" in f.columns:
            v = f["volume"].astype(float)
            avg = v.rolling(20, min_periods=1).mean().iloc[i]
            rvol = float(v.iloc[i] / avg) if avg else None
        rs = None
        if "benchmark_close" in f.columns:
            own = f["close"].pct_change(10).iloc[i]
            bench = pd.to_numeric(f["benchmark_close"], errors="coerce").pct_change(10).iloc[i]
            if pd.notna(own) and pd.notna(bench):
                rs = float(own - bench)
        vwap_conf = None
        if "vwap" in f.columns and pd.notna(last.get("vwap")):
            vwap_conf = bool(float(last["close"]) > float(last["vwap"]))
        meta = self.data.get_dataset(dataset_id)
        symbol = None if meta is None else meta.get("symbol")
        as_of = str(last["ts"]) if "ts" in getattr(last, "index", ()) else None
        from pal.ranking.setups import catalyst_inputs
        catalyst_flag, catalyst_ids = catalyst_inputs(
            catalysts, symbol=None if symbol is None else str(symbol), as_of=as_of)
        score = score_setup(
            htf_aligned=bool(up.iloc[i]) if up is not None else None,
            sweep_quality=sweep_quality,
            displacement_structure=has_disp,
            fvg_ob_confluence=conf,
            vwap_confirmed=vwap_conf,
            relative_volume=rvol,
            relative_strength=rs,
            catalyst_verified=catalyst_flag,
        )
        return {"available": True, "dataset_id": dataset_id, **score.to_dict(),
                "inputs": {"sweep_quality": sweep_quality, "displacement": has_disp,
                           "fvg_ob_confluence": conf, "relative_volume": rvol,
                           "relative_strength": rs, "vwap_confirmed": vwap_conf,
                           "catalyst_verified": catalyst_flag,
                           "catalyst_event_ids": catalyst_ids}}

    # -- risk ------------------------------------------------------------
    def risk_view(self) -> dict:
        from pal.ldms.risk import RiskLimits
        return {"limits": RiskLimits().to_dict(),
                "live_trading": False,
                "note": ("Simulated limits only. No averaging down, no widening "
                         "stops, no live order routing.")}

    def journal_summary(self) -> dict:
        from pal.ldms.journal import summary
        return summary(self.db)

    def journal_signals(self, *, dataset_id: int, families: list[str] | None = None
                        ) -> dict:
        """Journal every LDMS setup for a dataset (taken and skipped)."""
        from pal.ldms.journal import journal_from_strategy
        from pal.ldms.strategies import ldms_library
        from pal.features import compute

        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"error": f"dataset {dataset_id} not found or empty"}
        ds = self.data.get_dataset(dataset_id) or {}
        cls = ds.get("asset_class", "equity") or "equity"
        fams = families or list(LDMS_FAMILIES)
        pool = ldms_library(asset_class=cls)
        env = self.environment_and_selection(dataset_id)
        score = self.setup_score(dataset_id)
        out = []
        for spec in pool.values():
            if spec.family not in fams:
                continue
            feats = compute(frame, spec.required_features)
            out.append(journal_from_strategy(
                self.db, dataset_id=dataset_id, symbol=ds.get("symbol", ""),
                spec=spec, frame=frame, feats=feats,
                environment=env.get("environment") if env.get("available") else None,
                score=score.get("total") if score.get("available") else None,
                classification=score.get("classification") if score.get("available") else None))
        return {"dataset_id": dataset_id, "strategies": out,
                "recorded": sum(o["recorded"] for o in out),
                "taken": sum(o["taken"] for o in out),
                "skipped": sum(o["skipped"] for o in out)}

    def dashboard(self, *, dataset_id: int | None = None) -> dict:
        out = {
            "status": {"live_trading": False, "mode": "research + paper only"},
            "variants": self.variants(),
            "experiments": self.experiments_summary(),
            "paper": self.paper_summary(),
            "risk": self.risk_view(),
            "journal": self.journal_summary(),
            "glossary": glossary(),
        }
        if dataset_id is not None:
            out["live_map"] = self.live_map(dataset_id)
            out["environment"] = self.environment_and_selection(dataset_id)
            out["score"] = self.setup_score(dataset_id)
        else:
            out["live_map"] = {"available": False, "reason": "no dataset selected"}
            out["environment"] = {"available": False, "reason": "no dataset selected"}
            out["score"] = {"available": False, "reason": "no dataset selected"}
        return out
