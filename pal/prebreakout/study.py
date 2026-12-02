"""Phase 3/5: pre-breakout footprint study.

Joins causal features (``footprint``) to forward outcomes (``breakouts``) and
asks, honestly, whether any feature separates future breakouts from matched
non-breakouts. It reports effect size and a p-value for every feature, then
applies a Benjamini-Hochberg false-discovery correction across the whole family
of tests, because testing dozens of features at once will always produce some
"significant" ones by chance.

The control group is not "all other stocks". For each breakout observation it
draws non-breakout observations from the same session date, so the comparison is
not contaminated by market-wide up days. This is the matched-failure analysis the
directive requires.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout.footprint import FOOTPRINT_FEATURES, compute_footprint


def benjamini_hochberg(pvals: np.ndarray) -> np.ndarray:
    """BH step-up q-values. ``None``/NaN p-values map to 1.0."""
    p = np.asarray(pvals, dtype=float)
    q = np.ones_like(p)
    ok = ~np.isnan(p)
    if not ok.any():
        return q
    idx = np.where(ok)[0]
    order = idx[np.argsort(p[idx])]
    m = len(order)
    ranked = p[order]
    qvals = ranked * m / (np.arange(1, m + 1))
    # enforce monotonicity from the largest down
    qvals = np.minimum.accumulate(qvals[::-1])[::-1]
    q[order] = np.clip(qvals, 0, 1)
    return q


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + np.math.erf(x / np.sqrt(2.0))) if hasattr(np, "math") else \
        0.5 * (1.0 + _erf(x / np.sqrt(2.0)))


def _erf(x: float) -> float:
    # Abramowitz & Stegun 7.1.26
    sign = -1.0 if x < 0 else 1.0
    x = abs(x)
    t = 1.0 / (1.0 + 0.3275911 * x)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t
                - 0.284496736) * t + 0.254829592) * t * np.exp(-x * x)
    return sign * y


def _norm_cdf2(x: float) -> float:
    return 0.5 * (1.0 + _erf(x / np.sqrt(2.0)))


def mann_whitney_p(a: np.ndarray, b: np.ndarray) -> float:
    """Two-sided Mann-Whitney U p-value via normal approximation with tie fix."""
    a = a[~np.isnan(a)]
    b = b[~np.isnan(b)]
    n1, n2 = len(a), len(b)
    if n1 < 5 or n2 < 5:
        return float("nan")
    combined = np.concatenate([a, b])
    order = combined.argsort()
    ranks = np.empty(len(combined), dtype=float)
    ranks[order] = np.arange(1, len(combined) + 1)
    # average ties
    sorted_vals = combined[order]
    i = 0
    tie_correction = 0.0
    while i < len(sorted_vals):
        j = i
        while j + 1 < len(sorted_vals) and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        if j > i:
            avg = (i + j + 2) / 2.0
            ranks[order[i:j + 1]] = avg
            t = j - i + 1
            tie_correction += t ** 3 - t
        i = j + 1
    r1 = ranks[:n1].sum()
    u1 = r1 - n1 * (n1 + 1) / 2.0
    mu = n1 * n2 / 2.0
    n = n1 + n2
    sigma2 = n1 * n2 / 12.0 * ((n + 1) - tie_correction / (n * (n - 1)))
    if sigma2 <= 0:
        return float("nan")
    z = (u1 - mu) / np.sqrt(sigma2)
    return float(2.0 * (1.0 - _norm_cdf2(abs(z))))


def cliff_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Cliff's delta effect size in [-1, 1]. 0 means no separation."""
    a = a[~np.isnan(a)]
    b = b[~np.isnan(b)]
    n1, n2 = len(a), len(b)
    if n1 < 5 or n2 < 5:
        return float("nan")
    # subsample large groups to keep it O(n*m) bounded
    if n1 * n2 > 400_000:
        rng = np.random.default_rng(42)
        a = rng.choice(a, size=min(n1, 2000), replace=False)
        b = rng.choice(b, size=min(n2, 2000), replace=False)
        n1, n2 = len(a), len(b)
    gt = sum((a[:, None] > b[None, :]).sum(axis=1))
    lt = sum((a[:, None] < b[None, :]).sum(axis=1))
    return float((gt - lt) / (n1 * n2))


@dataclass
class FeatureTest:
    feature: str
    label: str
    n_breakout: int
    n_control: int
    mean_breakout: float
    mean_control: float
    median_breakout: float
    median_control: float
    cliff_delta: float
    p_value: float
    q_value: float = 1.0
    significant: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class StudyResult:
    tests: list[FeatureTest] = field(default_factory=list)
    base_rates: dict = field(default_factory=dict)
    n_observations: int = 0
    n_breakouts: int = 0
    notes: list[str] = field(default_factory=list)

    def frame(self) -> pd.DataFrame:
        if not self.tests:
            return pd.DataFrame(columns=list(FeatureTest.__annotations__))
        return pd.DataFrame([t.to_dict() for t in self.tests])

    def to_dict(self) -> dict:
        return {
            "n_observations": self.n_observations,
            "n_breakouts": self.n_breakouts,
            "base_rates": self.base_rates,
            "notes": self.notes,
            "tests": [t.to_dict() for t in self.tests],
        }


def build_panel(
    bars: dict[str, pd.DataFrame],
    outcomes: pd.DataFrame,
    *,
    label: str,
) -> pd.DataFrame:
    """Join features to one outcome label, producing a per-observation panel.

    Columns: symbol, as_of, hit, plus every footprint feature. Only observations
    with a complete feature row are kept.
    """
    if outcomes is None or outcomes.empty:
        return pd.DataFrame()
    sel = outcomes[outcomes["label"] == label]
    if sel.empty:
        return pd.DataFrame()
    outcome_cols = ["symbol", "as_of", "hit", "horizon", "target_pct",
                    "entry_close", "terminal_return"]
    outcome_rows = sel[[c for c in outcome_cols if c in sel.columns]].copy()
    frames = []
    for sym, frame in bars.items():
        if frame is None or frame.empty:
            continue
        fp = compute_footprint(frame)
        fp["symbol"] = sym
        fp["as_of"] = fp["ts"].str[:10]
        joined = fp.merge(outcome_rows[outcome_rows["symbol"] == sym],
                          on=["symbol", "as_of"], how="inner",
                          suffixes=("", "_outcome"))
        if not joined.empty:
            joined["hit"] = joined["hit"].astype(bool)
            frames.append(joined)
    if not frames:
        return pd.DataFrame()
    panel = pd.concat(frames, ignore_index=True)
    return panel.dropna(subset=["hit"]).reset_index(drop=True)


def run_study(panel: pd.DataFrame, *, label: str,
              features: list[str] | None = None,
              min_group: int = 20) -> StudyResult:
    """Test every feature for breakout vs matched-failure separation.

    Controls are drawn from the same session date as the breakouts, so the
    comparison is not driven by market-wide moves.
    """
    res = StudyResult()
    if panel is None or panel.empty:
        res.notes.append("empty panel")
        return res
    panel = panel.copy()
    panel["hit"] = panel["hit"].astype(bool)
    feats = features or [f for f in FOOTPRINT_FEATURES if f in panel.columns]
    res.n_observations = int(len(panel))
    res.n_breakouts = int(panel["hit"].sum())

    breakouts = panel[panel["hit"]]
    controls = panel[~panel["hit"]]
    if breakouts.empty or controls.empty:
        res.notes.append("one class is empty; cannot test")
        return res

    # matched control: same session dates as breakouts
    common_dates = set(breakouts["as_of"]) & set(controls["as_of"])
    matched = controls[controls["as_of"].isin(common_dates)]
    if matched.empty:
        res.notes.append("no control observations share a breakout session date; "
                         "falling back to all controls")
        matched = controls

    for feat in feats:
        a = breakouts[feat].to_numpy(dtype=float)
        b = matched[feat].to_numpy(dtype=float)
        na, nb = int(np.sum(~np.isnan(a))), int(np.sum(~np.isnan(b)))
        if na < min_group or nb < min_group:
            continue
        res.tests.append(FeatureTest(
            feature=feat, label=label, n_breakout=na, n_control=nb,
            mean_breakout=round(float(np.nanmean(a)), 4),
            mean_control=round(float(np.nanmean(b)), 4),
            median_breakout=round(float(np.nanmedian(a)), 4),
            median_control=round(float(np.nanmedian(b)), 4),
            cliff_delta=round(cliff_delta(a, b), 4),
            p_value=mann_whitney_p(a, b),
        ))

    if res.tests:
        q = benjamini_hochberg(np.array([t.p_value for t in res.tests]))
        for t, qv in zip(res.tests, q):
            t.q_value = round(float(qv), 4)
            t.significant = bool(qv <= 0.05 and abs(t.cliff_delta) >= 0.10)
        res.tests.sort(key=lambda t: (t.q_value, -abs(t.cliff_delta)))
    res.notes.append(f"controls matched on {len(common_dates)} shared session dates")
    return res
