"""Statistical primitives with an optional exact backend.

The platform must run on a bare standard-library + numpy/pandas install, so it
ships its own normal approximations. When ``scipy`` is present it is used
instead, which matters for two reasons:

* A two-sided p-value for a t-statistic should use the **t** distribution, not
  the normal. With few trades the normal approximation understates the p-value,
  i.e. it is too generous. ``scipy`` gives the exact t tail.
* ``scipy.stats.norm`` is a more accurate normal CDF/PPF than the Acklam
  rational approximation used in the fallback.

``backend()`` reports which one is in use so a result can be labelled honestly;
nothing here changes when scipy is absent except the accuracy of the tail.
"""
from __future__ import annotations

import math

try:  # pragma: no cover - exercised by whichever branch the environment has
    from scipy import stats as _scipy_stats

    _HAVE_SCIPY = True
except Exception:  # pragma: no cover
    _scipy_stats = None
    _HAVE_SCIPY = False


def have_scipy() -> bool:
    return _HAVE_SCIPY


def backend() -> str:
    """Name of the active statistics backend, recorded with each result."""
    return "scipy" if _HAVE_SCIPY else "stdlib_approximation"


def normal_cdf(x: float) -> float:
    if _HAVE_SCIPY:
        return float(_scipy_stats.norm.cdf(x))
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def normal_ppf(p: float) -> float:
    if p <= 0 or p >= 1:
        return float("nan")
    if _HAVE_SCIPY:
        return float(_scipy_stats.norm.ppf(p))
    return _acklam_ppf(p)


def t_two_sided_p(t_stat: float, df: int) -> float:
    """Two-sided p-value for a t-statistic with ``df`` degrees of freedom.

    Uses the exact Student-t tail under scipy; falls back to the normal
    approximation (the historical behaviour) without it.
    """
    if df <= 0:
        return 1.0
    if _HAVE_SCIPY:
        return float(2 * _scipy_stats.t.sf(abs(t_stat), df))
    return float(2 * (1 - normal_cdf(abs(t_stat))))


def _acklam_ppf(p: float) -> float:
    """Acklam's rational approximation for the inverse normal CDF."""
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
