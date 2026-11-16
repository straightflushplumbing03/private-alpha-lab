"""Search-level overfitting checks that one backtest cannot answer.

Deflated Sharpe on a single experiment treats the other strategies in that
campaign as the trial count. It does not answer "did we just pick the winner
of the search?". Combinatorially symmetric cross-validation estimates that
probability from a matrix of strategy returns. A trade-shuffle Monte Carlo
asks whether the recorded trade list is only an ordering artifact.

Neither function sees the locked holdout unless the caller hands it in.
Callers in this project pass the pre-holdout sample.
"""
from __future__ import annotations

import itertools
import math

import numpy as np

from pal.backtest.validation import deflated_sharpe_ratio


def _sharpe(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if x.size < 3:
        return 0.0
    sd = float(x.std(ddof=1))
    if sd <= 0:
        return 0.0
    return float(x.mean() / sd)


def cscv_pbo(returns: np.ndarray, *, n_slices: int = 16,
             max_combinations: int = 5000, seed: int = 11) -> dict:
    """Probability of backtest overfitting via CSCV.

    ``returns`` has shape (T, N): one column per strategy, one row per bar,
    using a shared clock. Rows that are entirely non-finite are dropped.
    The sample is cut into ``n_slices`` contiguous blocks. Each combination
    that uses half the blocks as the selection sample (the rest as the
    evaluation sample) records whether the strategy with the best selection
    Sharpe lands below the median evaluation Sharpe.

    PBO is that fraction. It is a property of the search, not of one column.
    A value near 0.5 is what pure noise produces. A value near 1 means the
    in-sample winner reliably fails out of sample.
    """
    mat = np.asarray(returns, dtype=float)
    if mat.ndim != 2:
        raise ValueError("returns must be a (T, N) matrix")
    keep = np.isfinite(mat).any(axis=1)
    mat = mat[keep]
    t, n = mat.shape
    if n < 2 or t < 8:
        return {"pbo": None, "reason": "need at least 2 strategies and 8 rows",
                "n_strategies": int(n), "n_rows": int(t), "combinations": 0}

    slices = min(int(n_slices), t // 2)
    if slices % 2 == 1:
        slices -= 1
    slices = max(4, slices)
    if slices > t:
        slices = t if t % 2 == 0 else t - 1
    # Equal contiguous blocks. A short tail is left off so every block matches.
    block = t // slices
    if block < 1:
        return {"pbo": None, "reason": "series shorter than the slice count",
                "n_strategies": int(n), "n_rows": int(t), "combinations": 0}
    blocks = [mat[i * block:(i + 1) * block] for i in range(slices)]
    half = slices // 2
    combos = list(itertools.combinations(range(slices), half))
    if len(combos) > max_combinations:
        rng = np.random.default_rng(seed)
        pick = rng.choice(len(combos), size=max_combinations, replace=False)
        combos = [combos[i] for i in pick]

    under = 0
    negative = 0
    logits = []
    oos_sharpes = []
    for chosen in combos:
        chosen = set(chosen)
        ins = np.concatenate([blocks[i] for i in range(slices) if i in chosen], axis=0)
        oos = np.concatenate([blocks[i] for i in range(slices) if i not in chosen], axis=0)
        ins_s = np.array([_sharpe(ins[:, j]) for j in range(n)])
        oos_s = np.array([_sharpe(oos[:, j]) for j in range(n)])
        winner = int(np.argmax(ins_s))
        winner_oos = float(oos_s[winner])
        median = float(np.median(oos_s))
        if winner_oos < median:
            under += 1
        if winner_oos <= 0:
            negative += 1
        # Rank 1 = best out of sample. Relative rank in (0, 1).
        # Ties count as not strictly worse, so a tied winner stays at the top.
        n_worse = int(np.sum(oos_s < winner_oos))
        rank_from_worst = n_worse + 1
        lam = rank_from_worst / (n + 1.0)
        lam = min(max(lam, 1e-6), 1 - 1e-6)
        logits.append(math.log(lam / (1.0 - lam)))
        oos_sharpes.append(winner_oos)

    k = len(combos)
    return {
        "pbo": round(under / k, 6),
        "fraction_winner_oos_nonpositive": round(negative / k, 6),
        "mean_winner_oos_sharpe": round(float(np.mean(oos_sharpes)), 6),
        "median_logit": round(float(np.median(logits)), 6),
        "combinations": k,
        "n_slices": slices,
        "n_strategies": int(n),
        "n_rows": int(t),
        "holdout_used": False,
    }


def monte_carlo_trades(pnls: list[float] | np.ndarray, *, n: int = 2000,
                       seed: int = 7) -> dict:
    """Reshuffle a realised trade list and rebuild the equity path.

    This is an i.i.d. reshuffle. It does not model serial dependence; the
    experiment record's block-bootstrap interval is the check for that.
    The probability of profit is the fraction of reshuffles whose sum is
    positive. A high number means the trade list is positive in most orders.
    It does not mean the next trade will be.
    """
    arr = np.asarray(pnls, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"trades": 0, "paths": 0, "prob_profit": None,
                "terminal_p05": None, "terminal_p50": None, "terminal_p95": None,
                "max_drawdown_p50": None, "max_drawdown_p95": None}
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, arr.size, size=(n, arr.size))
    paths = arr[draws]
    terminals = paths.sum(axis=1)
    equity = np.cumsum(paths, axis=1)
    peaks = np.maximum.accumulate(equity, axis=1)
    max_dd = (peaks - equity).max(axis=1)
    return {
        "trades": int(arr.size),
        "paths": int(n),
        "seed": int(seed),
        "prob_profit": round(float((terminals > 0).mean()), 6),
        "terminal_p05": round(float(np.quantile(terminals, 0.05)), 6),
        "terminal_p50": round(float(np.quantile(terminals, 0.50)), 6),
        "terminal_p95": round(float(np.quantile(terminals, 0.95)), 6),
        "max_drawdown_p50": round(float(np.quantile(max_dd, 0.50)), 6),
        "max_drawdown_p95": round(float(np.quantile(max_dd, 0.95)), 6),
        "note": "i.i.d. reshuffle of the supplied trades; holdout is included only if the caller passed it",
    }


def sortino_ratio(returns: list[float] | np.ndarray) -> float | None:
    """Mean return divided by the downside deviation of those returns.

    Downside deviation is the root-mean-square of the negative returns, over
    the full sample (zeros contribute nothing to the square, but they stay in
    the count). None when there is no return or no downside.
    """
    x = np.asarray(returns, dtype=float)
    x = x[np.isfinite(x)]
    if x.size < 2:
        return None
    downside = np.minimum(x, 0.0)
    dev = float(np.sqrt(np.mean(downside ** 2)))
    if dev <= 0:
        return None
    return round(float(x.mean() / dev), 6)


def deflated_for_search(*, sharpe: float, n_obs: int, n_trials: int,
                        skew: float = 0.0, kurtosis: float = 3.0,
                        variance_of_sharpe: float | None = None) -> float:
    """Deflated Sharpe at a caller-supplied trial count.

    Use the full research grid, not only the strategies that shared one
    symbol's campaign, when the question is whether the winner of the whole
    search is a selection artifact.

    ``sharpe`` is the per-period (per-trade) Sharpe and ``variance_of_sharpe``
    the cross-trial variance of those per-period Sharpes; see
    ``pal.backtest.validation.deflated_sharpe_ratio``.
    """
    return round(deflated_sharpe_ratio(
        sharpe=sharpe, n_obs=n_obs, n_trials=n_trials,
        skew=skew, kurtosis=kurtosis,
        variance_of_sharpe=variance_of_sharpe), 6)


def is_keeper(*, validated_ok: bool, holdout_expectancy: float,
              robustness: str | None) -> bool:
    """The keeper bar used by the 2026-11-16 research run. Not the promotion bar."""
    return bool(
        validated_ok
        and holdout_expectancy > 0
        and robustness in ("robust", "moderate")
    )


def is_promotable(*, keeper_symbols: int, min_dsr: float, min_ci_low: float,
                  max_pbo: float, min_mc_prob: float) -> bool:
    """True only when every promotion condition holds across the keeper symbols.

    ``min_dsr`` is the worst DSR among keeper symbols. ``min_ci_low`` is the
    worst in-sample expectancy CI low. ``max_pbo`` is the worst search PBO on
    those symbols. ``min_mc_prob`` is the worst Monte Carlo profit probability.
    """
    return bool(
        keeper_symbols >= 2
        and min_dsr >= 0.5
        and min_ci_low > 0
        and max_pbo <= 0.20
        and min_mc_prob >= 0.95
    )
