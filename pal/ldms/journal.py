"""LDMS signal journal.

Records every LDMS setup the detectors produce — taken or skipped — so the
research keeps the setups the risk rules rejected, not only the trades. This is
what makes "no trade" and "skipped on reward/risk" decisions auditable.

The journal replays the same entry mask and the same structural
stop/target/reward-risk logic the backtest engine uses, so a recorded "taken"
signal matches a backtest trade and a recorded "skipped" signal explains why no
trade appeared. It never places an order.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from pal.db import Database
from pal.strategies.spec import StrategySpec


def _levels_at(spec: StrategySpec, feats: pd.DataFrame, i: int, entry: float,
               direction: int) -> tuple[float | None, float | None, float | None]:
    """Resolve stop, target and planned reward/risk at signal bar ``i``."""
    stop = target = rr = None
    if spec.stop_feature and spec.stop_feature in feats.columns:
        s = feats[spec.stop_feature].iloc[i]
        if np.isfinite(s) and s > 0 and ((direction > 0 and s < entry) or
                                          (direction < 0 and s > entry)):
            stop = float(s)
    elif spec.stop_loss_pct:
        stop = entry * (1 - spec.stop_loss_pct) if direction > 0 else entry * (1 + spec.stop_loss_pct)
    if spec.target_feature and spec.target_feature in feats.columns:
        t = feats[spec.target_feature].iloc[i]
        if np.isfinite(t) and t > 0 and ((direction > 0 and t > entry) or
                                          (direction < 0 and t < entry)):
            target = float(t)
    elif spec.take_profit_pct:
        target = entry * (1 + spec.take_profit_pct) if direction > 0 else entry * (1 - spec.take_profit_pct)
    if stop is not None and target is not None and entry != stop:
        rr = abs(target - entry) / abs(entry - stop)
    return stop, target, rr


def journal_from_strategy(db: Database, *, dataset_id: int, symbol: str,
                          spec: StrategySpec, frame: pd.DataFrame,
                          feats: pd.DataFrame, environment: str | None = None,
                          score: float | None = None,
                          classification: str | None = None,
                          decision_override: str | None = None) -> dict:
    """Record every signal bar for ``spec`` into ``ldms_signals``.

    Returns counts of taken and skipped signals. Signals whose structural stop
    or target is missing, on the wrong side, or below the minimum reward/risk
    are recorded as skipped with the reason.
    """
    direction = 1 if spec.direction >= 0 else -1
    entry_mask = spec.entry_mask(feats).to_numpy(dtype=bool)
    open_ = frame["open"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    n = len(frame)
    taken = skipped = 0
    rows = []
    i = 0
    while i < n - 1:
        if not entry_mask[i]:
            i += 1
            continue
        entry = open_[i + 1]
        if not np.isfinite(entry) or entry <= 0:
            i += 1
            continue
        stop, target, rr = _levels_at(spec, feats, i, entry, direction)
        decision = "trade"
        reason = "setup complete"
        if stop is None:
            decision, reason = "skip", "no structural stop"
        elif target is None:
            decision, reason = "skip", "no liquidity target"
        elif spec.min_reward_risk is not None and (rr is None or rr < spec.min_reward_risk):
            decision, reason = "skip", f"reward/risk {rr:.2f} below {spec.min_reward_risk:.2f}" if rr else "reward/risk unknown"
        if decision_override:
            decision, reason = decision_override, "override"
        if decision == "trade":
            taken += 1
        else:
            skipped += 1
        rows.append((str(ts[i]), dataset_id, symbol, spec.key, spec.family, direction,
                     environment, score, classification, decision,
                     float(entry), stop, target, rr,
                     json.dumps({"reason": reason, "bar_index": int(i)})))
        i += 1
    if rows:
        db.executemany(
            "INSERT INTO ldms_signals (ts, dataset_id, symbol, strategy_key, family, "
            "direction, environment, score, classification, decision, entry_price, "
            "stop_price, target_price, planned_rr, detail_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return {"recorded": len(rows), "taken": taken, "skipped": skipped,
            "strategy_key": spec.key}


def list_signals(db: Database, *, limit: int = 100,
                 strategy_key: str | None = None) -> list[dict]:
    """Return recent journal entries, newest first."""
    if strategy_key:
        rows = db.query(
            "SELECT * FROM ldms_signals WHERE strategy_key = ? "
            "ORDER BY id DESC LIMIT ?", (strategy_key, limit))
    else:
        rows = db.query(
            "SELECT * FROM ldms_signals ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def summary(db: Database) -> dict:
    """Counts of journaled signals by decision."""
    rows = db.query(
        "SELECT decision, COUNT(*) AS n FROM ldms_signals GROUP BY decision")
    by_decision = {r["decision"]: r["n"] for r in rows}
    total = sum(by_decision.values())
    return {"total": total, "by_decision": by_decision,
            "note": ("Skipped signals are kept on purpose: they show why the risk "
                     "rules rejected a setup, which is research evidence.")}
