"""Phase 4: label breakout outcomes from daily bars.

An *observation* is a date on which a stock is in the universe. Its *outcome* is
what price did over the following N sessions, measured from the observation
close. Every outcome records the full path statistics the directive asks for:
maximum favourable excursion, maximum adverse excursion, whether the target was
reached, when, and whether the stock instead failed.

Nothing here looks backwards. A label for date T uses only bars at T+1..T+N, and
the feature side (``footprint``) uses only bars at or before T. Keeping the two
strictly separated is what prevents look-ahead leakage.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout import OUTCOMES

# Symmetric downside definitions, used only to test whether a feature predicts
# *direction* or merely *magnitude*. A feature that fires for crashes as strongly
# as for breakouts is a volatility proxy, not an edge, and must be rejected.
DOWN_OUTCOMES = (
    ("down30_5d", -0.30, 5),
    ("down50_10d", -0.50, 10),
)


@dataclass
class Outcome:
    symbol: str
    as_of: str
    entry_close: float
    horizon: int
    target_pct: float
    label: str
    hit: bool
    days_to_hit: int | None
    max_favorable: float
    max_adverse: float
    terminal_return: float
    max_drawdown_after: float
    n_forward: int

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Labeled:
    """Forward outcomes for one symbol keyed by (as_of, label)."""

    outcomes: list[Outcome] = field(default_factory=list)

    def frame(self) -> pd.DataFrame:
        if not self.outcomes:
            return pd.DataFrame(columns=list(Outcome.__annotations__))
        return pd.DataFrame([o.to_dict() for o in self.outcomes])


def _forward_matrix(values: np.ndarray, horizon: int) -> np.ndarray:
    """Matrix of shape (n, horizon) where column k is ``values`` shifted by -(k+1).

    Row i holds ``values[i+1 .. i+horizon]``. Rows near the end are NaN-padded.
    """
    n = len(values)
    mat = np.full((n, horizon), np.nan, dtype=float)
    for k in range(horizon):
        shift = k + 1
        if shift < n:
            mat[:n - shift, k] = values[shift:]
    return mat


def label_symbol(
    symbol: str,
    frame: pd.DataFrame,
    *,
    observations: list[str] | None = None,
    require_forward: bool = True,
    outcomes=OUTCOMES,
) -> Labeled:
    """Compute every outcome definition for a symbol's observations.

    Vectorised over the whole frame: each horizon becomes a shifted matrix, so a
    multi-year symbol labels in milliseconds instead of seconds. The arithmetic is
    identical to a per-bar loop and the tests assert exactly that.

    ``observations`` is a list of ``YYYY-MM-DD`` dates; when omitted every session
    is an observation. ``require_forward`` drops observations that lack a full
    forward window (so the tail of the sample is not silently mislabelled as a
    failure). ``outcomes`` defaults to the upside definitions; pass
    ``DOWN_OUTCOMES`` to measure the downside a feature may merely be predicting.
    """
    out = Labeled()
    if frame is None or frame.empty:
        return out
    f = frame.reset_index(drop=True)
    dates = f["ts"].str[:10].to_numpy()
    close = f["close"].to_numpy(dtype=float)
    high = f["high"].to_numpy(dtype=float)
    low = f["low"].to_numpy(dtype=float)
    n = len(f)
    obs = set(observations) if observations is not None else None
    base_ok = close > 0

    for label, target_pct, horizon in outcomes:
        rel_high = _forward_matrix(high, horizon) / close[:, None] - 1.0
        rel_low = _forward_matrix(low, horizon) / close[:, None] - 1.0
        with np.errstate(invalid="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            max_fav = np.nanmax(rel_high, axis=1)
            max_adv = np.nanmin(rel_low, axis=1)
            hit_mat = (rel_high >= target_pct) if target_pct >= 0 else (rel_low <= target_pct)
            hit = np.any(hit_mat, axis=1)
            days_to_hit = np.argmax(hit_mat, axis=1) + 1
            # running peak of the favourable path, then deepest drawdown from it
            eq = np.concatenate([np.ones((n, 1)), 1.0 + rel_high], axis=1)
            peak = np.maximum.accumulate(eq, axis=1)
            dd = np.nanmin(eq / peak - 1.0, axis=1)
            j_end = np.minimum(np.arange(n) + horizon, n - 1)
            terminal = close[j_end] / close - 1.0
            fwd_count = j_end - np.arange(n)

        valid = base_ok & np.isfinite(max_fav) & np.isfinite(max_adv)
        if require_forward:
            valid &= fwd_count >= horizon
        else:
            valid &= fwd_count > 0
        if obs is not None:
            valid &= np.isin(dates, list(obs))

        idx = np.where(valid)[0]
        for i in idx:
            out.outcomes.append(Outcome(
                symbol=symbol, as_of=str(dates[i]), entry_close=round(float(close[i]), 4),
                horizon=horizon, target_pct=target_pct, label=label,
                hit=bool(hit[i]),
                days_to_hit=int(days_to_hit[i]) if hit[i] else None,
                max_favorable=round(float(max_fav[i]), 4),
                max_adverse=round(float(max_adv[i]), 4),
                terminal_return=round(float(terminal[i]), 4),
                max_drawdown_after=round(float(dd[i]), 4),
                n_forward=int(fwd_count[i]),
            ))
    return out


def label_all(bars: dict[str, pd.DataFrame], *,
              observations: dict[str, list[str]] | None = None,
              require_forward: bool = True,
              outcomes=OUTCOMES) -> pd.DataFrame:
    """Label every symbol; returns one tidy frame of all outcomes."""
    frames = []
    for sym, frame in bars.items():
        obs = (observations or {}).get(sym)
        lab = label_symbol(sym, frame, observations=obs,
                           require_forward=require_forward, outcomes=outcomes)
        if lab.outcomes:
            frames.append(lab.frame())
    if not frames:
        return pd.DataFrame(columns=list(Outcome.__annotations__))
    return pd.concat(frames, ignore_index=True)


def base_rates(outcomes: pd.DataFrame) -> dict:
    """Hit rate per outcome label, with sample sizes. This is the benchmark any
    strategy must beat: the unconditional probability of a breakout."""
    if outcomes is None or outcomes.empty:
        return {}
    res = {}
    for label, grp in outcomes.groupby("label"):
        n = len(grp)
        hits = int(grp["hit"].sum())
        res[label] = {
            "n": n,
            "hits": hits,
            "base_rate": round(hits / n, 4) if n else 0.0,
            "median_max_favorable": round(float(grp["max_favorable"].median()), 4),
            "median_max_adverse": round(float(grp["max_adverse"].median()), 4),
            "median_terminal": round(float(grp["terminal_return"].median()), 4),
        }
    return res
