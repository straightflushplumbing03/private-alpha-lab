"""Vote of pre-registered members, selected without the holdout.

Members are chosen from validation expectancy and validation-return correlation
only. Holdout figures are ignored even if a caller attaches them. Position size
is prior realized volatility targeted at 1% a day, capped at 2 shares per
signal. The target was pre-registered and is not searched.

If fewer than two members qualify, the ensemble does not trade.
"""
from __future__ import annotations

import numpy as np


MAX_MEMBERS = 4
MIN_VALIDATION_TRADES = 10
MAX_CORRELATION = 0.5
TARGET_DAILY_VOL = 0.01
MAX_SCALE = 2.0


def select_members(candidates: list[dict]) -> list[str]:
    """Greedy selection on validation data only.

    Each candidate needs ``key``, ``validation_expectancy``, ``validation_trades``,
    and ``validation_returns`` (a one-dimensional array). Any holdout field is
    not read.
    """
    pool = []
    for row in candidates:
        trades = int(row.get("validation_trades") or 0)
        exp = row.get("validation_expectancy")
        rets = np.asarray(row.get("validation_returns") or [], dtype=float)
        rets = rets[np.isfinite(rets)]
        if trades < MIN_VALIDATION_TRADES or exp is None or exp <= 0 or rets.size < MIN_VALIDATION_TRADES:
            continue
        pool.append((float(exp), row["key"], rets))
    pool.sort(key=lambda item: item[0], reverse=True)
    chosen: list[tuple[str, np.ndarray]] = []
    for _exp, key, rets in pool:
        if len(chosen) >= MAX_MEMBERS:
            break
        if _correlated(rets, [c[1] for c in chosen]):
            continue
        chosen.append((key, rets))
    if len(chosen) < 2:
        return []
    return [key for key, _rets in chosen]


def _correlated(candidate: np.ndarray, existing: list[np.ndarray]) -> bool:
    if not existing:
        return False
    n = min([candidate.size, *[e.size for e in existing]])
    if n < MIN_VALIDATION_TRADES:
        return True
    left = candidate[-n:]
    for other in existing:
        right = other[-n:]
        if np.std(left) == 0 or np.std(right) == 0:
            continue
        corr = float(np.corrcoef(left, right)[0, 1])
        if np.isfinite(corr) and corr >= MAX_CORRELATION:
            return True
    return False


def vol_scale(prior_returns: np.ndarray, *, target: float = TARGET_DAILY_VOL) -> float:
    """Share scale from returns strictly before the decision. Capped, never negative."""
    x = np.asarray(prior_returns, dtype=float)
    x = x[np.isfinite(x)]
    if x.size < 5:
        return 0.0
    vol = float(x.std(ddof=1))
    if vol <= 0:
        return 0.0
    return float(min(MAX_SCALE, max(0.0, target / vol)))


def combine_daily(member_pnl: dict[str, np.ndarray], qqq_returns: np.ndarray, *,
                  validation_end: int, holdout_start: int) -> dict:
    """Equal-weight the selected members' daily pnl and scale by trailing QQQ vol.

    Selection uses columns ``[:validation_end]``. Reported test metrics use
    ``[validation_end:holdout_start]``. Holdout metrics use ``[holdout_start:]``.
    Selection does not read those later slices.
    """
    keys = list(member_pnl)
    if len(keys) < 2:
        return {"members": keys, "traded": False, "reason": "fewer than two members"}
    stacked = np.vstack([np.asarray(member_pnl[k], dtype=float) for k in keys])
    vote = np.nanmean(stacked, axis=0)
    scales = np.zeros(vote.shape[0])
    for i in range(vote.shape[0]):
        scales[i] = vol_scale(qqq_returns[:i])
    pnl = vote * scales
    return {
        "members": keys,
        "traded": True,
        "scale_cap": MAX_SCALE,
        "target_daily_vol": TARGET_DAILY_VOL,
        "validation": _slice_stats(pnl[:validation_end]),
        "test": _slice_stats(pnl[validation_end:holdout_start]),
        "holdout": _slice_stats(pnl[holdout_start:]),
    }


def _slice_stats(pnl: np.ndarray) -> dict:
    x = np.asarray(pnl, dtype=float)
    x = x[np.isfinite(x)]
    if x.size == 0:
        return {"days": 0, "expectancy": None, "total": None}
    return {"days": int(x.size), "expectancy": float(x.mean()), "total": float(x.sum())}
