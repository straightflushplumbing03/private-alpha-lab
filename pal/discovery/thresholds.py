"""Thresholds for generated conditions.

Quantile thresholds on a sparse 0/1 flag are vacuous: the 80th percentile of a
column that is almost all zeros is 0, so ``>= 0`` is true on every bar. The
matching exit ``<= 1`` on a boolean is true on every bar as well. Binary flags
enter on ``== 1`` and exit on ``== 0``. A condition that matches every finite
value is dropped.
"""
from __future__ import annotations

import pandas as pd

from pal.strategies.spec import Condition


def _finite(series: pd.Series) -> pd.Series:
    return series.dropna()


def is_binary(series: pd.Series) -> bool:
    finite = _finite(series)
    if finite.empty:
        return False
    if finite.dtype == bool:
        return True
    values = set(pd.unique(finite))
    return values.issubset({0, 1, 0.0, 1.0, False, True})


def _always(series: pd.Series, op: str, value) -> bool:
    finite = _finite(series)
    if finite.empty:
        return True
    if op == ">=":
        return bool((finite >= value).all())
    if op == "<=":
        return bool((finite <= value).all())
    if op == "==":
        return bool((finite == value).all())
    return False


def entry_condition(name: str, series: pd.Series, quantile: float) -> Condition | None:
    """A non-vacuous entry condition, or None when the feature cannot separate bars."""
    finite = _finite(series)
    if len(finite) < 30:
        return None
    if is_binary(series):
        rate = float((finite == 1).mean())
        if rate <= 0.01 or rate >= 0.99:
            return None
        return Condition(name, "==", 1)
    thresh = float(finite.quantile(quantile))
    if thresh != thresh:  # NaN
        return None
    thresh = round(thresh, 6)
    if _always(series, ">=", thresh):
        return None
    if float((finite >= thresh).mean()) <= 0.0:
        return None
    return Condition(name, ">=", thresh)


def exit_condition(entry: Condition, series: pd.Series) -> Condition | None:
    """Exit paired with ``entry``. None when that exit would be true on every bar."""
    if entry.op == "==" and entry.value == 1 and is_binary(series):
        cond = Condition(entry.feature, "==", 0)
    else:
        cond = Condition(entry.feature, "<=", entry.value)
    if _always(series, cond.op, cond.value):
        return None
    return cond
