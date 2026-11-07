"""Chronological validation, walk-forward testing and multiple-testing guards.

Principles enforced here:

* Splits are strictly chronological. Train precedes validation precedes test.
  The test segment is never used to choose or tune anything.
* Walk-forward re-fits on a rolling window and evaluates on the immediately
  following out-of-sample window.
* When many hypotheses are tested, the best in-sample result is inflated by
  selection. We report a Bonferroni-adjusted p-value and a Deflated Sharpe
  Ratio (Bailey & Lopez de Prado) so a lucky maximum is not mistaken for skill.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Split:
    train: tuple[int, int]
    validation: tuple[int, int]
    test: tuple[int, int]
    holdout: tuple[int, int] | None = None
    purge: int = 0

    def to_dict(self) -> dict:
        return {"train": self.train, "validation": self.validation,
                "test": self.test, "holdout": self.holdout, "purge": self.purge}

    @classmethod
    def from_dict(cls, d: dict) -> "Split":
        return cls(tuple(d["train"]), tuple(d["validation"]), tuple(d["test"]),
                   tuple(d["holdout"]) if d.get("holdout") else None,
                   int(d.get("purge", 0)))



def chronological_split(n: int, *, train: float = 0.5, validation: float = 0.2,
                        test: float = 0.15, holdout: float = 0.15,
                        purge: int = 0) -> Split:
    """Chronological train / validation / test / locked-holdout split.

    The final ``holdout`` segment is the locked final test: it must not be used
    to choose, tune or reject a strategy during development. It exists so a
    strategy can be confirmed once, after everything else is frozen.

    ``purge`` removes ``purge`` bars at the start of each later segment. When a
    label spans multiple bars (a forward-return horizon), the last ``horizon``
    training rows overlap the first validation rows; purging breaks that
    overlap so the segments are statistically independent.
    """
    if not (0 < train < 1) or validation < 0 or test < 0 or holdout < 0:
        raise ValueError("invalid split fractions")
    if abs((train + validation + test + holdout) - 1.0) > 1e-9:
        raise ValueError("split fractions must sum to 1.0")
    a = int(n * train)
    b = int(n * (train + validation))
    c = int(n * (train + validation + test))
    if purge < 0:
        raise ValueError("purge must be non-negative")
    tr = (0, max(0, a - purge))
    va = (a + purge, max(a + purge, b - purge))
    te = (b + purge, max(b + purge, c - purge))
    ho = (c + purge, n)
    return Split(tr, va, te, ho, purge)


def slice_frame(frame: pd.DataFrame, rng: tuple[int, int]) -> pd.DataFrame:
    start, end = rng
    return frame.iloc[start:end].reset_index(drop=True)


def walk_forward_folds(n: int, *, train_size: int, test_size: int,
                       step: int | None = None, embargo: int = 0):
    """Yield (train_range, test_range) chronological folds with an embargo.

    ``embargo`` leaves a gap between the training window and the test window so
    that overlapping labels cannot leak from train into test.
    """
    if train_size <= 0 or test_size <= 0:
        raise ValueError("window sizes must be positive")
    if embargo < 0:
        raise ValueError("embargo must be non-negative")
    step = step or test_size
    start = 0
    while start + train_size + embargo + test_size <= n:
        train_end = start + train_size
        test_start = train_end + embargo
        yield (start, train_end), (test_start, test_start + test_size)
        start += step



# -- multiple testing ----------------------------------------------------
def expected_max_sharpe(n_trials: int, *, variance_of_sharpe: float = 1.0) -> float:
    """Expected maximum Sharpe from ``n_trials`` independent null strategies."""
    if n_trials < 2:
        return 0.0
    e = math.e
    z1 = _norm_ppf(1 - 1.0 / n_trials)
    z2 = _norm_ppf(1 - 1.0 / (n_trials * e))
    gamma = 0.5772156649  # Euler-Mascheroni
    return math.sqrt(variance_of_sharpe) * ((1 - gamma) * z1 + gamma * z2)


def bonferroni_p(p_value: float, n_trials: int) -> float:
    return min(1.0, max(0.0, p_value) * max(1, n_trials))


def deflated_sharpe_ratio(*, sharpe: float, n_obs: int, n_trials: int,
                          skew: float = 0.0, kurtosis: float = 3.0) -> float:
    """Probability that the observed Sharpe exceeds what selection alone yields.

    A value near 1 means the result is unlikely to be a product of searching
    many configurations; near 0 means it probably is.
    """
    if n_obs < 3 or sharpe == 0:
        return 0.0
    sr0 = expected_max_sharpe(n_trials)
    denom = 1 - skew * sharpe + ((kurtosis - 1) / 4.0) * sharpe ** 2
    if denom <= 0:
        return 0.0
    z = (sharpe - sr0) * math.sqrt(n_obs - 1) / math.sqrt(denom)
    return _norm_cdf(z)


@dataclass
class ValidationSummary:
    in_sample: dict
    out_of_sample: dict
    folds: list[dict]
    deflated: dict
    n_trials: int

    def to_dict(self) -> dict:
        return {
            "in_sample": self.in_sample,
            "out_of_sample": self.out_of_sample,
            "folds": self.folds,
            "deflated": self.deflated,
            "n_trials": self.n_trials,
        }


# -- parameter sensitivity / robustness ---------------------------------
def perturb_value(value, *, rel: float = 0.2, steps: int = 5) -> list:
    """Return a small grid of values around ``value`` for a robustness check.

    A strategy whose edge depends on one exact threshold is fragile. We perturb
    each entry threshold by +/- ``rel`` and confirm the result does not collapse.
    """
    if isinstance(value, bool):
        return [value]
    if isinstance(value, (int, float)):
        if value == 0:
            return [-0.01, 0.0, 0.01]
        lo, hi = value * (1 - rel), value * (1 + rel)
        return [round(lo + (hi - lo) * i / (steps - 1), 6) for i in range(steps)]
    return [value]


def sensitivity_report(base_metrics: dict, variants: list[dict]) -> dict:
    """Summarise how sensitive a result is to small parameter perturbations.

    ``variants`` is a list of metric dicts produced with perturbed parameters.
    A robust strategy keeps the same sign of expectancy across most variants and
    a profit factor that does not swing wildly.
    """
    exps = [v.get("expectancy", 0.0) or 0.0 for v in variants]
    pfs = [v.get("profit_factor", 0.0) or 0.0 for v in variants]
    base_exp = base_metrics.get("expectancy", 0.0) or 0.0
    same_sign = sum(1 for e in exps if (e > 0) == (base_exp > 0) and e != 0)
    finite_pf = [p for p in pfs if p not in (float("inf"), None)]
    return {
        "variants": len(variants),
        "same_sign_fraction": round(same_sign / len(exps), 4) if exps else 0.0,
        "expectancy_min": round(min(exps), 6) if exps else 0.0,
        "expectancy_max": round(max(exps), 6) if exps else 0.0,
        "profit_factor_min": round(min(finite_pf), 6) if finite_pf else 0.0,
        "profit_factor_max": round(max(finite_pf), 6) if finite_pf else 0.0,
        "robust": bool(exps) and (same_sign / len(exps)) >= 0.6,
    }


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))



def _norm_ppf(p: float) -> float:
    # Acklam's rational approximation for the inverse normal CDF.
    if p <= 0 or p >= 1:
        return float("nan")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
