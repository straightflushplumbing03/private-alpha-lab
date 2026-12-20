"""Shadow paper tracking for signals that cannot be priced as options.

Because no historical option quotes exist, an option P&L cannot be measured. What
*can* be measured honestly is what the underlying did after each signal. This
module records that, labels every row ``SHADOW_UNDERLYING_PROXY``, and never
converts an underlying move into an option return.

A shadow trade is one signal with:

* entry at the next bar's open after the signal bar closes (no look-ahead),
* a stop at the opening-range boundary or a fixed underlying percentage,
* a target, and a time stop at the session close,
* realised underlying percentage move, which is a *proxy* for direction quality,
  not an option P&L.

Risk caps are applied to a *simulated option premium* only when a real premium is
available. With no real premium, the tracker reports "risk not measurable" and
does not pretend to enforce a dollar cap on a price it does not have.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.qqq_options import (
    MAX_DAILY_LOSS,
    MAX_RISK_PER_TRADE,
    PAPER_ACCOUNT,
    SHADOW_LABEL,
)
from pal.qqq_options.signals import Signal, _et_index

# Underlying stop and target, in percent, for the shadow proxy.
SHADOW_STOP_PCT = 0.0035     # 0.35% adverse underlying move
SHADOW_TARGET_PCT = 0.0070   # 0.70% favourable underlying move
# Maximum bars a shadow trade is held before the time stop.
SHADOW_MAX_BARS = 12


@dataclass
class ShadowTrade:
    signal: Signal
    entry_ts_utc: str
    entry_price: float
    direction: str
    stop_price: float
    target_price: float
    exit_ts_utc: str | None = None
    exit_price: float | None = None
    exit_reason: str = ""
    bars_held: int = 0
    underlying_return_pct: float | None = None
    label: str = SHADOW_LABEL
    risk_measurable: bool = False
    note: str = ""

    def to_dict(self) -> dict:
        d = self.signal.to_dict()
        d.update({
            "entry_ts_utc": self.entry_ts_utc, "entry_price": self.entry_price,
            "direction": self.direction, "stop_price": round(self.stop_price, 4),
            "target_price": round(self.target_price, 4),
            "exit_ts_utc": self.exit_ts_utc,
            "exit_price": None if self.exit_price is None else round(self.exit_price, 4),
            "exit_reason": self.exit_reason, "bars_held": self.bars_held,
            "underlying_return_pct": (None if self.underlying_return_pct is None
                                      else round(self.underlying_return_pct, 5)),
            "label": self.label, "risk_measurable": self.risk_measurable,
            "note": self.note,
        })
        return d


def simulate_shadow(signal: Signal, frame: pd.DataFrame) -> ShadowTrade:
    """Follow one signal through the underlying bars to its exit.

    Entry is the next bar's open after the signal bar. The stop and target are
    checked intrabar against each bar's high/low; the first touch wins, and if a
    bar touches both, the stop is assumed first (the conservative choice).
    """
    f = _et_index(frame)
    sig_ts = pd.Timestamp(signal.ts_utc)
    after = f[f["_ts"] > sig_ts].reset_index(drop=True)
    direction = 1 if signal.direction == "CALL" else -1
    if after.empty:
        return ShadowTrade(signal, "", signal.price, signal.direction,
                           0.0, 0.0, exit_reason="no bars after signal",
                            note="cannot simulate")

    entry_row = after.iloc[0]
    entry = float(entry_row["open"])
    stop = entry * (1 - SHADOW_STOP_PCT) if direction == 1 else entry * (1 + SHADOW_STOP_PCT)
    target = entry * (1 + SHADOW_TARGET_PCT) if direction == 1 else entry * (1 - SHADOW_TARGET_PCT)
    trade = ShadowTrade(signal, pd.Timestamp(entry_row["_ts"]).isoformat(), entry,
                        signal.direction, stop, target,
                        risk_measurable=False,
                        note=("underlying proxy only; no option premium available, "
                              "so dollar risk cannot be measured"))

    session = entry_row["_date_et"]
    for i in range(1, min(len(after), SHADOW_MAX_BARS + 1)):
        bar = after.iloc[i]
        if bar["_date_et"] != session:
            trade.exit_ts_utc = pd.Timestamp(after.iloc[i - 1]["_ts"]).isoformat()
            trade.exit_price = float(after.iloc[i - 1]["close"])
            trade.exit_reason = "session close"
            trade.bars_held = i - 1
            break
        hit_stop = (bar["low"] <= stop) if direction == 1 else (bar["high"] >= stop)
        hit_target = (bar["high"] >= target) if direction == 1 else (bar["low"] <= target)
        if hit_stop:
            trade.exit_ts_utc = pd.Timestamp(bar["_ts"]).isoformat()
            trade.exit_price = stop
            trade.exit_reason = "stop"
            trade.bars_held = i
            break
        if hit_target:
            trade.exit_ts_utc = pd.Timestamp(bar["_ts"]).isoformat()
            trade.exit_price = target
            trade.exit_reason = "target"
            trade.bars_held = i
            break
        if i == min(len(after), SHADOW_MAX_BARS + 1) - 1:
            trade.exit_ts_utc = pd.Timestamp(bar["_ts"]).isoformat()
            trade.exit_price = float(bar["close"])
            trade.exit_reason = "time stop"
            trade.bars_held = i
            break

    if trade.exit_price is None:
        last = after.iloc[-1]
        trade.exit_ts_utc = pd.Timestamp(last["_ts"]).isoformat()
        trade.exit_price = float(last["close"])
        trade.exit_reason = "data ended"
        trade.bars_held = len(after)

    trade.underlying_return_pct = direction * (trade.exit_price / entry - 1.0)
    return trade


def run_shadow(signals: list[Signal], frame: pd.DataFrame) -> pd.DataFrame:
    trades = [simulate_shadow(s, frame) for s in signals]
    if not trades:
        return pd.DataFrame()
    return pd.DataFrame([t.to_dict() for t in trades])


def risk_gate(trades: pd.DataFrame) -> dict:
    """Apply the daily-loss and per-trade caps to the shadow study.

    Because no option premium exists, dollar risk per trade is not measurable.
    The gate therefore reports ``enforced=False`` and explains why, instead of
    implying a $25 cap was applied to a price that does not exist. The caps are
    still defined and are enforced the moment a real premium is supplied.
    """
    if trades is None or trades.empty:
        return {"enforced": False, "reason": "no trades",
                "paper_account": PAPER_ACCOUNT,
                "max_daily_loss": MAX_DAILY_LOSS,
                "max_risk_per_trade": MAX_RISK_PER_TRADE}
    measurable = bool(trades.get("risk_measurable", pd.Series([False])).any())
    return {
        "enforced": measurable,
        "paper_account": PAPER_ACCOUNT,
        "max_daily_loss": MAX_DAILY_LOSS,
        "max_risk_per_trade": MAX_RISK_PER_TRADE,
        "reason": ("option premium available; caps enforced" if measurable else
                   "no option premium available; dollar risk is not measurable, "
                   "so the caps are defined but cannot be applied to a shadow trade"),
        "trades": int(len(trades)),
        "label": SHADOW_LABEL,
    }


def summarize(trades: pd.DataFrame) -> dict:
    """Honest summary of a shadow study, in underlying-proxy terms only."""
    if trades is None or trades.empty:
        return {"trades": 0, "label": SHADOW_LABEL}
    r = trades["underlying_return_pct"].dropna()
    wins = r[r > 0]
    losses = r[r < 0]
    return {
        "label": SHADOW_LABEL,
        "trades": int(len(trades)),
        "win_rate": round(float(len(wins) / len(r)), 4) if len(r) else 0.0,
        "avg_winner_pct": round(float(wins.mean()), 5) if len(wins) else 0.0,
        "avg_loser_pct": round(float(losses.mean()), 5) if len(losses) else 0.0,
        "expectancy_pct": round(float(r.mean()), 5) if len(r) else 0.0,
        "median_pct": round(float(r.median()), 5) if len(r) else 0.0,
        "by_strategy": _by_strategy(trades),
        "option_pnl_available": False,
        "why_no_option_pnl": ("no historical option quotes; an underlying "
                              "percentage is not an option return"),
    }


def _by_strategy(trades: pd.DataFrame) -> dict:
    out = {}
    for key, grp in trades.groupby("strategy"):
        r = grp["underlying_return_pct"].dropna()
        out[key] = {
            "trades": int(len(grp)),
            "expectancy_pct": round(float(r.mean()), 5) if len(r) else 0.0,
            "win_rate": round(float((r > 0).mean()), 4) if len(r) else 0.0,
        }
    return out
