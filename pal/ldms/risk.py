"""LDMS simulated risk management.

Configurable research defaults for position sizing and session limits. Nothing
here places an order: it produces the size and the allow/deny decision that a
backtest or paper-trading loop applies.

The defaults mirror the research plan (0.25%-0.50% risk per trade, at most three
trades per session, a 2R daily loss limit, stop after two consecutive losses,
minimum 2:1 planned reward/risk). They are starting points to be tested, not
proven optimal settings.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RiskLimits:
    risk_per_trade_pct: float = 0.005          # 0.50% of equity
    max_trades_per_session: int = 3
    daily_loss_limit_r: float = 2.0            # stop after losing 2R in a day
    max_consecutive_losses: int = 2
    min_reward_risk: float = 2.0
    max_position_notional_pct: float = 0.10    # cap a position at 10% of equity
    allow_averaging_down: bool = False
    allow_widening_stop: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class SessionState:
    trades: int = 0
    realized_r: float = 0.0
    consecutive_losses: int = 0
    stopped: bool = False
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def position_size(*, equity: float, entry: float, stop: float,
                  limits: RiskLimits | None = None,
                  max_liquidity_notional: float | None = None) -> dict:
    """Size a position from entry, stop, equity and risk percentage.

    Returns ``quantity`` and the risk in currency. When
    ``max_liquidity_notional`` is given (a liquidity/ADV cap), the size is
    reduced so the position cannot exceed it.
    """
    limits = limits or RiskLimits()
    risk_per_unit = abs(entry - stop)
    if risk_per_unit <= 0 or equity <= 0:
        return {"quantity": 0.0, "risk": 0.0, "reason": "invalid entry/stop"}
    risk_budget = equity * limits.risk_per_trade_pct
    qty = risk_budget / risk_per_unit
    notional = qty * entry
    cap = equity * limits.max_position_notional_pct
    reason = "ok"
    if notional > cap:
        qty = cap / entry
        notional = cap
        reason = "capped by max position notional"
    if max_liquidity_notional is not None and notional > max_liquidity_notional:
        qty = max_liquidity_notional / entry
        notional = max_liquidity_notional
        reason = "capped by liquidity/ADV"
    return {"quantity": round(qty, 6), "notional": round(notional, 2),
            "risk": round(qty * risk_per_unit, 2),
            "risk_per_unit": round(risk_per_unit, 6), "reason": reason}


def volatility_adjusted_size(*, equity: float, entry: float, atr_value: float,
                             atr_multiple: float = 2.0,
                             limits: RiskLimits | None = None) -> dict:
    """Volatility-adjusted sizing: stop placed ``atr_multiple`` ATRs away.

    Provided for research comparison against fixed-risk sizing.
    """
    if atr_value <= 0:
        return {"quantity": 0.0, "reason": "invalid ATR"}
    stop = entry - atr_multiple * atr_value
    out = position_size(equity=equity, entry=entry, stop=stop, limits=limits)
    out["stop"] = round(stop, 6)
    out["sizing"] = "volatility_adjusted"
    return out


def check_trade(*, planned_rr: float, state: SessionState,
                limits: RiskLimits | None = None) -> dict:
    """Decide whether a new trade is allowed under the session limits."""
    limits = limits or RiskLimits()
    reasons = []
    if state.stopped:
        reasons.append("session stopped")
    if state.trades >= limits.max_trades_per_session:
        reasons.append("max trades per session reached")
    if state.consecutive_losses >= limits.max_consecutive_losses:
        reasons.append("max consecutive losses reached")
    if state.realized_r <= -limits.daily_loss_limit_r:
        reasons.append("daily loss limit reached")
    if planned_rr < limits.min_reward_risk:
        reasons.append(f"planned reward/risk {planned_rr:.2f} below minimum "
                       f"{limits.min_reward_risk:.2f}")
    allowed = not reasons
    return {"allowed": allowed, "reasons": reasons,
            "note": ("Simulated limits only. No averaging down, no widening "
                     "stops; a stopped session stays stopped.")}


def record_result(state: SessionState, *, r_multiple: float) -> SessionState:
    """Advance the session state with a completed trade's R result."""
    state.trades += 1
    state.realized_r += r_multiple
    if r_multiple < 0:
        state.consecutive_losses += 1
    else:
        state.consecutive_losses = 0
    return state
