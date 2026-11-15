"""Paper-trading simulation environment.

This replays a bar stream as if it were arriving in real time, generates
signals from a strategy, and simulates order fills with explicit execution
assumptions (spread, slippage, commission, next-bar-open fills).

There is no broker interface in this module and no code path that could send a
real order. A live-market-data feed can be attached later; the replay feed is
the default so the environment is testable and deterministic.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np
import pandas as pd

from pal.backtest.costs import CostModel, apply_fill
from pal.db import Database
from pal.features import compute as compute_features
from pal.strategies.spec import StrategySpec


@dataclass
class PaperExecution:
    """Execution assumptions recorded with every paper run."""

    fill_model: str = "next_bar_open"
    spread_bps: float = 2.0
    slippage_bps: float = 3.0
    commission_per_unit: float = 0.005
    starting_equity: float = 100_000.0
    quantity: float = 1.0
    # Futures P&L is quoted in points; the contract multiplier converts a price
    # move to currency. It is 1.0 for equities.
    multiplier: float = 1.0

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    @classmethod
    def from_cost(cls, cost: CostModel, *, starting_equity: float = 100_000.0,
                  quantity: float = 1.0, multiplier: float = 1.0) -> "PaperExecution":
        return cls(
            spread_bps=cost.spread_bps, slippage_bps=cost.slippage_bps,
            commission_per_unit=cost.commission_per_unit,
            starting_equity=starting_equity, quantity=quantity,
            multiplier=multiplier,
        )


@dataclass
class PaperPosition:
    direction: int
    entry_price: float
    entry_ts: str
    quantity: float
    bars_held: int = 0
    stop_level: float | None = None
    target_level: float | None = None


@dataclass
class PaperRunResult:
    run_id: str
    orders: list[dict] = field(default_factory=list)
    equity_curve: list[dict] = field(default_factory=list)
    realized_pnl: float = 0.0
    closed_trades: int = 0
    starting_equity: float = 100_000.0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "orders": self.orders,
            "equity_curve": self.equity_curve,
            "realized_pnl": self.realized_pnl,
            "closed_trades": self.closed_trades,
            "starting_equity": self.starting_equity,
            "warnings": list(self.warnings),
        }


class PaperTrader:
    def __init__(self, db: Database):
        self.db = db

    def run(self, *, spec: StrategySpec, frame: pd.DataFrame, symbol: str,
            cost: CostModel, execution: PaperExecution | None = None,
            dataset_id: int | None = None, multiplier: float = 1.0) -> PaperRunResult:
        execution = execution or PaperExecution.from_cost(cost, multiplier=multiplier)
        feats = compute_features(frame, spec.required_features)
        entry_sig = spec.entry_mask(feats).to_numpy(dtype=bool)
        exit_sig = spec.exit_mask(feats).to_numpy(dtype=bool)

        ts = frame["ts"].to_numpy()
        open_ = frame["open"].to_numpy(dtype=float)
        high = frame["high"].to_numpy(dtype=float)
        low = frame["low"].to_numpy(dtype=float)
        close = frame["close"].to_numpy(dtype=float)

        direction = 1 if spec.direction >= 0 else -1
        equity = execution.starting_equity
        orders: list[dict] = []
        equity_curve: list[dict] = [{"ts": str(ts[0]), "equity": equity}]
        pos: PaperPosition | None = None
        realized = 0.0
        closed = 0

        # Structural risk levels (a feature holding a price), read at the signal
        # bar so they match the backtest engine exactly.
        stop_arr = feats[spec.stop_feature].to_numpy(dtype=float) if (
            spec.stop_feature and spec.stop_feature in feats.columns) else None
        target_arr = feats[spec.target_feature].to_numpy(dtype=float) if (
            spec.target_feature and spec.target_feature in feats.columns) else None

        def structural(spec_feature_arr, i, entry, losing_side):
            if spec_feature_arr is None:
                return None
            level = spec_feature_arr[i]
            if not np.isfinite(level) or level <= 0:
                return None
            if losing_side and ((direction > 0 and level >= entry) or
                                (direction < 0 and level <= entry)):
                return None
            if not losing_side and ((direction > 0 and level <= entry) or
                                    (direction < 0 and level >= entry)):
                return None
            return float(level)

        i = 0
        n = len(frame)
        while i < n - 1:
            if pos is None:
                if entry_sig[i]:
                    fill_ts = str(ts[i + 1])
                    raw = open_[i + 1]
                    fill = apply_fill(raw, direction, +1 if direction > 0 else -1, cost)
                    s_level = structural(stop_arr, i, fill, losing_side=True)
                    t_level = structural(target_arr, i, fill, losing_side=False)
                    if spec.stop_feature and s_level is None:
                        i += 1
                        continue  # no structural stop -> no trade (as in backtest)
                    if spec.target_feature and t_level is None:
                        i += 1
                        continue
                    if (spec.min_reward_risk is not None and s_level is not None
                            and t_level is not None):
                        risk = abs(fill - s_level)
                        reward = abs(t_level - fill)
                        if risk <= 0 or (reward / risk) < spec.min_reward_risk:
                            i += 1
                            continue
                    pos = PaperPosition(direction=direction, entry_price=fill,
                                        entry_ts=fill_ts, quantity=execution.quantity)
                    pos.stop_level = s_level
                    pos.target_level = t_level
                    orders.append({
                        "symbol": symbol, "side": "buy" if direction > 0 else "sell",
                        "quantity": execution.quantity, "signal_ts": str(ts[i]),
                        "fill_ts": fill_ts, "signal_price": float(close[i]),
                        "fill_price": round(fill, 6),
                        "slippage": round(abs(fill - raw), 6),
                        "commission": execution.commission_per_unit * execution.quantity,
                        "status": "filled", "reason": "entry",
                    })
            else:
                pos.bars_held += 1
                stop_price = pos.stop_level
                target_price = pos.target_level
                if stop_price is None and spec.stop_loss_pct:
                    stop_price = pos.entry_price * (1 - spec.stop_loss_pct * pos.direction)
                if target_price is None and spec.take_profit_pct:
                    target_price = pos.entry_price * (1 + spec.take_profit_pct * pos.direction)

                exit_raw = None
                reason = None
                if pos.direction > 0:
                    if stop_price is not None and low[i] <= stop_price:
                        exit_raw, reason = min(stop_price, open_[i]), "stop_loss"
                    elif target_price is not None and high[i] >= target_price:
                        exit_raw, reason = max(target_price, open_[i]), "take_profit"
                else:
                    if stop_price is not None and high[i] >= stop_price:
                        exit_raw, reason = max(stop_price, open_[i]), "stop_loss"
                    elif target_price is not None and low[i] <= target_price:
                        exit_raw, reason = min(target_price, open_[i]), "take_profit"
                if exit_raw is None and exit_sig[i] and i + 1 < n:
                    exit_raw, reason = open_[i + 1], "signal"
                if exit_raw is None and pos.bars_held >= spec.max_hold_bars:
                    exit_raw, reason = close[i], "max_hold"

                if exit_raw is not None:
                    side = -1 if pos.direction > 0 else +1
                    fill = apply_fill(exit_raw, pos.direction, side, cost)
                    gross = ((fill - pos.entry_price) * pos.direction * pos.quantity
                             * execution.multiplier)
                    commission = execution.commission_per_unit * pos.quantity * 2
                    net = gross - commission
                    realized += net
                    closed += 1
                    equity += net
                    orders.append({
                        "symbol": symbol,
                        "side": "sell" if pos.direction > 0 else "buy",
                        "quantity": pos.quantity, "signal_ts": str(ts[i]),
                        "fill_ts": str(ts[i]), "signal_price": float(close[i]),
                        "fill_price": round(fill, 6),
                        "slippage": round(abs(fill - exit_raw), 6),
                        "commission": execution.commission_per_unit * pos.quantity,
                        "status": "filled", "reason": reason,
                        "net_pnl": round(net, 6),
                    })
                    equity_curve.append({"ts": str(ts[i]), "equity": round(equity, 4)})
                    pos = None
            i += 1

        # Mark any open position to the final close (unrealised, not counted as closed).
        if pos is not None:
            mark = close[-1]
            unreal = ((mark - pos.entry_price) * pos.direction * pos.quantity
                      * execution.multiplier)
            orders.append({
                "symbol": symbol, "side": "mark", "quantity": pos.quantity,
                "signal_ts": str(ts[-1]), "fill_ts": None,
                "signal_price": float(mark), "fill_price": None, "slippage": None,
                "commission": 0.0, "status": "open", "reason": "mark_to_market",
                "unrealized_pnl": round(unreal, 6),
            })

        run_id = f"paper_{uuid.uuid4().hex[:16]}"
        from pal.data.float_pit import float_backtest_warning
        warning = float_backtest_warning(frame, spec.required_features)
        self._persist(run_id, spec, dataset_id, execution, equity_curve, orders,
                      float_warning=warning)
        return PaperRunResult(run_id=run_id, orders=orders, equity_curve=equity_curve,
                              realized_pnl=round(realized, 6), closed_trades=closed,
                              starting_equity=execution.starting_equity,
                              warnings=[warning] if warning else [])

    def _persist(self, run_id, spec, dataset_id, execution, equity_curve, orders,
                 float_warning: str | None = None) -> None:
        payload = execution.to_dict()
        payload["mode"] = "historical_replay"
        if float_warning:
            payload["float_warning"] = float_warning
            payload["float_point_in_time"] = False
        with self.db.connect() as conn:
            cur = conn.execute(
                """INSERT INTO paper_runs
                   (run_id, strategy_key, strategy_version, dataset_id, starting_equity,
                    equity_json, execution_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (run_id, spec.key, 0, dataset_id, execution.starting_equity,
                 json.dumps(equity_curve), json.dumps(payload)),
            )
            paper_run_id = cur.lastrowid
            conn.executemany(
                """INSERT INTO paper_orders
                   (paper_run_id, symbol, side, quantity, signal_ts, fill_ts,
                    signal_price, fill_price, slippage, commission, status, reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                [(paper_run_id, o["symbol"], o["side"], o["quantity"], o["signal_ts"],
                  o["fill_ts"], o["signal_price"], o["fill_price"], o["slippage"],
                  o["commission"], o["status"], o["reason"]) for o in orders],
            )

    def list_runs(self, *, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "SELECT id, run_id, strategy_key, starting_equity, equity_json, status, "
            "started_at, updated_at FROM paper_runs ORDER BY started_at DESC LIMIT ?",
            (limit,))
        out = []
        for r in rows:
            d = dict(r)
            try:
                eq = json.loads(d.pop("equity_json") or "[]")
            except ValueError:
                eq = []
            d["last_equity"] = eq[-1]["equity"] if eq else d["starting_equity"]
            d["points"] = len(eq)
            out.append(d)
        return out

    def run_detail(self, run_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM paper_runs WHERE run_id=?", (run_id,))
        if not row:
            return None
        d = dict(row)
        try:
            d["equity_curve"] = json.loads(d.pop("equity_json") or "[]")
        except ValueError:
            d["equity_curve"] = []
        try:
            d["execution"] = json.loads(d.pop("execution_json") or "{}")
        except ValueError:
            d["execution"] = {}
        orders = self.db.query(
            "SELECT symbol, side, quantity, signal_ts, fill_ts, signal_price, fill_price, "
            "slippage, commission, status, reason FROM paper_orders "
            "WHERE paper_run_id=? ORDER BY id", (row["id"],))
        d["orders"] = [dict(o) for o in orders]
        return d

    def performance(self) -> dict:
        """Aggregate paper-trading performance across runs."""
        runs = self.list_runs(limit=1000)
        total_start = sum(r["starting_equity"] for r in runs)
        total_last = sum(r["last_equity"] for r in runs)
        return {
            "runs": len(runs),
            "total_starting_equity": round(total_start, 2),
            "total_current_equity": round(total_last, 2),
            "total_return_pct": round((total_last - total_start) / total_start * 100, 4)
            if total_start else 0.0,
        }


def portfolio_exposure(run_details: list[dict]) -> dict:
    """Portfolio exposure and correlated-risk analysis across paper runs.

    Concurrency is approximated from the entry/exit timestamps of the orders in
    each run: two runs that hold positions over the same window are exposed to
    correlated risk even if they are different strategies.
    """
    windows = []
    for detail in run_details:
        fills = [o for o in detail.get("orders", [])
                 if o.get("status") == "filled" and o.get("fill_ts")]
        if not fills:
            continue
        starts = [o["fill_ts"] for o in fills]
        windows.append({
            "run_id": detail.get("run_id"),
            "strategy_key": detail.get("strategy_key"),
            "first_fill": min(starts),
            "last_fill": max(starts),
            "orders": len(fills),
        })

    # Overlapping windows = simultaneous market exposure.
    overlaps = 0
    for i in range(len(windows)):
        for j in range(i + 1, len(windows)):
            a, b = windows[i], windows[j]
            if a["first_fill"] <= b["last_fill"] and b["first_fill"] <= a["last_fill"]:
                overlaps += 1
    return {
        "runs_with_positions": len(windows),
        "simultaneous_position_pairs": overlaps,
        "max_orders_in_one_run": max((w["orders"] for w in windows), default=0),
        "note": (
            "Approximate concurrency from order timestamps. Overlapping windows "
            "imply correlated exposure even across different strategies."
        ),
    }

