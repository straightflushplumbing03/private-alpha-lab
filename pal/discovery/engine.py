"""Strategy discovery engine.

Two responsibilities:

* **Candidate generation** — expand the predefined hypotheses plus configurable
  feature/threshold combinations into concrete :class:`StrategySpec` objects.
  This is deliberately a bounded, declared search space, not an unbounded
  parameter sweep that grinds until something looks good.
* **Experiment execution** — for each candidate, run the backtest on a
  chronological train/validation/test split, run walk-forward folds, apply
  multiple-testing corrections and persist the whole record.

Nothing is deleted. A candidate that fails is stored with its failing metrics.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass

import pandas as pd

from pal.backtest.costs import CostModel
from pal.backtest.engine import run_backtest
from pal.backtest.validation import (
    chronological_split,
    deflated_sharpe_ratio,
    slice_frame,
    walk_forward_folds,
)
from pal.experiments.store import ExperimentStore
from pal.features import compute as compute_features
from pal.features import registry as feature_registry
from pal.strategies.library import library as strategy_library
from pal.strategies.registry import StrategyRegistry
from pal.strategies.spec import Condition, StrategySpec

CODE_VERSION = "0.1.0"


@dataclass
class CandidateConfig:
    features: tuple[str, ...]
    threshold_quantile: float
    direction: int
    stop_loss_pct: float
    take_profit_pct: float
    max_hold_bars: int


def generate_combination_candidates(frame: pd.DataFrame, *, direction: int = 1,
                                    quantile: float = 0.8,
                                    feature_sets: list[tuple[str, ...]] | None = None,
                                    stop_loss_pct: float = 0.05,
                                    take_profit_pct: float = 0.10,
                                    max_hold_bars: int = 60,
                                    limit: int = 40) -> list[StrategySpec]:
    """Build candidate strategies from thresholded feature combinations.

    Thresholds are data-derived quantiles of each feature (so the candidate set
    is reproducible from the dataset), and every generated candidate is labelled
    with its configurable parameters so the search is auditable.
    """
    feature_sets = feature_sets or [
        ("rel_volume", "opening_range_breakout"),
        ("rel_volume", "vwap_deviation"),
        ("volume_absorption", "momentum_5"),
        ("volume_exhaustion", "failed_breakout"),
        ("rsi_14", "regime_vol"),
        ("momentum_20", "regime_trend"),
        ("liquidity_20", "vwap_deviation"),
        ("rel_volume", "momentum_5"),
    ]
    specs: list[StrategySpec] = []
    for fs in feature_sets:
        conds: list[Condition] = []
        ok = True
        for name in fs:
            spec = feature_registry().get(name)
            if spec is None:
                ok = False
                break
            try:
                series = spec.fn(frame)
            except Exception:
                ok = False
                break
            if series is None or series.notna().sum() < 30:
                ok = False
                break
            if series.dtype == bool:
                conds.append(Condition(name, "==", 1))
            else:
                thresh = float(series.dropna().quantile(quantile))
                conds.append(Condition(name, ">=", round(thresh, 6)))
        if not ok or not conds:
            continue
        key = "combo_" + "_".join(fs) + f"_q{int(quantile * 100)}_{'L' if direction > 0 else 'S'}"
        specs.append(StrategySpec(
            key=key, direction=direction, entry=conds,
            exit=[Condition(conds[0].feature, "<=", conds[0].value)],
            stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct,
            max_hold_bars=max_hold_bars,
            description=f"Generated combination: {', '.join(fs)}",
            hypothesis=f"Combination of {fs} separates forward returns.",
        ))
        if len(specs) >= limit:
            break
    return specs


class DiscoveryEngine:
    def __init__(self, db, *, store: ExperimentStore | None = None,
                 registry: StrategyRegistry | None = None):
        self.db = db
        self.store = store or ExperimentStore(db)
        self.registry = registry or StrategyRegistry(db)

    def run_campaign(self, *, frame: pd.DataFrame, dataset_id: int | None,
                     cost: CostModel, symbol: str = "", asset_class: str = "equity",
                     candidates: list[StrategySpec] | None = None,
                     train: float = 0.6, validation: float = 0.2,
                     walk_forward: bool = True, horizon: int = 5,
                     starting_equity: float = 100_000.0,
                     notes: str = "") -> dict:
        candidates = candidates or list(strategy_library().values())
        n_trials = len(candidates)
        split = chronological_split(len(frame), train=train, validation=validation)

        results = []
        for spec in candidates:
            res = self.run_experiment(
                spec=spec, frame=frame, dataset_id=dataset_id, cost=cost,
                symbol=symbol, asset_class=asset_class, split=split,
                walk_forward=walk_forward, n_trials=n_trials,
                starting_equity=starting_equity, notes=notes,
            )
            results.append(res)
        return {
            "n_candidates": n_trials,
            "dataset_id": dataset_id,
            "symbol": symbol,
            "results": results,
        }

    def run_experiment(self, *, spec: StrategySpec, frame: pd.DataFrame,
                       dataset_id: int | None, cost: CostModel, symbol: str,
                       asset_class: str, split, walk_forward: bool,
                       n_trials: int, starting_equity: float,
                       notes: str = "") -> dict:
        sv_id, sv_version = self.registry.register(spec)
        feats = compute_features(frame, spec.required_features)

        train_df = slice_frame(frame, split.train)
        train_f = feats.iloc[split.train[0]:split.train[1]].reset_index(drop=True)
        val_df = slice_frame(frame, split.validation)
        val_f = feats.iloc[split.validation[0]:split.validation[1]].reset_index(drop=True)
        test_df = slice_frame(frame, split.test)
        test_f = feats.iloc[split.test[0]:split.test[1]].reset_index(drop=True)

        in_sample = run_backtest(train_df, train_f, spec, cost, symbol=symbol,
                                 starting_equity=starting_equity, segment="train")
        validation_res = run_backtest(val_df, val_f, spec, cost, symbol=symbol,
                                      starting_equity=starting_equity, segment="validation")
        oos = run_backtest(test_df, test_f, spec, cost, symbol=symbol,
                           starting_equity=starting_equity, segment="test")

        folds = []
        if walk_forward:
            window = max(200, len(frame) // 6)
            for k, (tr, te) in enumerate(walk_forward_folds(
                    len(frame), train_size=window, test_size=max(50, window // 3))):
                tr_df = slice_frame(frame, tr)
                tr_f = feats.iloc[tr[0]:tr[1]].reset_index(drop=True)
                te_df = slice_frame(frame, te)
                te_f = feats.iloc[te[0]:te[1]].reset_index(drop=True)
                r_tr = run_backtest(tr_df, tr_f, spec, cost, symbol=symbol,
                                    starting_equity=starting_equity, segment="wf_train")
                r_te = run_backtest(te_df, te_f, spec, cost, symbol=symbol,
                                    starting_equity=starting_equity, segment="wf_test")
                folds.append({
                    "fold": k,
                    "train_range": list(tr), "test_range": list(te),
                    "train_trades": r_tr.metrics.trades,
                    "train_expectancy": r_tr.metrics.expectancy,
                    "test_trades": r_te.metrics.trades,
                    "test_expectancy": r_te.metrics.expectancy,
                    "test_profit_factor": r_te.metrics.profit_factor,
                })

        m = in_sample.metrics
        oos_m = oos.metrics
        deflated = {
            "n_trials": n_trials,
            "dsr": round(deflated_sharpe_ratio(
                sharpe=m.sharpe, n_obs=max(3, m.trades), n_trials=n_trials), 6),
            "bonferroni_p": round(min(1.0, m.p_value * max(1, n_trials)), 6),
        }
        consistency = _oos_consistency(folds, m, oos_m)
        deflated["oos_consistency"] = consistency

        status = "completed"
        if m.trades == 0:
            status = "no_trades"
        elif oos_m.trades == 0:
            status = "no_oos_trades"

        run_id = self.store.create(
            strategy_key=spec.key, strategy_version=sv_version, dataset_id=dataset_id,
            params={"config": spec.config(), "hypothesis": spec.hypothesis,
                    "asset_class": asset_class, "symbol": symbol},
            split=split.to_dict(), costs=cost.to_dict(),
            metrics=m.to_dict(), oos_metrics=oos_m.to_dict(),
            fold_metrics=folds, deflated=deflated, status=status,
            notes=notes, code_version=CODE_VERSION,
        )
        all_trades = (in_sample.trade_dicts() + validation_res.trade_dicts()
                      + oos.trade_dicts())
        self.store.save_trades(run_id, all_trades)

        return {
            "run_id": run_id,
            "strategy_key": spec.key,
            "strategy_version": sv_version,
            "strategy_row_id": sv_id,
            "status": status,
            "in_sample": m.to_dict(),
            "out_of_sample": oos_m.to_dict(),
            "validation": validation_res.metrics.to_dict(),
            "folds": folds,
            "deflated": deflated,
            "config": spec.config(),
            "hypothesis": spec.hypothesis,
        }


def _oos_consistency(folds: list[dict], in_sample, oos_m) -> dict:
    """Agreement between in-sample and out-of-sample behaviour."""
    if not folds:
        sign_match = (in_sample.expectancy > 0) == (oos_m.expectancy > 0)
        return {"folds": 0, "sign_match": bool(sign_match),
                "positive_oos_folds": 0, "fraction_positive_oos": 0.0}
    positive = sum(1 for f in folds if f["test_expectancy"] > 0)
    return {
        "folds": len(folds),
        "positive_oos_folds": positive,
        "fraction_positive_oos": round(positive / len(folds), 4),
        "sign_match": (in_sample.expectancy > 0) == (oos_m.expectancy > 0),
    }
