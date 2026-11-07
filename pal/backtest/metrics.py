"""Performance metrics and confidence intervals.

All metrics are computed from realised trade P&L (net of costs). Confidence
intervals use a bootstrap of the trade return distribution so that small,
noisy samples are visibly uncertain rather than spuriously precise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from pal import stats as _stats


@dataclass
class Metrics:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    avg_winner: float = 0.0
    avg_loser: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    total_return: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe: float = 0.0
    avg_return_pct: float = 0.0
    return_std_pct: float = 0.0
    expectancy_ci_low: float = 0.0
    expectancy_ci_high: float = 0.0
    t_stat: float = 0.0
    p_value: float = 0.0
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        return d


def _bootstrap_ci(values: np.ndarray, *, n: int = 2000, alpha: float = 0.05,
                  seed: int = 12345) -> tuple[float, float]:
    if values.size == 0:
        return (0.0, 0.0)
    if values.size == 1:
        return (float(values[0]), float(values[0]))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, values.size, size=(n, values.size))
    means = values[idx].mean(axis=1)
    lo = float(np.quantile(means, alpha / 2))
    hi = float(np.quantile(means, 1 - alpha / 2))
    return lo, hi


def block_bootstrap_ci(values: np.ndarray, *, block: int = 5, n: int = 2000,
                       alpha: float = 0.05, seed: int = 12345) -> tuple[float, float]:
    """Moving-block bootstrap CI for serially correlated trade sequences.

    Trade P&L is frequently autocorrelated (streaks of wins or losses in one
    regime). An i.i.d. bootstrap understates the uncertainty in that case. The
    moving-block bootstrap resamples contiguous blocks of length ``block`` so
    the within-block dependence is preserved.
    """
    values = np.asarray(values, dtype=float)
    if values.size == 0:
        return (0.0, 0.0)
    if values.size == 1 or block <= 1:
        return _bootstrap_ci(values, n=n, alpha=alpha, seed=seed)
    block = min(block, values.size)
    n_blocks = int(np.ceil(values.size / block))
    max_start = values.size - block
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, max_start + 1, size=(n, n_blocks))
    offsets = np.arange(block)
    means = np.empty(n)
    for i in range(n):
        idx = (starts[i][:, None] + offsets[None, :]).ravel()[:values.size]
        means[i] = values[idx].mean()
    lo = float(np.quantile(means, alpha / 2))
    hi = float(np.quantile(means, 1 - alpha / 2))
    return lo, hi


MIN_TRADES_FOR_VALIDATION = 30


def _max_drawdown(equity: np.ndarray) -> tuple[float, float]:
    if equity.size == 0:
        return 0.0, 0.0
    peak = np.maximum.accumulate(equity)
    dd = peak - equity
    max_abs = float(dd.max()) if dd.size else 0.0
    with np.errstate(divide="ignore", invalid="ignore"):
        dd_pct = np.where(peak > 0, dd / peak, 0.0)
    max_pct = float(np.nanmax(dd_pct)) if dd_pct.size else 0.0
    return max_abs, max_pct


def compute(trade_pnls: list[float], *, trade_returns_pct: list[float] | None = None,
            starting_equity: float = 100_000.0) -> Metrics:
    """Compute metrics from a list of net trade P&L values.

    ``trade_returns_pct`` are per-trade percentage returns used for the
    bootstrap CI and Sharpe-style statistics; when omitted they are derived
    from P&L relative to starting equity.
    """
    m = Metrics()
    pnls = np.asarray(trade_pnls, dtype=float)
    m.trades = int(pnls.size)
    if pnls.size == 0:
        return m

    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    m.wins = int(wins.size)
    m.losses = int(losses.size)
    m.win_rate = round(m.wins / m.trades, 6) if m.trades else 0.0
    m.avg_winner = float(wins.mean()) if wins.size else 0.0
    m.avg_loser = float(losses.mean()) if losses.size else 0.0
    m.gross_profit = float(wins.sum()) if wins.size else 0.0
    m.gross_loss = float(-losses.sum()) if losses.size else 0.0
    m.profit_factor = round(m.gross_profit / m.gross_loss, 6) if m.gross_loss > 0 else float("inf")
    m.expectancy = float(pnls.mean())

    equity = starting_equity + np.cumsum(pnls)
    equity = np.concatenate([[starting_equity], equity])
    m.total_return = float(equity[-1] - starting_equity)
    m.max_drawdown, m.max_drawdown_pct = _max_drawdown(equity)

    rets = np.asarray(trade_returns_pct, dtype=float) if trade_returns_pct is not None \
        else pnls / starting_equity
    m.avg_return_pct = float(rets.mean()) if rets.size else 0.0
    m.return_std_pct = float(rets.std(ddof=1)) if rets.size > 1 else 0.0
    if rets.size > 1 and m.return_std_pct > 0:
        m.sharpe = float(m.avg_return_pct / m.return_std_pct * math.sqrt(rets.size))
        m.t_stat = float(m.avg_return_pct / (m.return_std_pct / math.sqrt(rets.size)))
        # Two-sided p-value from the exact Student-t tail (df = trades - 1).
        # The normal approximation this replaced was too generous on small
        # samples, which is exactly where a strategy is easiest to fool.
        m.p_value = _stats.t_two_sided_p(m.t_stat, int(rets.size) - 1)
        m.extra["p_value_backend"] = _stats.backend()

    lo, hi = _bootstrap_ci(pnls)
    m.expectancy_ci_low = lo
    m.expectancy_ci_high = hi
    # Block bootstrap for serially correlated P&L; recorded alongside the
    # i.i.d. interval so a reviewer can see when dependence widens it.
    m.extra["expectancy_block_ci_low"], m.extra["expectancy_block_ci_high"] = \
        block_bootstrap_ci(pnls)
    m.extra["min_trades_for_validation"] = MIN_TRADES_FOR_VALIDATION
    m.extra["meets_min_sample"] = bool(m.trades >= MIN_TRADES_FOR_VALIDATION)
    return m



def _norm_cdf(x: float) -> float:
    return _stats.normal_cdf(x)
