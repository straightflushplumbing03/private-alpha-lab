"""Look-ahead detection for the feature library.

A feature is *causal* when the value at bar ``t`` depends only on bars at or
before ``t``. A single forward-looking feature (a centred moving average, a
future return, a whole-series normalisation) silently leaks the future into a
backtest and inflates every result.

The check is behavioural, not by inspection: for each feature, recompute it on
the full frame and again on the frame truncated at bar ``t``, then compare the
value at ``t``. If a full-series value differs from the truncated-series value,
the feature used information from after ``t``. This catches leakage regardless
of how the feature is written.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.features import compute as compute_features
from pal.features import registry as feature_registry


def _as_float(series: pd.Series) -> np.ndarray:
    return np.asarray(series, dtype=float)


def feature_is_causal(frame: pd.DataFrame, name: str, *, probes: int = 12,
                      tol: float = 1e-9) -> dict:
    """Return a verdict on whether ``name`` uses only past/current information."""
    if name not in feature_registry():
        return {"feature": name, "checked": False, "reason": "not registered"}
    full = compute_features(frame, [name])
    n = len(frame)
    if n < 3:
        return {"feature": name, "checked": False, "reason": "frame too short"}
    idxs = np.unique(np.linspace(1, n - 1, num=min(probes, n - 1), dtype=int))
    for t in idxs:
        prefix = frame.iloc[: t + 1].reset_index(drop=True)
        prefix_feat = compute_features(prefix, [name])
        a = _as_float(full[name].iloc[t : t + 1])
        b = _as_float(prefix_feat[name].iloc[t : t + 1])
        if not np.allclose(a, b, atol=tol, equal_nan=True):
            return {
                "feature": name, "checked": True, "causal": False,
                "first_divergence_bar": int(t),
                "full_value": float(a[0]) if np.isfinite(a[0]) else None,
                "prefix_value": float(b[0]) if np.isfinite(b[0]) else None,
                "reason": "feature value changes when future bars are removed",
            }
    return {"feature": name, "checked": True, "causal": True}


def audit_features(frame: pd.DataFrame, names: list[str] | None = None) -> dict:
    """Audit a set of features for look-ahead leakage."""
    names = names or list(feature_registry().keys())
    results = [feature_is_causal(frame, name) for name in names]
    leaks = [r for r in results if r.get("checked") and not r.get("causal")]
    return {
        "features_checked": sum(1 for r in results if r.get("checked")),
        "features_skipped": [r["feature"] for r in results if not r.get("checked")],
        "leaks": leaks,
        "clean": not leaks,
        "results": results,
    }
