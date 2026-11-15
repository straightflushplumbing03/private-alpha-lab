"""Event-driven backtest engine.

Execution model (deliberately conservative, no look-ahead):

* Signals are evaluated on a completed bar.
* Entries and condition-based exits fill at the *next* bar's open, after
  applying spread and slippage.
* Protective stop-loss and take-profit levels are checked intrabar against the
  bar's high/low and fill at the level (or the bar open if gapped through).
* Positions are closed at ``max_hold_bars`` regardless.

The engine is long/short symmetric and works identically for equities and
futures; only the cost model changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.backtest.costs import CostModel, apply_fill
from pal.data.float_pit import FLOAT_NOT_POINT_IN_TIME, float_backtest_warning
from pal.backtest.metrics import Metrics, compute as compute_metrics
from pal.strategies.spec import StrategySpec


@dataclass
class Trade:
    symbol: str
    entry_ts: str
    exit_ts: str
    entry_price: float
    exit_price: float
    quantity: float
    direction: int
    gross_pnl: float
    net_pnl: float
    cost: float
    return_pct: float
    bars_held: int
    exit_reason: str
    segment: str = "full"

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class BacktestResult:
    trades: list[Trade] = field(default_factory=list)
    metrics: Metrics = field(default_factory=Metrics)
    equity_curve: list[dict] = field(default_factory=list)
    starting_equity: float = 100_000.0
    symbol: str = ""
    warnings: list[str] = field(default_factory=list)

    def trade_dicts(self) -> list[dict]:
        return [t.to_dict() for t in self.trades]


def run_backtest(frame: pd.DataFrame, features: pd.DataFrame, spec: StrategySpec,
                 cost: CostModel, *, symbol: str = "", starting_equity: float = 100_000.0,
                 segment: str = "full", multiplier: float = 1.0,
                 entry_delay: int = 0) -> BacktestResult:
    """Run a backtest. ``entry_delay`` postpones the entry fill by that many
    extra bars beyond the default next-bar open, to model execution latency.
    """
    if frame.empty:
        return BacktestResult(symbol=symbol, starting_equity=starting_equity)

    n = len(frame)
    ts = frame["ts"].to_numpy()
    open_ = frame["open"].to_numpy(dtype=float)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)

    entry_sig = spec.entry_mask(features).to_numpy(dtype=bool)
    exit_sig = spec.exit_mask(features).to_numpy(dtype=bool)
    direction = 1 if spec.direction >= 0 else -1

    # Structural risk levels: a feature column holding a *price*. Read at the
    # entry-signal bar (known before the fill), never at the fill bar.
    stop_arr = None
    if spec.stop_feature:
        if spec.stop_feature not in features.columns:
            raise KeyError(f"stop_feature not computed: {spec.stop_feature}")
        stop_arr = features[spec.stop_feature].to_numpy(dtype=float)
    target_arr = None
    if spec.target_feature:
        if spec.target_feature not in features.columns:
            raise KeyError(f"target_feature not computed: {spec.target_feature}")
        target_arr = features[spec.target_feature].to_numpy(dtype=float)

    trades: list[Trade] = []
    equity_curve: list[dict] = []

    i = 0
    while i < n - 1:
        if not entry_sig[i]:
            i += 1
            continue

        entry_idx = i + 1 + entry_delay
        if entry_idx >= n:
            break
        entry_raw = open_[entry_idx]
        if not np.isfinite(entry_raw) or entry_raw <= 0:
            i += 1
            continue

        entry_price = apply_fill(entry_raw, direction, +1 if direction > 0 else -1, cost)

        # Resolve stop/target: structural level if configured, else percentage.
        stop_price = None
        target_price = None
        if stop_arr is not None:
            level = stop_arr[i]
            if not np.isfinite(level) or level <= 0:
                i += 1
                continue  # no structural stop known -> no trade
            # A structural stop must sit on the losing side of the fill.
            if direction > 0 and level >= entry_price:
                i += 1
                continue
            if direction < 0 and level <= entry_price:
                i += 1
                continue
            stop_price = level
        else:
            stop = spec.stop_loss_pct
            stop_price = entry_price * (1 - stop) if (stop and direction > 0) else (
                entry_price * (1 + stop) if stop else None)
        if target_arr is not None:
            level = target_arr[i]
            if not np.isfinite(level) or level <= 0:
                i += 1
                continue  # no liquidity target known -> no trade
            if direction > 0 and level <= entry_price:
                i += 1
                continue
            if direction < 0 and level >= entry_price:
                i += 1
                continue
            target_price = level
        else:
            target = spec.take_profit_pct
            target_price = entry_price * (1 + target) if (target and direction > 0) else (
                entry_price * (1 - target) if target else None)

        # Planned reward/risk gate: skip the trade when the target does not
        # justify the risk. Uses levels already known at the signal bar.
        if (spec.min_reward_risk is not None and stop_price is not None
                and target_price is not None):
            risk = abs(entry_price - stop_price)
            reward = abs(target_price - entry_price)
            if risk <= 0 or (reward / risk) < spec.min_reward_risk:
                i += 1
                continue

        exit_idx = None
        exit_price = None
        reason = None
        last = min(n - 1, entry_idx + spec.max_hold_bars)

        j = entry_idx
        while j <= last:
            hi, lo = high[j], low[j]
            if direction > 0:
                if stop_price is not None and lo <= stop_price:
                    exit_idx, exit_price, reason = j, min(stop_price, open_[j]), "stop_loss"
                    break
                if target_price is not None and hi >= target_price:
                    exit_idx, exit_price, reason = j, max(target_price, open_[j]), "take_profit"
                    break
            else:
                if stop_price is not None and hi >= stop_price:
                    exit_idx, exit_price, reason = j, max(stop_price, open_[j]), "stop_loss"
                    break
                if target_price is not None and lo <= target_price:
                    exit_idx, exit_price, reason = j, min(target_price, open_[j]), "take_profit"
                    break
            if exit_sig[j] and j + 1 <= n - 1:
                exit_idx = j + 1
                exit_price = open_[j + 1]
                reason = "signal"
                break
            if j == last:
                exit_idx = j
                exit_price = close[j]
                reason = "max_hold"
                break
            j += 1

        if exit_idx is None:
            break

        exit_fill = apply_fill(exit_price, direction, -1 if direction > 0 else +1, cost)
        qty = 1.0
        # Futures P&L is quoted in points; the contract multiplier converts a
        # price move into currency. It is 1.0 for equities.
        gross = (exit_fill - entry_price) * direction * qty * multiplier
        commission = cost.commission_per_unit * qty * 2
        net = gross - commission
        ret_pct = (exit_fill / entry_price - 1.0) * direction

        trades.append(Trade(
            symbol=symbol or "?",
            entry_ts=str(ts[entry_idx]), exit_ts=str(ts[exit_idx]),
            entry_price=round(entry_price, 6), exit_price=round(exit_fill, 6),
            quantity=qty, direction=direction,
            gross_pnl=round(gross, 6), net_pnl=round(net, 6),
            cost=round(commission, 6), return_pct=round(ret_pct, 8),
            bars_held=int(exit_idx - entry_idx), exit_reason=reason or "unknown",
            segment=segment,
        ))

        # No overlapping positions: resume scanning after the exit.
        i = exit_idx + 1

    pnls = [t.net_pnl for t in trades]
    rets = [t.return_pct for t in trades]
    metrics = compute_metrics(pnls, trade_returns_pct=rets, starting_equity=starting_equity)
    total_cost = sum(t.cost for t in trades)
    gross = sum(abs(t.gross_pnl) for t in trades)
    metrics.extra["cost_drag"] = round(total_cost / gross, 6) if gross > 0 else 0.0

    eq = starting_equity
    equity_curve.append({"ts": str(ts[0]), "equity": eq})
    for t in trades:
        eq += t.net_pnl
        equity_curve.append({"ts": t.exit_ts, "equity": round(eq, 4)})

    warning = float_backtest_warning(frame, spec.required_features)
    warnings: list[str] = []
    if warning:
        warnings.append(warning)
        metrics.extra["float_warning"] = FLOAT_NOT_POINT_IN_TIME
        metrics.extra["float_point_in_time"] = False
    return BacktestResult(trades=trades, metrics=metrics, equity_curve=equity_curve,
                          starting_equity=starting_equity, symbol=symbol,
                          warnings=warnings)
