"""Research validation, forward-paper evaluation, promotion, and retirement.

Three different decisions, kept apart on purpose:

* Research validation is the existing ``validated()`` rule. Its thresholds are
  not changed here. Passing it enrolls a candidate in forward paper trading.
* The forward window is 60 trading sessions to the first mark and 90 to
  completion. Reaching either mark is an evaluation milestone. It does not
  validate the strategy and it does not promote it.
* Promotion requires research validation, a completed 90-session window, and
  forward expectancy that is still positive and has not decayed versus the
  backtest. The critic can block promotion. It cannot relax validation.
* Retirement removes a name from the forward book when forward results decay.
  The hypothesis and the experiment rows stay. A later, different experiment
  may enroll again. The same experiment cannot re-enroll after retirement.
"""
from __future__ import annotations

import json
from typing import Any

from pal.ranking import score_experiment, validated

WINDOW_MIN_DAYS = 60
WINDOW_TARGET_DAYS = 90
DECAY_MIN_TRADES = 8
DECAY_RATIO = 0.5

# Completion of the window is not one of these.
PROMOTION_STATES = {"promoted"}
OPEN_STATES = {"forward_paper", "window_min_met", "window_complete", "promoted"}


def passes_research_validation(experiment: dict) -> bool:
    """True only when the existing ranking rule says validated.

    This does not read the forward window and does not lower the rule.
    """
    ranked = score_experiment(experiment)
    return bool(validated([ranked]))


def decay_reason(*, forward_trades: int, forward_expectancy: float | None,
                 backtest_expectancy: float | None) -> str | None:
    """Why a forward book should be retired, or None if it should not.

    Decay is a forward-performance rule. It is not a change to backtest
    validation thresholds.
    """
    if forward_trades < DECAY_MIN_TRADES or forward_expectancy is None:
        return None
    if forward_expectancy <= 0:
        return "forward expectancy is not positive"
    if backtest_expectancy is not None and backtest_expectancy > 0:
        if forward_expectancy < DECAY_RATIO * backtest_expectancy:
            return "forward expectancy fell below half the backtest expectancy"
    return None


def evaluate_progress(*, research_validated: bool, trading_days: int,
                      forward_trades: int, forward_expectancy: float | None,
                      backtest_expectancy: float | None,
                      critic_rejects: bool = False) -> dict[str, Any]:
    """Decide the lifecycle state from research validation and forward evidence.

    ``window_complete`` means 90 trading sessions have been observed. That is a
    milestone. Promotion is a further step, and a critic rejection leaves the
    row on the milestone instead of promoting it.
    """
    trading_days = max(0, int(trading_days))
    reason = decay_reason(
        forward_trades=forward_trades,
        forward_expectancy=forward_expectancy,
        backtest_expectancy=backtest_expectancy,
    )
    window_min_met = trading_days >= WINDOW_MIN_DAYS
    window_complete = trading_days >= WINDOW_TARGET_DAYS
    notes: list[str] = []
    if not research_validated:
        return {
            "state": "not_enrolled",
            "promoted": False,
            "retired": False,
            "window_min_met": window_min_met,
            "window_complete": window_complete,
            "milestone_only": False,
            "reasons": ["research validation has not passed; forward paper does not start"],
        }
    if reason:
        return {
            "state": "retired",
            "promoted": False,
            "retired": True,
            "window_min_met": window_min_met,
            "window_complete": window_complete,
            "milestone_only": False,
            "reasons": [reason],
        }
    if window_complete:
        forward_ok = forward_expectancy is not None and forward_expectancy > 0
        if forward_ok and not critic_rejects:
            notes.append(
                "research validation passed, the 90-session window is complete, "
                "and forward expectancy is still positive"
            )
            state = "promoted"
            promoted = True
        else:
            state = "window_complete"
            promoted = False
            notes.append(
                "90-session window completed; this is an evaluation milestone, "
                "not validation and not promotion"
            )
            if critic_rejects:
                notes.append("the critic rejected promotion")
            elif not forward_ok:
                notes.append("forward expectancy is not positive, so the book stays unpromoted")
        return {
            "state": state,
            "promoted": promoted,
            "retired": False,
            "window_min_met": True,
            "window_complete": True,
            "milestone_only": not promoted,
            "reasons": notes,
        }
    if window_min_met:
        notes.append("60-session mark reached; the 90-session window is still open")
        state = "window_min_met"
    else:
        notes.append("inside the forward paper window")
        state = "forward_paper"
    return {
        "state": state,
        "promoted": False,
        "retired": False,
        "window_min_met": window_min_met,
        "window_complete": False,
        "milestone_only": window_min_met,
        "reasons": notes,
    }


class LifecycleBook:
    """Append and update forward-evaluation rows. Rows are not deleted."""

    def __init__(self, db):
        self.db = db

    def list_rows(self, *, limit: int = 200) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM quantum_lifecycle ORDER BY id DESC LIMIT ?", (limit,))
        return [self._decode(r) for r in rows]

    def get(self, row_id: int) -> dict | None:
        row = self.db.query_one("SELECT * FROM quantum_lifecycle WHERE id=?", (row_id,))
        return self._decode(row) if row else None

    def latest(self, strategy_key: str, symbol: str, interval: str) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM quantum_lifecycle WHERE strategy_key=? AND symbol=? AND interval=? "
            "ORDER BY id DESC LIMIT 1",
            (strategy_key, symbol, interval),
        )
        return self._decode(row) if row else None

    def enroll(self, *, strategy_key: str, program_key: str, symbol: str, interval: str,
               run_id: str, research_validated: bool, forward_after_ts: str,
               dataset_id: int | None = None,
               backtest_expectancy: float | None = None,
               backtest_win_rate: float | None = None,
               backtest_profit_factor: float | None = None,
               backtest_max_drawdown: float | None = None) -> dict:
        if not research_validated:
            return {"enrolled": False, "reason": "research validation has not passed"}
        current = self.latest(strategy_key, symbol, interval)
        if current and current["state"] != "retired":
            return {"enrolled": False, "reason": "already in the forward book",
                    "id": current["id"], "state": current["state"]}
        if current and current["state"] == "retired" and current.get("run_id") == run_id:
            return {"enrolled": False,
                    "reason": "this experiment was retired; the same run is not re-enrolled",
                    "id": current["id"], "state": "retired"}
        self.db.execute(
            """INSERT INTO quantum_lifecycle
               (strategy_key, program_key, symbol, interval, dataset_id, run_id, state,
                forward_after_ts, trading_days_elapsed, window_min_days, window_target_days,
                research_validated, backtest_expectancy, backtest_win_rate,
                backtest_profit_factor, backtest_max_drawdown, forward_trades,
                reasons_json, updated_at)
               VALUES (?,?,?,?,?,?, 'forward_paper', ?, 0, ?, ?, 1, ?,?,?,?, 0, ?, datetime('now'))""",
            (strategy_key, program_key, symbol, interval, dataset_id, run_id,
             forward_after_ts, WINDOW_MIN_DAYS, WINDOW_TARGET_DAYS,
             backtest_expectancy, backtest_win_rate, backtest_profit_factor,
             backtest_max_drawdown,
             json.dumps(["enrolled after research validation; forward window started"])),
        )
        row = self.latest(strategy_key, symbol, interval)
        return {"enrolled": True, "id": row["id"] if row else None, "state": "forward_paper"}

    def apply_observation(self, row_id: int, *, trading_days: int, forward_trades: int,
                          forward_expectancy: float | None,
                          forward_win_rate: float | None = None,
                          forward_profit_factor: float | None = None,
                          forward_pnl: float | None = None,
                          forward_max_drawdown: float | None = None,
                          critic_rejects: bool = False) -> dict:
        row = self.get(row_id)
        if row is None:
            raise KeyError(row_id)
        if row["state"] == "retired":
            return {"id": row_id, "state": "retired", "changed": False,
                    "reasons": ["retired rows stay retired"]}
        decision = evaluate_progress(
            research_validated=bool(row["research_validated"]),
            trading_days=trading_days,
            forward_trades=forward_trades,
            forward_expectancy=forward_expectancy,
            backtest_expectancy=row.get("backtest_expectancy"),
            critic_rejects=critic_rejects,
        )
        self.db.execute(
            """UPDATE quantum_lifecycle
               SET state=?, trading_days_elapsed=?, forward_trades=?,
                   forward_expectancy=?, forward_win_rate=?, forward_profit_factor=?,
                   forward_pnl=?, forward_max_drawdown=?, decay_reason=?,
                   reasons_json=?, updated_at=datetime('now')
               WHERE id=?""",
            (decision["state"], int(trading_days), int(forward_trades),
             forward_expectancy, forward_win_rate, forward_profit_factor,
             forward_pnl, forward_max_drawdown,
             decision["reasons"][0] if decision["retired"] else None,
             json.dumps(decision["reasons"]), row_id),
        )
        updated = self.get(row_id)
        return {"id": row_id, "state": decision["state"], "changed": True,
                "decision": decision, "row": updated}

    @staticmethod
    def _decode(row) -> dict:
        d = dict(row)
        raw = d.get("reasons_json")
        try:
            d["reasons"] = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            d["reasons"] = []
        d["research_validated"] = bool(d.get("research_validated"))
        d["window_min_days"] = int(d.get("window_min_days") or WINDOW_MIN_DAYS)
        d["window_target_days"] = int(d.get("window_target_days") or WINDOW_TARGET_DAYS)
        elapsed = int(d.get("trading_days_elapsed") or 0)
        target = d["window_target_days"] or 1
        d["window_progress"] = round(min(1.0, elapsed / target), 4)
        d["window_min_met"] = elapsed >= d["window_min_days"]
        d["window_complete"] = elapsed >= d["window_target_days"]
        d["promotion_is_automatic"] = False
        d["window_completion_validates"] = False
        return d
