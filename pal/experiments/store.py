"""Experiment store.

Every backtest — successful, failed or inconclusive — is written here. Nothing
is deleted: the record includes the strategy version, dataset, entry/exit
rules, costs, all metrics, out-of-sample metrics, per-fold results and the
multiple-testing corrections. This is what makes results auditable and stops a
lucky in-sample winner from being presented as a validated strategy.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from pal.db import Database


class ExperimentStore:
    def __init__(self, db: Database):
        self.db = db

    def create(self, *, strategy_key: str, strategy_version: int, dataset_id: int | None,
               params: dict, split: dict, costs: dict, metrics: dict,
               oos_metrics: dict | None = None, fold_metrics: list | None = None,
               deflated: dict | None = None, status: str = "completed",
               notes: str = "", code_version: str = "", run_id: str | None = None) -> str:
        run_id = run_id or f"exp_{uuid.uuid4().hex[:16]}"
        self.db.execute(
            """INSERT INTO experiments
               (run_id, strategy_key, strategy_version, dataset_id, params_json,
                split_json, costs_json, metrics_json, oos_metrics_json,
                fold_metrics_json, deflated_json, status, notes, code_version)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, strategy_key, strategy_version, dataset_id,
             json.dumps(params, sort_keys=True), json.dumps(split, sort_keys=True),
             json.dumps(costs, sort_keys=True), json.dumps(metrics, sort_keys=True),
             json.dumps(oos_metrics, sort_keys=True) if oos_metrics else None,
             json.dumps(fold_metrics, sort_keys=True) if fold_metrics else None,
             json.dumps(deflated, sort_keys=True) if deflated else None,
             status, notes, code_version),
        )
        return run_id

    def experiment_id(self, run_id: str) -> int | None:
        row = self.db.query_one("SELECT id FROM experiments WHERE run_id=?", (run_id,))
        return int(row["id"]) if row else None

    def save_trades(self, run_id: str, trades: list[dict]) -> int:
        exp_id = self.experiment_id(run_id)
        if exp_id is None or not trades:
            return 0
        rows = [
            (exp_id, t["segment"], t["symbol"], t["entry_ts"], t["exit_ts"],
             t["entry_price"], t["exit_price"], t["quantity"], t["direction"],
             t["gross_pnl"], t["net_pnl"], t["cost"], t["return_pct"],
             t.get("bars_held"), t.get("exit_reason"))
            for t in trades
        ]
        self.db.executemany(
            """INSERT INTO trades (experiment_id, segment, symbol, entry_ts, exit_ts,
               entry_price, exit_price, quantity, direction, gross_pnl, net_pnl,
               cost, return_pct, bars_held, exit_reason)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        return len(rows)

    def get(self, run_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM experiments WHERE run_id=?", (run_id,))
        return self._decode(row) if row else None

    def list(self, *, limit: int = 200, strategy_key: str | None = None,
             status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM experiments"
        clauses, params = [], []
        if strategy_key:
            clauses.append("strategy_key=?")
            params.append(strategy_key)
        if status:
            clauses.append("status=?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [self._decode(r) for r in self.db.query(sql, params)]

    def trades_for(self, run_id: str, segment: str | None = None) -> list[dict]:
        exp_id = self.experiment_id(run_id)
        if exp_id is None:
            return []
        if segment:
            rows = self.db.query(
                "SELECT * FROM trades WHERE experiment_id=? AND segment=? ORDER BY entry_ts",
                (exp_id, segment))
        else:
            rows = self.db.query(
                "SELECT * FROM trades WHERE experiment_id=? ORDER BY entry_ts", (exp_id,))
        return [dict(r) for r in rows]

    def counts(self) -> dict:
        total = self.db.query_one("SELECT COUNT(*) AS n FROM experiments")
        by_status = self.db.query(
            "SELECT status, COUNT(*) AS n FROM experiments GROUP BY status")
        by_strategy = self.db.query(
            "SELECT strategy_key, COUNT(*) AS n FROM experiments GROUP BY strategy_key")
        return {
            "total": int(total["n"]) if total else 0,
            "by_status": {r["status"]: r["n"] for r in by_status},
            "by_strategy": {r["strategy_key"]: r["n"] for r in by_strategy},
        }

    @staticmethod
    def _decode(row) -> dict:
        d = dict(row)
        for key in ("params_json", "split_json", "costs_json", "metrics_json",
                    "oos_metrics_json", "fold_metrics_json", "deflated_json"):
            raw = d.get(key)
            short = key.replace("_json", "")
            try:
                d[short] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                d[short] = None
            d.pop(key, None)
        return d
