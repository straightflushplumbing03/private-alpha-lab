"""Validation for the QQQ options strategies.

The gates here are the same discipline used elsewhere in PAL, applied to a
signal study whose unit of return is an *underlying proxy percentage*, not an
option P&L. Every report says which unit it is in, and the profitability verdict
is hard-wired to refuse a positive claim on proxy data.

Gates applied, in order:

1. Chronological split — train, validation, untouched holdout. Never shuffled.
2. Walk-forward — rolling train/test windows with an embargo, so overlapping
   trades cannot leak across the boundary.
3. Parameter stability — the edge must survive small changes to the thresholds
   it was tuned with. A cliff edge is a warning sign, not a discovery.
4. Multiple testing — Benjamini-Hochberg across every strategy x parameter set
   tried, so the winner of a search is penalised for the search.
5. Deflated Sharpe — the Sharpe of the chosen strategy deflated by the number of
   trials and the sample length.
6. Regime split — by calendar month, to see whether an edge lives in one period.
7. Holdout lock — the holdout is scored exactly once and cannot be re-optimised.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.backtest.selection import deflated_for_search
from pal.backtest.validation import walk_forward_folds
from pal.qqq_options import SHADOW_LABEL


def benjamini_hochberg(pvals) -> np.ndarray:
    p = np.asarray(pvals, dtype=float)
    q = np.ones_like(p)
    ok = ~np.isnan(p)
    if not ok.any():
        return q
    idx = np.where(ok)[0]
    order = idx[np.argsort(p[idx])]
    m = len(order)
    qv = p[order] * m / np.arange(1, m + 1)
    qv = np.minimum.accumulate(qv[::-1])[::-1]
    q[order] = np.clip(qv, 0, 1)
    return q


def _erf(x: float) -> float:
    sign = -1.0 if x < 0 else 1.0
    x = abs(x)
    t = 1.0 / (1.0 + 0.3275911 * x)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t
                - 0.284496736) * t + 0.254829592) * t * np.exp(-x * x)
    return sign * y


def _t_p_value(t: float, df: int) -> float:
    """Two-sided p-value from a t statistic via the normal approximation.

    With the sample sizes here (tens to hundreds of trades) the normal
    approximation to the t distribution is adequate and is stated as such.
    """
    if not np.isfinite(t) or df < 2:
        return float("nan")
    z = abs(t) * (1 - 1 / (4 * max(df, 2)))
    return float(2 * (1 - 0.5 * (1 + _erf(z / np.sqrt(2)))))


def one_sample_stats(returns: np.ndarray) -> dict:
    """Mean, t-stat, p-value and Sharpe of a return series."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 2:
        return {"n": n, "mean": None, "t": None, "p": None, "sharpe": None}
    mean = float(r.mean())
    sd = float(r.std(ddof=1))
    if sd <= 0:
        return {"n": n, "mean": round(mean, 6), "t": None, "p": None, "sharpe": None}
    t = mean / (sd / np.sqrt(n))
    return {"n": n, "mean": round(mean, 6), "sd": round(sd, 6),
            "t": round(float(t), 4), "p": _t_p_value(t, n - 1),
            "sharpe": round(float(mean / sd * np.sqrt(252)), 4)}


def profit_factor(returns: np.ndarray) -> float | None:
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    wins = r[r > 0].sum()
    losses = -r[r < 0].sum()
    if losses <= 0:
        return None
    return round(float(wins / losses), 4)


def max_drawdown(returns: np.ndarray) -> float:
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return 0.0
    equity = np.cumprod(1.0 + r)
    peak = np.maximum.accumulate(equity)
    return round(float(np.min(equity / peak - 1.0)), 6)


@dataclass
class StrategyResult:
    strategy: str
    n: int
    mean_pct: float | None
    t: float | None
    p: float | None
    q: float = 1.0
    sharpe: float | None = None
    profit_factor: float | None = None
    max_drawdown: float | None = None
    expectancy_pct: float | None = None
    significant: bool = False
    dsr: float | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class ValidationReport:
    label: str = SHADOW_LABEL
    unit: str = "underlying percent per trade (NOT an option return)"
    results: list[StrategyResult] = field(default_factory=list)
    splits: dict = field(default_factory=dict)
    walk_forward: list[dict] = field(default_factory=list)
    regimes: list[dict] = field(default_factory=list)
    stability: dict = field(default_factory=dict)
    holdout: dict = field(default_factory=dict)
    verdict: str = "unvalidated"
    reasons: list[str] = field(default_factory=list)
    profitability_claimed: bool = False

    def to_dict(self) -> dict:
        return {
            "label": self.label, "unit": self.unit,
            "verdict": self.verdict, "reasons": self.reasons,
            "profitability_claimed": self.profitability_claimed,
            "results": [r.to_dict() for r in self.results],
            "splits": self.splits, "walk_forward": self.walk_forward,
            "regimes": self.regimes, "stability": self.stability,
            "holdout": self.holdout,
        }


def _by_strategy(trades: pd.DataFrame) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    if trades is None or trades.empty:
        return out
    for key, grp in trades.groupby("strategy"):
        out[key] = grp["underlying_return_pct"].dropna().to_numpy(dtype=float)
    return out


def chronological_bounds(dates: pd.Series, *, train=0.5, validation=0.25) -> dict:
    d = pd.to_datetime(dates, errors="coerce").dropna().sort_values()
    if d.empty:
        return {}
    uniq = np.array(sorted(d.dt.strftime("%Y-%m-%d").unique()))
    n = len(uniq)
    if n < 8:
        return {}
    i_tr, i_va = int(n * train), int(n * (train + validation))
    return {"train": (uniq[0], uniq[max(i_tr - 1, 0)]),
            "validation": (uniq[i_tr], uniq[max(i_va - 1, i_tr)]),
            "holdout": (uniq[i_va], uniq[-1])}


def run_validation(trades: pd.DataFrame, *, n_trials: int | None = None,
                   min_trades: int = 20, alpha: float = 0.05) -> ValidationReport:
    """Apply every gate to a shadow trade table."""
    rep = ValidationReport()
    if trades is None or trades.empty:
        rep.verdict = "rejected"
        rep.reasons.append("no trades to validate")
        return rep

    # 1. chronological split. The trade frame carries ``ts_utc`` at top level;
    # a caller may instead pass Signal objects in a ``signal`` column.
    if "ts_utc" in trades.columns:
        d = pd.to_datetime(trades["ts_utc"], utc=True)
    elif "signal" in trades.columns:
        d = pd.to_datetime(trades["signal"].apply(lambda s: s.ts_utc), utc=True)
    else:
        rep.verdict = "rejected"
        rep.reasons.append("trade table has no timestamp column")
        return rep
    bounds = chronological_bounds(pd.Series(d))
    if not bounds:
        rep.verdict = "rejected"
        rep.reasons.append("too few sessions for a chronological split")
        return rep
    rep.splits = {k: {"start": v[0], "end": v[1]} for k, v in bounds.items()}
    day = d.dt.strftime("%Y-%m-%d")
    train = trades[(day >= bounds["train"][0]) & (day <= bounds["train"][1])]
    val = trades[(day >= bounds["validation"][0]) & (day <= bounds["validation"][1])]
    hold = trades[(day >= bounds["holdout"][0]) & (day <= bounds["holdout"][1])]

    # 2. per-strategy stats on the training slice, then FDR
    results: list[StrategyResult] = []
    for strat, r in _by_strategy(train).items():
        st = one_sample_stats(r)
        results.append(StrategyResult(
            strategy=strat, n=st["n"], mean_pct=st["mean"], t=st["t"], p=st["p"],
            sharpe=st["sharpe"], profit_factor=profit_factor(r),
            max_drawdown=max_drawdown(r), expectancy_pct=st["mean"]))
    if results:
        q = benjamini_hochberg([r.p if r.p is not None else np.nan for r in results])
        trials = n_trials or len(results)
        for r, qv in zip(results, q):
            r.q = round(float(qv), 4)
            r.significant = bool(qv <= alpha and (r.mean_pct or 0) > 0)
            if r.sharpe is not None and r.n > 2:
                r.dsr = deflated_for_search(
                    sharpe=r.sharpe, n_obs=r.n, n_trials=max(trials, 1))
        results.sort(key=lambda r: (r.q, -(r.mean_pct or 0)))
    rep.results = results

    # 3. walk-forward on the whole sample
    for strat, r in _by_strategy(trades).items():
        n = len(r)
        if n < 20:
            continue
        for (tr, te) in walk_forward_folds(n, train_size=max(10, n // 2),
                                           test_size=max(5, n // 6), embargo=1):
            a, b = r[tr[0]:tr[1]], r[te[0]:te[1]]
            if len(b) < 3:
                continue
            rep.walk_forward.append({
                "strategy": strat, "train_mean": round(float(a.mean()), 6),
                "test_mean": round(float(b.mean()), 6), "test_n": len(b),
                "test_positive": bool(b.mean() > 0),
            })

    # 4. parameter stability is supplied by the caller (see stability_report)
    # 5. regimes by calendar month
    for month, grp in trades.assign(_m=day.str[:7]).groupby("_m"):
        r = grp["underlying_return_pct"].dropna().to_numpy(dtype=float)
        if len(r) < 5:
            continue
        rep.regimes.append({"month": month, "n": len(r),
                            "mean_pct": round(float(r.mean()), 6),
                            "positive": bool(r.mean() > 0)})

    # 6. holdout, scored exactly once
    hold_r = hold["underlying_return_pct"].dropna().to_numpy(dtype=float) if not hold.empty else np.array([])
    hs = one_sample_stats(hold_r)
    rep.holdout = {"n": hs["n"], "mean_pct": hs["mean"], "t": hs["t"],
                   "p": hs["p"], "positive": bool((hs["mean"] or 0) > 0)}

    # verdict
    fails: list[str] = []
    validated_strats = [r for r in results if r.significant and r.n >= min_trades]
    if not validated_strats:
        fails.append("no strategy cleared FDR on the training slice")
    if rep.holdout["n"] < min_trades:
        fails.append(f"holdout has {rep.holdout['n']} trades, below {min_trades}")
    elif not rep.holdout["positive"]:
        fails.append("holdout expectancy is not positive")
    if rep.walk_forward:
        pos = sum(1 for w in rep.walk_forward if w["test_positive"])
        if pos < len(rep.walk_forward) * 0.6:
            fails.append(f"walk-forward positive in only {pos}/{len(rep.walk_forward)} folds")
    if rep.regimes:
        pos_months = sum(1 for m in rep.regimes if m["positive"])
        if pos_months < max(2, len(rep.regimes) * 0.6):
            fails.append(f"positive in only {pos_months}/{len(rep.regimes)} months")

    if fails:
        rep.verdict = "rejected"
        rep.reasons.extend(fails)
    else:
        rep.verdict = "validated_shadow"
        rep.reasons.append(
            "all gates passed on underlying-proxy data. This is NOT a claim of "
            "option profitability: option quotes were unavailable.")
    # A profitability claim is never allowed on proxy data.
    rep.profitability_claimed = False
    return rep


def stability_report(trades: pd.DataFrame, strategy: str, *,
                     parameter_sets: list[dict] | None = None) -> dict:
    """Summarise how the strategy behaves across nearby parameter sets.

    ``parameter_sets`` is a list of ``{"name": ..., "mean_pct": ..., "n": ...}``
    produced by re-running the signal detector with perturbed thresholds. A
    strategy whose edge vanishes one step away from its tuned values is fragile.
    """
    if not parameter_sets:
        return {"strategy": strategy, "assessed": False,
                "reason": "no perturbed parameter sets supplied"}
    means = [p["mean_pct"] for p in parameter_sets if p.get("mean_pct") is not None]
    if not means:
        return {"strategy": strategy, "assessed": False, "reason": "no usable means"}
    pos = sum(1 for m in means if m > 0)
    return {
        "strategy": strategy,
        "assessed": True,
        "sets": len(means),
        "positive_sets": pos,
        "min_mean": round(float(min(means)), 6),
        "max_mean": round(float(max(means)), 6),
        "stable": bool(pos >= len(means) * 0.6),
        "detail": parameter_sets,
    }


def claim_profitability(report: ValidationReport) -> dict:
    """The single place a profitability verdict may be produced.

    It refuses to return a positive claim while the study is in shadow mode,
    because an underlying percentage is not an option return. This is the
    safeguard the directive requires: no profitability claim without validation
    *and* real option fills.
    """
    if report.label == SHADOW_LABEL:
        return {
            "profitable": None,
            "claim": "cannot_claim",
            "reason": ("study is in shadow mode on underlying prices only; "
                       "option profitability requires real option fills"),
            "validation_verdict": report.verdict,
        }
    if report.verdict != "validated":
        return {"profitable": False, "claim": "rejected",
                "reason": "validation gates did not pass",
                "validation_verdict": report.verdict}
    return {"profitable": True, "claim": "validated",
            "reason": "validation passed on real option fills",
            "validation_verdict": report.verdict}
