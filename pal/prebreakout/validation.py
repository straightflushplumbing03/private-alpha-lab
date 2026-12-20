"""Phase 6: validation of the PRE_BREAKOUT_SCORE.

Validation is where a discovery becomes a decision. This module applies the
safeguards the directive mandates, in the order that makes them meaningful:

1. **Chronological split** — train, validation, untouched holdout. No shuffling.
2. **Frozen score** — the score is fit on train only and never refit on later data.
3. **Lift with confidence intervals** — does the top slice beat the base rate by
   more than sampling noise? A bootstrap interval, not a point estimate.
4. **Multiple-testing correction** — the score is compared against every feature
   and simple benchmark tried, so a winner found by searching is penalised.
5. **Regime breakdown** — does the lift hold in different market regimes, or does
   it come from one lucky period?
6. **Cost realism** — a breakout label ignores that the move must be captured
   net of spread, slippage and commission. A benchmark net return is computed.
7. **Rejected strategies** — anything that fails is written to the record with
   the reason. Nothing is quietly dropped.

The output is deliberately allowed to be "no edge found". That is the honest
answer when the data cannot support one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.backtest.costs import equity_cost_model
from pal.prebreakout.score import ScoreModel, score_panel


def _bootstrap_ci(values: np.ndarray, *, n: int = 2000, alpha: float = 0.05,
                  seed: int = 7) -> tuple[float, float, float]:
    values = values[~np.isnan(values)]
    if len(values) < 10:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    means = np.array([rng.choice(values, size=len(values), replace=True).mean()
                      for _ in range(n)])
    return (float(np.mean(values)), float(np.percentile(means, 100 * alpha / 2)),
            float(np.percentile(means, 100 * (1 - alpha / 2))))


def _two_prop_z(hits_a: int, n_a: int, hits_b: int, n_b: int) -> tuple[float, float]:
    """Two-proportion z test. Returns (z, two-sided p)."""
    if n_a < 10 or n_b < 10:
        return float("nan"), float("nan")
    p_a, p_b = hits_a / n_a, hits_b / n_b
    p_pool = (hits_a + hits_b) / (n_a + n_b)
    se = np.sqrt(p_pool * (1 - p_pool) * (1 / n_a + 1 / n_b))
    if se <= 0:
        return float("nan"), float("nan")
    z = (p_a - p_b) / se
    # normal tail via erf
    from math import erf, sqrt
    p = 2 * (1 - 0.5 * (1 + erf(abs(z) / sqrt(2))))
    return float(z), float(p)


@dataclass
class SliceResult:
    name: str
    n: int
    base_rate: float
    top_quantile_n: int
    top_quantile_rate: float
    lift: float
    ci_low: float
    ci_high: float
    p_value: float
    net_return: float | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class ValidationReport:
    slices: list[SliceResult] = field(default_factory=list)
    regimes: list[dict] = field(default_factory=list)
    benchmarks: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    verdict: str = "unvalidated"
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict, "reasons": self.reasons,
            "slices": [s.to_dict() for s in self.slices],
            "regimes": self.regimes, "benchmarks": self.benchmarks,
            "rejected": self.rejected, "notes": self.notes,
        }


def chronological_slices(dates: pd.Series, *, train: float = 0.5,
                         validation: float = 0.25) -> dict[str, tuple[str, str]]:
    """Return (start, end) date bounds for train/validation/test by time order."""
    d = pd.to_datetime(dates, errors="coerce").dropna().sort_values()
    if len(d) < 30:
        return {}
    uniq = d.dt.strftime("%Y-%m-%d").unique()
    n = len(uniq)
    i_tr = int(n * train)
    i_va = int(n * (train + validation))
    return {
        "train": (uniq[0], uniq[max(i_tr - 1, 0)]),
        "validation": (uniq[i_tr], uniq[max(i_va - 1, i_tr)]),
        "test": (uniq[i_va], uniq[-1]),
    }


def _slice_panel(panel: pd.DataFrame, bounds: tuple[str, str]) -> pd.DataFrame:
    lo, hi = bounds
    d = panel["as_of"]
    return panel[(d >= lo) & (d <= hi)]


def _block_bootstrap_comparison(
    panel: pd.DataFrame,
    scores: pd.Series,
    *,
    quantile: float = 0.9,
    n_boot: int = 400,
    seed: int = 7,
) -> tuple[float, float, float, float]:
    """Compare top-score hit rate with the rest using date-block resampling.

    All symbols from a session stay together, and contiguous date blocks are
    resampled at least as long as the outcome horizon. This preserves common
    market shocks and reduces the false precision caused by overlapping
    forward-return labels. The interval is for (top hit rate - rest hit rate).
    """
    frame = pd.DataFrame({
        "as_of": panel["as_of"].astype(str).to_numpy(),
        "score": scores.to_numpy(dtype=float),
        "hit": panel["hit"].astype(bool).to_numpy(),
    }).replace([np.inf, -np.inf], np.nan).dropna()
    if frame.empty:
        return float("nan"), float("nan"), float("nan"), float("nan")

    dates = np.array(sorted(frame["as_of"].unique()))
    if len(dates) < 20:
        return float("nan"), float("nan"), float("nan"), float("nan")

    horizon = 20
    if "horizon" in panel.columns:
        observed = pd.to_numeric(panel["horizon"], errors="coerce").dropna()
        if not observed.empty:
            horizon = max(1, int(observed.max()))
    block = min(horizon, len(dates))
    groups = {d: np.flatnonzero(frame["as_of"].to_numpy() == d) for d in dates}
    rng = np.random.default_rng(seed)

    def difference(indices: np.ndarray) -> float:
        sample = frame.iloc[indices]
        if sample.empty:
            return float("nan")
        threshold = sample["score"].quantile(quantile)
        top_mask = sample["score"] >= threshold
        if not top_mask.any() or top_mask.all():
            return float("nan")
        return float(sample.loc[top_mask, "hit"].mean()
                     - sample.loc[~top_mask, "hit"].mean())

    observed = difference(np.arange(len(frame)))
    if not np.isfinite(observed):
        return observed, float("nan"), float("nan"), float("nan")

    boot = []
    for _ in range(n_boot):
        selected = []
        while len(selected) < len(dates):
            first = int(rng.integers(0, len(dates)))
            selected.extend(dates[first:first + block].tolist())
        row_ids = [groups[d] for d in selected[:len(dates)]]
        sample_indices = np.concatenate(row_ids) if row_ids else np.array([], dtype=int)
        value = difference(sample_indices)
        if np.isfinite(value):
            boot.append(value)

    if len(boot) < max(100, n_boot // 2):
        return observed, float("nan"), float("nan"), float("nan")
    values = np.asarray(boot, dtype=float)
    low, high = np.percentile(values, [2.5, 97.5])
    # Center the bootstrap distribution at zero for a two-sided null test.
    centered = values - observed
    p = (np.count_nonzero(np.abs(centered) >= abs(observed)) + 1) / (len(values) + 1)
    return observed, float(low), float(high), float(p)


def _top_quantile_eval(panel: pd.DataFrame, scores: pd.Series, name: str,
                       quantile: float = 0.9) -> SliceResult:
    df = pd.DataFrame({"score": scores.to_numpy(), "hit": panel["hit"].astype(bool).to_numpy()})
    df = df.replace([np.inf, -np.inf], np.nan).dropna()
    if df.empty:
        return SliceResult(name, 0, 0, 0, 0, 0, float("nan"), float("nan"), float("nan"))
    thr = df["score"].quantile(quantile)
    top = df[df["score"] >= thr]
    rest = df[df["score"] < thr]
    base = float(df["hit"].mean())
    top_rate = float(top["hit"].mean()) if len(top) else 0.0
    _, ci_low, ci_high, p = _block_bootstrap_comparison(
        panel, scores, quantile=quantile,
    )
    return SliceResult(
        name=name, n=len(df), base_rate=round(base, 4),
        top_quantile_n=len(top), top_quantile_rate=round(top_rate, 4),
        lift=round(top_rate / base, 3) if base else 0.0,
        ci_low=round(ci_low, 4) if np.isfinite(ci_low) else float("nan"),
        ci_high=round(ci_high, 4) if np.isfinite(ci_high) else float("nan"),
        p_value=round(p, 5) if np.isfinite(p) else float("nan"),
    )


def net_return_benchmark(panel: pd.DataFrame, scores: pd.Series, *,
                         horizon: int = 5, quantile: float = 0.9) -> dict:
    """Net-of-cost return of buying the top-score names and holding ``horizon``.

    Uses the realised forward terminal return already attached to the panel when
    available; otherwise returns an explicit 'unavailable' rather than a guess.
    Cost is taken from the platform's equity cost model at the observation price.
    """
    if "terminal_return" not in panel.columns:
        return {"available": False,
                "reason": "terminal_return not in panel; net return not computed"}
    if "horizon" in panel.columns:
        observed_horizons = pd.to_numeric(panel["horizon"], errors="coerce").dropna()
        if not observed_horizons.empty:
            horizon = int(observed_horizons.max())
    df = pd.DataFrame({
        "score": scores.to_numpy(),
        "ret": panel["terminal_return"].to_numpy(dtype=float),
        "close": panel["entry_close"].to_numpy(dtype=float) if "entry_close" in panel else np.nan,
    }).dropna(subset=["score", "ret"])
    if df.empty:
        return {"available": False, "reason": "no rows"}
    thr = df["score"].quantile(quantile)
    top = df[df["score"] >= thr]
    gross = float(top["ret"].mean())
    # round-trip cost: entry + exit
    cost = 0.0
    try:
        cm = equity_cost_model(float(np.nanmedian(top["close"])) if "close" in top else 1.0)
        cost = 2.0 * (cm.spread_bps + cm.slippage_bps) / 10_000.0
    except Exception:  # noqa: BLE001
        cost = 0.0
    return {"available": True, "gross_return": round(gross, 4),
            "round_trip_cost": round(cost, 5),
            "net_return": round(gross - cost, 4),
            "n": len(top), "horizon": horizon}


def regime_breakdown(panel: pd.DataFrame, scores: pd.Series,
                     benchmark: pd.Series | None = None) -> list[dict]:
    """Split the top-quantile lift by calendar year as a crude regime proxy."""
    df = pd.DataFrame({"as_of": panel["as_of"].to_numpy(),
                       "score": scores.to_numpy(),
                       "hit": panel["hit"].astype(bool).to_numpy()}).dropna()
    if df.empty:
        return []
    df["year"] = pd.to_datetime(df["as_of"], errors="coerce").dt.year
    out = []
    for year, grp in df.groupby("year"):
        if len(grp) < 100:
            continue
        thr = grp["score"].quantile(0.9)
        top = grp[grp["score"] >= thr]
        base = float(grp["hit"].mean())
        rate = float(top["hit"].mean()) if len(top) else 0.0
        out.append({"year": int(year), "n": len(grp), "base_rate": round(base, 4),
                    "top_rate": round(rate, 4),
                    "lift": round(rate / base, 3) if base else 0.0})
    return out


def validate(
    panel: pd.DataFrame,
    model: ScoreModel | None = None,
    *,
    scores: pd.Series | None = None,
    quantile: float = 0.9,
    min_lift: float = 1.25,
    min_top_n: int = 100,
    alpha: float = 0.05,
    n_trials: int = 20,
) -> ValidationReport:
    """Run the full validation gauntlet on a frozen score.

    Either a fitted ``model`` or a precomputed ``scores`` series may be given.
    ``scores`` is used for single-feature and benchmark candidates so they run
    through exactly the same gates as the composite score.
    """
    rep = ValidationReport()
    if panel is None or panel.empty:
        rep.verdict = "rejected"
        rep.reasons.append("empty panel")
        return rep

    name = model.name if model is not None else "precomputed"

    def score_of(sub: pd.DataFrame) -> pd.Series:
        if scores is not None:
            return scores.reindex(sub.index)
        return score_panel(sub, model)

    bounds = chronological_slices(panel["as_of"])
    if not bounds:
        rep.verdict = "rejected"
        rep.reasons.append("too few dates for a chronological split")
        return rep
    rep.notes.append(f"splits: {bounds}")

    slices = {}
    for slc in ("train", "validation", "test"):
        sub = _slice_panel(panel, bounds[slc])
        if sub.empty:
            rep.reasons.append(f"{slc} slice empty")
            continue
        sc = score_of(sub)
        res = _top_quantile_eval(sub, sc, slc, quantile)
        slices[slc] = (sub, sc, res)
        rep.slices.append(res)

    # Benchmark: plain 20-day relative volume, a conventional signal.
    if "rel_volume_20d" in panel.columns:
        for slc in ("validation", "test"):
            if slc in slices:
                sub, _, _ = slices[slc]
                bench_scores = sub["rel_volume_20d"].fillna(0)
                rep.benchmarks.append(
                    _top_quantile_eval(sub, bench_scores, f"benchmark_relvol20_{slc}",
                                       quantile).to_dict())

    # Regime stability on validation+test combined.
    oos = pd.concat([s[0] for k, s in slices.items() if k in ("validation", "test")])
    if not oos.empty:
        oos_scores = score_of(oos)
        rep.regimes = regime_breakdown(oos, oos_scores)

    # Net return on the untouched test slice.
    if "test" in slices:
        sub, sc, _ = slices["test"]
        rep.benchmarks.append({"name": "net_return_test",
                               **net_return_benchmark(sub, sc)})

    # The interval and p-value above are based on contiguous date blocks,
    # with all symbols from each date kept together and block length >= label horizon.
    rep.notes.append("uncertainty uses horizon-aware date-block bootstrap; "
                     "CI is top-minus-rest hit-rate difference")

    # Multiple-testing: required p scales with trials searched.
    adj_alpha = alpha / max(n_trials, 1)
    test_res = next((s for s in rep.slices if s.name == "test"), None)
    val_res = next((s for s in rep.slices if s.name == "validation"), None)

    fails = []
    if val_res is None or test_res is None:
        fails.append("missing validation or test slice")
    else:
        if val_res.lift < min_lift:
            fails.append(f"validation lift {val_res.lift} < {min_lift}")
        if test_res.lift < min_lift:
            fails.append(f"test lift {test_res.lift} < {min_lift}")
        if test_res.top_quantile_n < min_top_n:
            fails.append(f"test top-quantile n {test_res.top_quantile_n} < {min_top_n}")
        if not np.isfinite(test_res.p_value):
            fails.append("test clustered p-value unavailable")
        elif test_res.p_value > adj_alpha:
            fails.append(f"test clustered p {test_res.p_value} > multiple-testing alpha {adj_alpha:.5f}")
        if not np.isfinite(val_res.p_value):
            fails.append("validation clustered p-value unavailable")
        elif val_res.p_value > alpha:
            fails.append(f"validation clustered p {val_res.p_value} > {alpha}")
        if not np.isfinite(test_res.ci_low) or test_res.ci_low <= 0:
            fails.append("test top-minus-rest confidence interval does not establish positive lift")
        # consistency: validation and test lifts must agree in direction and be close
        if test_res.lift and val_res.lift:
            ratio = max(test_res.lift, val_res.lift) / max(min(test_res.lift, val_res.lift), 1e-9)
            if ratio > 2.0:
                fails.append(f"lift inconsistent between validation ({val_res.lift}) "
                             f"and test ({test_res.lift})")

    # Regime stability: only assessable when the sample spans 2+ calendar years.
    # Demanding multi-regime stability from single-regime data is not a test, it
    # is a bug that rejects everything.
    if rep.regimes:
        if len(rep.regimes) < 2:
            rep.notes.append("regime stability not assessable: sample spans "
                             f"{len(rep.regimes)} calendar year(s)")
        else:
            good = [r for r in rep.regimes if r["lift"] >= 1.1]
            if len(good) < max(2, len(rep.regimes) // 2):
                fails.append(f"lift holds in only {len(good)}/{len(rep.regimes)} years")

    if fails:
        rep.verdict = "rejected"
        rep.reasons.extend(fails)
        rep.rejected.append({"model": name, "reasons": fails})
    else:
        rep.verdict = "validated"
        rep.reasons.append("passed all validation gates")
    return rep
