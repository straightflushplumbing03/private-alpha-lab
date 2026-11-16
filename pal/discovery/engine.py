"""Strategy discovery engine.

Two responsibilities:

* **Candidate generation** — expand the predefined hypotheses plus configurable
  feature/threshold combinations into concrete :class:`StrategySpec` objects.
  This is deliberately a bounded, declared search space, not an unbounded
  parameter sweep that grinds until something looks good.
* **Experiment execution** — for each candidate, run the backtest on a
  chronological train/validation/test split with a locked final holdout, run
  walk-forward folds with an embargo, apply multiple-testing corrections, run a
  parameter-sensitivity check and persist the whole record.

Nothing is deleted. A candidate that fails is stored with its failing metrics.
The final holdout is never used to select, tune or reject a candidate; it is
evaluated once, for the record, and its result is reported separately.
"""
from __future__ import annotations

import dataclasses
import math

import pandas as pd

from pal.backtest.costs import CostModel
from pal.data.float_pit import float_backtest_warning
from pal.backtest.engine import run_backtest
from pal.backtest.regimes import regime_breakdown
from pal.backtest.robustness import classify_robustness, run_perturbations
from pal.backtest.validation import (
    chronological_split,
    deflated_sharpe_ratio,
    sensitivity_report,
    slice_frame,
    walk_forward_folds,
)
from pal.data.futures import contract_for, point_value
from pal.experiments.store import ExperimentStore
from pal.features import compute as compute_features
from pal.features import registry as feature_registry
from pal.strategies.library import library as strategy_library
from pal.strategies.registry import StrategyRegistry
from pal.discovery.thresholds import entry_condition, exit_condition
from pal.strategies.spec import StrategySpec
from pal.version import SOFTWARE_VERSION


def training_frame(frame: pd.DataFrame, *, purge: int = 5, train: float = 0.5,
                   validation: float = 0.2, test: float = 0.15,
                   holdout: float = 0.15) -> pd.DataFrame:
    """Rows whose quantiles may be used to build candidates.

    Test and holdout rows are excluded. Thresholds fit on them would leak the
    evaluation sample into the strategy definition.
    """
    split = chronological_split(
        len(frame), train=train, validation=validation, test=test,
        holdout=holdout, purge=purge)
    return slice_frame(frame, split.train)


def generate_combination_candidates(frame: pd.DataFrame, *, direction: int = 1,
                                    quantile: float = 0.8,
                                    feature_sets: list[tuple[str, ...]] | None = None,
                                    stop_loss_pct: float = 0.05,
                                    take_profit_pct: float = 0.10,
                                    max_hold_bars: int = 60,
                                    limit: int = 40) -> list[StrategySpec]:
    """Build candidate strategies from thresholded feature combinations.

    Thresholds are data-derived quantiles of each feature on the frame that is
    passed in. Pass :func:`training_frame` so test and holdout rows are not
    part of the threshold. Binary flags use ``== 1`` rather than a quantile
    that is vacuous when the flag is usually zero. Every generated candidate
    is labelled with its parameters so the search is auditable.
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
        ("vwap_reclaim", "regime_trend"),
        ("vwap_rejection", "regime_trend"),
        ("volatility_contraction", "opening_range_breakout"),
        ("liquidity_sweep", "regime_vol"),
        ("float_rotation", "vwap_deviation"),
        ("relative_strength", "regime_trend"),
    ]
    specs: list[StrategySpec] = []
    for fs in feature_sets:
        conds: list[Condition] = []
        first_series = None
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
            cond = entry_condition(name, series, quantile) if series is not None else None
            if cond is None:
                ok = False
                break
            if first_series is None:
                first_series = series
            conds.append(cond)
        if not ok or not conds or first_series is None:
            continue
        exit_cond = exit_condition(conds[0], first_series)
        exits = [exit_cond] if exit_cond is not None else []
        key = "combo_" + "_".join(fs) + f"_q{int(quantile * 100)}_{'L' if direction > 0 else 'S'}"
        specs.append(StrategySpec(
            key=key, direction=direction, entry=conds,
            exit=exits,
            stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct,
            max_hold_bars=max_hold_bars,
            description=f"Generated combination: {', '.join(fs)}",
            hypothesis=f"Combination of {fs} separates forward returns.",
            family="generated_combination",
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
                     train: float = 0.5, validation: float = 0.2,
                     test: float = 0.15, holdout: float = 0.15,
                     purge: int = 5, walk_forward: bool = True,
                     starting_equity: float = 100_000.0,
                     sensitivity: bool = True, notes: str = "",
                     data_provider: str | None = None,
                     dataset_hash: str | None = None,
                     robustness: bool = True) -> dict:
        candidates = candidates or list(strategy_library().values())
        n_trials = len(candidates)
        split = chronological_split(len(frame), train=train, validation=validation,
                                    test=test, holdout=holdout, purge=purge)

        results = []
        for spec in candidates:
            try:
                res = self.run_experiment(
                    spec=spec, frame=frame, dataset_id=dataset_id, cost=cost,
                    symbol=symbol, asset_class=asset_class, split=split,
                    walk_forward=walk_forward, n_trials=n_trials,
                    starting_equity=starting_equity, notes=notes,
                    sensitivity=sensitivity, data_provider=data_provider,
                    dataset_hash=dataset_hash, robustness=robustness,
                )
            except Exception as exc:  # a failing candidate is recorded, not lost
                res = self._record_failure(
                    spec=spec, dataset_id=dataset_id, cost=cost, split=split,
                    symbol=symbol, asset_class=asset_class, error=exc,
                    n_trials=n_trials, notes=notes, data_provider=data_provider,
                    dataset_hash=dataset_hash)
            results.append(res)
        return {
            "n_candidates": n_trials,
            "dataset_id": dataset_id,
            "symbol": symbol,
            "results": results,
        }

    def _record_failure(self, *, spec, dataset_id, cost, split, symbol, asset_class,
                        error, n_trials, notes, data_provider, dataset_hash) -> dict:
        sv_id, sv_version = self.registry.register(spec)
        run_id = self.store.create(
            strategy_key=spec.key, strategy_version=sv_version, dataset_id=dataset_id,
            params={"config": spec.config(), "hypothesis": spec.hypothesis,
                    "asset_class": asset_class, "symbol": symbol},
            split=split.to_dict(), costs=cost.to_dict(),
            metrics={}, oos_metrics=None, fold_metrics=[], deflated={"n_trials": n_trials},
            status="failed", termination_reason=str(error), notes=notes,
            code_version=SOFTWARE_VERSION, data_provider=data_provider,
            dataset_hash=dataset_hash,
        )
        return {"run_id": run_id, "strategy_key": spec.key, "status": "failed",
                "error": str(error)}

    def run_experiment(self, *, spec: StrategySpec, frame: pd.DataFrame,
                       dataset_id: int | None, cost: CostModel, symbol: str,
                       asset_class: str, split, walk_forward: bool,
                       n_trials: int, starting_equity: float,
                       notes: str = "", sensitivity: bool = True,
                       data_provider: str | None = None,
                       dataset_hash: str | None = None,
                       robustness: bool = True) -> dict:
        sv_id, sv_version = self.registry.register(spec)
        float_warning = float_backtest_warning(frame, spec.required_features)
        if float_warning and float_warning not in (notes or ""):
            notes = f"{notes} | {float_warning}" if notes else float_warning
        feats = compute_features(frame, spec.required_features)
        # Futures P&L is in points; the contract multiplier converts it to
        # currency. Equities use 1.0.
        mult = point_value(symbol) if asset_class == "futures" else 1.0

        def bt(df, f, sp, segment):
            return run_backtest(df, f, sp, cost, symbol=symbol,
                                starting_equity=starting_equity, segment=segment,
                                multiplier=mult)

        def seg(rng):
            df = slice_frame(frame, rng)
            f = feats.iloc[rng[0]:rng[1]].reset_index(drop=True)
            return df, f

        train_df, train_f = seg(split.train)
        val_df, val_f = seg(split.validation)
        test_df, test_f = seg(split.test)

        in_sample = bt(train_df, train_f, spec, "train")
        validation_res = bt(val_df, val_f, spec, "validation")
        oos = bt(test_df, test_f, spec, "test")

        folds = []
        if walk_forward:
            window = max(200, len(frame) // 6)
            for k, (tr, te) in enumerate(walk_forward_folds(
                    len(frame), train_size=window, test_size=max(50, window // 3),
                    embargo=max(1, split.purge if hasattr(split, "purge") else 5))):
                tr_df = slice_frame(frame, tr)
                tr_f = feats.iloc[tr[0]:tr[1]].reset_index(drop=True)
                te_df = slice_frame(frame, te)
                te_f = feats.iloc[te[0]:te[1]].reset_index(drop=True)
                r_tr = bt(tr_df, tr_f, spec, "wf_train")
                r_te = bt(te_df, te_f, spec, "wf_test")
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
            # ``m.sharpe`` is mean/std * sqrt(trades); the DSR needs the
            # per-trade Sharpe, so the sqrt(trades) scaling is removed here.
            "dsr": round(deflated_sharpe_ratio(
                sharpe=m.sharpe / math.sqrt(max(1, m.trades)),
                n_obs=m.trades, n_trials=n_trials), 6),
            "bonferroni_p": round(min(1.0, m.p_value * max(1, n_trials)), 6),
        }
        consistency = _oos_consistency(folds, m, oos_m)
        deflated["oos_consistency"] = consistency

        # Locked final holdout: evaluated once, never used for selection.
        holdout_metrics = {}
        if split.holdout:
            ho_df, ho_f = seg(split.holdout)
            ho = bt(ho_df, ho_f, spec, "holdout")
            holdout_metrics = ho.metrics.to_dict()

        # Regime attribution: which market regimes the edge depends on. Regime
        # labels are causal (trailing only); we attribute train+validation
        # trades, never the test/holdout trades.
        regime = regime_breakdown(
            in_sample.trade_dicts() + validation_res.trade_dicts(), frame)

        # Parameter sensitivity: perturb entry thresholds and re-run on the
        # training segment only (the holdout is never touched by robustness).
        sens = {}
        if sensitivity:
            variants = []
            for cond in spec.entry:
                if not isinstance(cond.value, (int, float)) or isinstance(cond.value, bool):
                    continue
                for delta in (-0.2, -0.1, 0.1, 0.2):
                    new_cond = dataclasses.replace(cond, value=cond.value * (1 + delta))
                    variant = dataclasses.replace(
                        spec, entry=[new_cond if c is cond else c for c in spec.entry])
                    try:
                        vf = compute_features(train_df, variant.required_features)
                        vr = bt(train_df, vf, variant, "sensitivity")
                        variants.append(vr.metrics.to_dict())
                    except Exception:
                        continue
            sens = sensitivity_report(m.to_dict(), variants)

        # Adversarial robustness: re-run the whole strategy under pessimistic
        # execution and data assumptions (worse costs, latency, missing bars,
        # outlier removal). Restricted to the pre-holdout prefix so the locked
        # holdout is never touched by robustness (see validation.py).
        robust = {}
        if robustness:
            probe_frame = frame.iloc[:split.holdout[0]] if split.holdout else frame
            try:
                probe = run_perturbations(probe_frame.reset_index(drop=True),
                                          spec, cost, symbol=symbol,
                                          starting_equity=starting_equity,
                                          multiplier=mult)
                robust = classify_robustness(probe)
            except Exception as exc:  # never let a probe break the experiment
                robust = {"verdict": "unavailable", "error": str(exc)[:200],
                          "flags": ["robustness_error"]}

        status = "completed"
        if m.trades == 0:
            status = "no_trades"
        elif oos_m.trades == 0:
            status = "no_oos_trades"

        execution = {"fill_model": "next_bar_open", "cost": cost.to_dict(),
                     "multiplier": mult}
        if asset_class == "futures":
            c = contract_for(symbol)
            execution["contract"] = c.to_dict() if c else {"root": symbol,
                                                           "note": "unknown contract spec"}
        validation_cfg = {
            "split": split.to_dict(), "purge": split.purge if hasattr(split, "purge") else None,
            "walk_forward": walk_forward, "sensitivity": sens,
            "holdout": holdout_metrics, "regime": regime,
            "robustness": robust,
        }
        if float_warning:
            validation_cfg["float_warning"] = float_warning
            validation_cfg["float_point_in_time"] = False
        run_id = self.store.create(
            strategy_key=spec.key, strategy_version=sv_version, dataset_id=dataset_id,
            params={"config": spec.config(), "hypothesis": spec.hypothesis,
                    "asset_class": asset_class, "symbol": symbol,
                    "family": spec.family},
            split=split.to_dict(), costs=cost.to_dict(),
            metrics=m.to_dict(), oos_metrics=oos_m.to_dict(),
            fold_metrics=folds, deflated=deflated, validation=validation_cfg,
            execution=execution, status=status, notes=notes,
            code_version=SOFTWARE_VERSION, data_provider=data_provider,
            dataset_hash=dataset_hash,
        )
        all_trades = (in_sample.trade_dicts() + validation_res.trade_dicts()
                      + oos.trade_dicts())
        self.store.save_trades(run_id, all_trades)

        return {
            "run_id": run_id,
            "strategy_key": spec.key,
            "strategy_version": sv_version,
            "strategy_row_id": sv_id,
            "family": spec.family,
            "status": status,
            "in_sample": m.to_dict(),
            "out_of_sample": oos_m.to_dict(),
            "validation": validation_res.metrics.to_dict(),
            "holdout": holdout_metrics,
            "folds": folds,
            "deflated": deflated,
            "sensitivity": sens,
            "robustness": robust,
            "config": spec.config(),
            "hypothesis": spec.hypothesis,
            "warnings": [float_warning] if float_warning else [],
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
