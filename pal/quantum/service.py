"""Persistence and the scheduled discovery entry point.

Paper and research only. Nothing in this module submits an order.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

from pal.backtest.costs import EQUITY_DEFAULT
from pal.data.service import MarketDataService
from pal.quantum.data_foundation import SOURCE_LIMITS, cash_sessions, inspect_frame
from pal.quantum.discover import evaluate_saved, run_search
from pal.quantum.lifecycle import LifecycleBook
from pal.quantum.registry import PROGRAMS, hypotheses

_PUBLISHED = Path(__file__).resolve().parent / "published_top10.json"
_MAX_API_BARS = 20000


def _jsonable(value):
    import numpy as np
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        value = float(value)
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value


class QuantumService:
    def __init__(self, db):
        self.db = db
        self.data = MarketDataService(db)
        self.book = LifecycleBook(db)

    def catalogue(self) -> dict:
        return {
            "live_trading": False,
            "source_limits": SOURCE_LIMITS,
            "programs": PROGRAMS,
            "library_hypotheses": len(hypotheses()),
            "fusion_rule": (
                "Quantum combines only trials that passed the discovery screen "
                "in the same search. A hand-written rule is not added because it "
                "was written down. Passing the screen is not a promotion."
            ),
            "forward_window": {
                "min_trading_days": 60,
                "target_trading_days": 90,
                "completion_validates": False,
                "completion_promotes": False,
            },
        }

    def discover(self, dataset_id: int, *, permutations: int = 5,
                 max_hypotheses: int | None = None, allow_large: bool = False) -> dict:
        frame = self.data.load_frame(dataset_id)
        if frame is None or frame.empty:
            return {"ok": False, "error": f"dataset {dataset_id} is empty"}
        if len(frame) > _MAX_API_BARS and not allow_large:
            return {
                "ok": False,
                "error": (
                    f"dataset has {len(frame)} bars, above the { _MAX_API_BARS } bar "
                    "interactive cap. Run python -m pal.quantum.schedule for a full search."
                ),
            }
        ds = self.data.get_dataset(dataset_id) or {}
        other, other_symbol, daily_qqq, daily_spy = self._context_frames(ds)
        if other is not None or daily_qqq is not None:
            from pal.quantum.align import attach_context
            frame = attach_context(
                frame, qqq_daily=daily_qqq, spy_daily=daily_spy, nq=other)
        result = run_search(
            frame, symbol=ds.get("symbol") or "", interval=ds.get("interval") or "",
            other=other, other_symbol=other_symbol, permutations=permutations,
            max_hypotheses=max_hypotheses, cost=EQUITY_DEFAULT,
        )
        if not result.get("ok"):
            return result
        search_id = f"disc_{uuid.uuid4().hex[:12]}"
        result["search_id"] = search_id
        self._persist(search_id, dataset_id, ds, result)
        enrolled = []
        for trial in result["trials"]:
            if not trial.get("selected"):
                continue
            enrolled.append(self.book.enroll(
                strategy_key=trial["hypothesis_key"],
                program_key="edge_discovery",
                symbol=ds.get("symbol") or "",
                interval=ds.get("interval") or "",
                run_id=f"{search_id}:{trial['hypothesis_key']}",
                research_validated=True,
                forward_after_ts=str(ds.get("coverage_end") or ""),
                dataset_id=dataset_id,
                backtest_expectancy=trial.get("oos_expectancy"),
                backtest_win_rate=trial.get("oos_win_rate"),
                backtest_profit_factor=trial.get("oos_profit_factor"),
                backtest_max_drawdown=trial.get("oos_max_drawdown"),
            ))
        result["enrolled"] = enrolled
        result["live_trading"] = False
        # The HTTP response does not need every trial row.
        result["trial_count"] = len(result["trials"])
        result.pop("trials", None)
        return _jsonable(result)

    def top(self, *, search_id: str | None = None) -> dict:
        search = self._latest_search(search_id)
        if search is None:
            published = _load_published()
            return {
                "live_trading": False,
                "source": "published_report" if published else "none",
                "search": None,
                "top": published.get("top", []) if published else [],
                "note": (published or {}).get("rank_note") or "No discovery search has been stored.",
                "source_limits": SOURCE_LIMITS,
            }
        top = json.loads(search.get("top_json") or "[]")
        return {
            "live_trading": False,
            "source": "database",
            "search": {k: search[k] for k in (
                "search_id", "symbol", "interval", "n_tested", "n_skipped",
                "n_selected", "fdr_alpha", "shuffled_fdr_passes", "created_at",
            ) if k in search},
            "top": top,
            "note": (
                "Ranked by absolute in-sample t-statistic. Failures stay in the list. "
                "Out-of-sample figures are the chronological test window. "
                "The holdout was not used to choose the rank or the pass flag."
            ),
            "source_limits": SOURCE_LIMITS,
        }

    def snapshot(self) -> dict:
        top = self.top()
        return {
            **self.catalogue(),
            "top": top,
            "lifecycle": self.book.list_rows(limit=100),
            "searches": self._searches(limit=10),
        }

    def refresh_forward(self, *, dataset_id: int | None = None) -> list[dict]:
        """Advance paper windows using bars strictly after enrollment.

        Reaching 60 or 90 sessions updates the milestone. It does not validate
        and it does not promote by itself.
        """
        updated = []
        for row in self.book.list_rows(limit=500):
            if row["state"] == "retired":
                continue
            if dataset_id is not None and row.get("dataset_id") not in (None, dataset_id):
                continue
            if not row.get("dataset_id"):
                continue
            frame = self.data.load_frame(int(row["dataset_id"]))
            if frame is None or frame.empty:
                continue
            after = str(row.get("forward_after_ts") or "")
            sliver = frame[frame["ts"].astype(str) > after] if after else frame.iloc[0:0]
            sessions = cash_sessions(sliver) if len(sliver) else 0
            stats = {"trades": 0, "expectancy": None, "win_rate": None,
                     "profit_factor": None, "max_drawdown": None}
            parsed = _parse_key(str(row.get("strategy_key") or ""))
            stored = self.db.query_one(
                "SELECT horizon_bars FROM quantum_trials WHERE hypothesis_key=? "
                "ORDER BY id DESC LIMIT 1",
                (row.get("strategy_key"),),
            )
            bars = int(stored["horizon_bars"]) if stored and stored["horizon_bars"] else 0
            if parsed and bars and len(frame):
                stats = evaluate_saved(
                    frame, parsed["expression"], parsed["side"], bars, after_ts=after or None)
                sessions = int(stats.get("cash_sessions") or 0)
            pnl = None
            if stats.get("expectancy") is not None and stats.get("trades"):
                pnl = stats["expectancy"] * stats["trades"]
            updated.append(self.book.apply_observation(
                int(row["id"]),
                trading_days=sessions,
                forward_trades=int(stats.get("trades") or 0),
                forward_expectancy=stats.get("expectancy"),
                forward_win_rate=stats.get("win_rate"),
                forward_profit_factor=stats.get("profit_factor"),
                forward_pnl=pnl,
                forward_max_drawdown=stats.get("max_drawdown"),
                critic_rejects=False,
            ))
        return updated

    def _load_symbol(self, symbol: str, interval: str):
        rows = [r for r in self.data.list_datasets()
                if (r.get("symbol") or "").upper() == symbol and r.get("interval") == interval]
        if not rows:
            return None
        rows.sort(key=lambda r: r.get("row_count") or 0, reverse=True)
        return self.data.load_frame(int(rows[0]["id"]))

    def _context_frames(self, ds: dict):
        symbol = (ds.get("symbol") or "").upper()
        interval = ds.get("interval")
        other = other_symbol = None
        if symbol in {"QQQ", "SPY", "IWM"} and interval:
            for root in ("NQ", "MNQ"):
                rows = [r for r in self.data.list_datasets()
                        if r.get("interval") == interval and (r.get("symbol") or "").upper() == root]
                if rows:
                    rows.sort(key=lambda r: r.get("row_count") or 0, reverse=True)
                    other = self.data.load_frame(int(rows[0]["id"]))
                    other_symbol = rows[0].get("symbol") or root
                    break
        return other, other_symbol or "", self._load_symbol("QQQ", "1d"), self._load_symbol("SPY", "1d")

    def _persist(self, search_id, dataset_id, ds, result) -> None:
        foundation = _jsonable(result.get("foundation") or {})
        top = _jsonable(result.get("top") or [])
        self.db.execute(
            """INSERT INTO quantum_searches
               (search_id, dataset_id, symbol, interval, source, n_definitions,
                n_tested, n_skipped, n_selected, fdr_alpha, permutations,
                shuffled_fdr_passes, data_report_json, top_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (search_id, dataset_id, ds.get("symbol"), ds.get("interval"),
             ds.get("source"), result.get("n_definitions"), result.get("n_tested"),
             result.get("n_skipped"), result.get("n_selected"), result.get("fdr_alpha"),
             (result.get("shuffled_label_baseline") or {}).get("permutations"),
             (result.get("shuffled_label_baseline") or {}).get("mean_fdr_passes"),
             json.dumps(foundation), json.dumps(top)),
        )
        rows = []
        for trial in result["trials"]:
            clean = _jsonable(trial)
            rows.append((
                search_id, clean.get("hypothesis_key"), clean.get("expression"),
                clean.get("side"), clean.get("horizon"), clean.get("horizon_bars"),
                clean.get("status"), clean.get("train_trades"), clean.get("train_expectancy"),
                clean.get("train_t"), clean.get("p_value"), clean.get("q_value"),
                1 if clean.get("bh_reject") else 0, None, clean.get("dsr"),
                clean.get("validation_trades"), clean.get("validation_expectancy"),
                clean.get("oos_trades"), clean.get("oos_expectancy"),
                clean.get("oos_profit_factor"), clean.get("oos_win_rate"),
                clean.get("oos_max_drawdown"), clean.get("holdout_trades"),
                clean.get("holdout_expectancy"), clean.get("holdout_profit_factor"),
                clean.get("holdout_win_rate"), clean.get("holdout_max_drawdown"),
                clean.get("walk_forward_fraction"), 1 if clean.get("selected") else 0,
                clean.get("reason"), clean.get("n_trials"),
            ))
        self.db.executemany(
            """INSERT INTO quantum_trials
               (search_id, hypothesis_key, expression, side, horizon, horizon_bars, status,
                train_trades, train_expectancy, train_t, p_value, q_value, bh_reject,
                permutation_p, dsr, validation_trades, validation_expectancy,
                oos_trades, oos_expectancy, oos_profit_factor, oos_win_rate, oos_max_drawdown,
                holdout_trades, holdout_expectancy, holdout_profit_factor, holdout_win_rate,
                holdout_max_drawdown, walk_forward_fraction, selected, reason, n_trials)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )

    def _latest_search(self, search_id: str | None):
        if search_id:
            row = self.db.query_one(
                "SELECT * FROM quantum_searches WHERE search_id=?", (search_id,))
        else:
            row = self.db.query_one(
                "SELECT * FROM quantum_searches ORDER BY id DESC LIMIT 1")
        return dict(row) if row else None

    def _searches(self, *, limit: int):
        rows = self.db.query(
            "SELECT search_id, symbol, interval, n_tested, n_skipped, n_selected, "
            "fdr_alpha, shuffled_fdr_passes, created_at FROM quantum_searches "
            "ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]


def _parse_key(key: str) -> dict | None:
    parts = key.split("|")
    if len(parts) < 3:
        return None
    side, horizon = parts[0], parts[-1]
    expression = "|".join(parts[1:-1])
    return {"side": side, "expression": expression, "horizon": horizon, "horizon_bars": None}


def _load_published() -> dict | None:
    if not _PUBLISHED.exists():
        return None
    try:
        return json.loads(_PUBLISHED.read_text())
    except json.JSONDecodeError:
        return None
