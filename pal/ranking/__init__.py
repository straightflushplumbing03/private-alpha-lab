"""Strategy ranking.

Ranking combines many measures rather than win rate alone:

* net expectancy (per-trade, after costs)
* profit factor
* maximum drawdown (as a penalty)
* sample size (small samples are discounted, not rewarded)
* statistical confidence (deflated Sharpe + multiple-testing-adjusted p)
* out-of-sample consistency (sign agreement and positive-fold fraction)
* paper-trading performance (when a paper run exists)
* liquidity / execution feasibility (cost drag as a share of gross P&L)

Each component is mapped to 0-1 and combined with declared weights, so a
reviewer can see exactly why a strategy ranked where it did. Strategies that
have not survived out of sample are explicitly labelled, not hidden.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

DEFAULT_WEIGHTS = {
    "expectancy": 0.22,
    "profit_factor": 0.12,
    "drawdown": 0.12,
    "sample_size": 0.10,
    "confidence": 0.16,
    "oos_consistency": 0.20,
    "paper": 0.04,
    "feasibility": 0.04,
}


@dataclass
class RankedStrategy:
    run_id: str
    strategy_key: str
    strategy_version: int
    score: float
    components: dict
    flags: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    oos: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _scale(x: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 0.0
    return _clamp01((x - lo) / (hi - lo))


def score_experiment(exp: dict, *, weights: dict | None = None,
                     paper_return_pct: float | None = None) -> RankedStrategy:
    weights = weights or DEFAULT_WEIGHTS
    m = exp.get("metrics") or {}
    oos = exp.get("oos_metrics") or {}
    defl = exp.get("deflated") or {}
    consistency = defl.get("oos_consistency") or {}
    trades = m.get("trades", 0) or 0
    oos_trades = oos.get("trades", 0) or 0

    expectancy = m.get("expectancy", 0.0) or 0.0
    avg_ret_pct = m.get("avg_return_pct", 0.0) or 0.0
    pf = m.get("profit_factor", 0.0)
    if pf is None or (isinstance(pf, float) and math.isinf(pf)):
        pf = 5.0
    dd_pct = m.get("max_drawdown_pct", 0.0) or 0.0
    oos_exp = oos.get("expectancy", 0.0) or 0.0
    dsr = defl.get("dsr", 0.0) or 0.0
    bonf_p = defl.get("bonferroni_p", 1.0)
    if bonf_p is None:
        bonf_p = 1.0

    comp = {}
    comp["expectancy"] = _scale(avg_ret_pct, -0.02, 0.03)
    comp["profit_factor"] = _scale(pf, 0.8, 2.5)
    comp["drawdown"] = 1.0 - _scale(dd_pct, 0.02, 0.40)
    comp["sample_size"] = _scale(trades, 10, 400) * 0.6 + _scale(oos_trades, 5, 150) * 0.4
    comp["confidence"] = _clamp01(0.5 * dsr + 0.5 * (1.0 - _clamp01(bonf_p)))
    frac_pos = consistency.get("fraction_positive_oos", 0.0) or 0.0
    sign_ok = 1.0 if (expectancy > 0) == (oos_exp > 0) and expectancy != 0 else 0.0
    comp["oos_consistency"] = _clamp01(0.5 * frac_pos + 0.5 * sign_ok)
    if paper_return_pct is None:
        comp["paper"] = 0.5  # neutral: no paper evidence yet
    else:
        comp["paper"] = _scale(paper_return_pct, -0.05, 0.15)
    cost = m.get("extra", {}).get("cost_drag")
    comp["feasibility"] = 1.0 - _clamp01(cost) if cost is not None else 0.7

    score = sum(weights.get(k, 0.0) * comp.get(k, 0.0) for k in weights) * 100.0
    score = round(score, 2)

    flags = []
    if trades < 30:
        flags.append("insufficient_sample")
    if oos_trades < 10:
        flags.append("thin_oos")
    if expectancy > 0 and oos_exp <= 0:
        flags.append("fails_out_of_sample")
    if dsr < 0.5 and trades >= 30:
        flags.append("overfit_risk")
    if dd_pct > 0.30:
        flags.append("high_drawdown")
    if pf < 1.0 and trades > 0:
        flags.append("unprofitable_after_costs")
    regime = (exp.get("validation") or {}).get("regime") or {}
    share = regime.get("max_regime_share")
    if share is not None and regime.get("labelled_trades", 0) >= 20 and share > 0.8:
        flags.append("regime_concentrated")
    if not flags:
        flags.append("no_major_flags")

    return RankedStrategy(
        run_id=exp["run_id"], strategy_key=exp["strategy_key"],
        strategy_version=exp.get("strategy_version", 0),
        score=score, components={k: round(v, 4) for k, v in comp.items()},
        flags=flags, metrics=m, oos=oos,
    )


def rank_experiments(experiments: list[dict], *, weights: dict | None = None,
                     paper_by_strategy: dict[str, float] | None = None,
                     top_n: int | None = None) -> list[RankedStrategy]:
    paper_by_strategy = paper_by_strategy or {}
    ranked = [
        score_experiment(e, weights=weights,
                         paper_return_pct=paper_by_strategy.get(e["strategy_key"]))
        for e in experiments
    ]
    ranked.sort(key=lambda r: r.score, reverse=True)
    return ranked[:top_n] if top_n else ranked


def validated(ranked: list[RankedStrategy]) -> list[RankedStrategy]:
    """Strategies with out-of-sample support and no disqualifying flag."""
    disqualifying = {"fails_out_of_sample", "unprofitable_after_costs",
                     "insufficient_sample", "thin_oos"}
    return [r for r in ranked if not (set(r.flags) & disqualifying)]
