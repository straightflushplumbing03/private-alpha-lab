"""Experiment store — immutable, auditable research records.

Every backtest — successful, failed or inconclusive — is written here. Nothing
is deleted. The record includes the strategy version and parameter hash, the
dataset and its content hash, the git commit and software version, the research
split, cost assumptions, validation configuration, execution assumptions and
timestamps. This is what makes results auditable and stops a lucky in-sample
winner from being presented as a validated strategy.

Lifecycle
---------
An experiment moves through a small set of statuses, each transition recorded in
``experiment_events`` (append-only, enforced by database triggers):

``running``      created, work in progress
``completed``    finished with trades and a result
``no_trades``    finished, the strategy produced no trades
``failed``       an error terminated the run
``cancelled``    deliberately stopped before completion
``invalidated``  a later review found the result unusable (reason recorded)

The database triggers make the identity, dataset, split, cost, metric and hash
columns of an experiment immutable and forbid deletion of experiment rows. The
only columns that may advance are the lifecycle columns.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from pal.db import Database
from pal.version import git_commit, software_version

VALID_STATUSES = {
    "running", "completed", "no_trades", "no_oos_trades", "failed",
    "cancelled", "invalidated",
}

_JSON_FIELDS = ("params_json", "split_json", "costs_json", "metrics_json",
                "oos_metrics_json", "fold_metrics_json", "deflated_json",
                "validation_json", "execution_json")


def parameter_hash(params: dict) -> str:
    blob = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class ExperimentStore:
    def __init__(self, db: Database):
        self.db = db

    # -- create ----------------------------------------------------------
    def create(self, *, strategy_key: str, strategy_version: int, dataset_id: int | None,
               params: dict, split: dict, costs: dict, metrics: dict,
               oos_metrics: dict | None = None, fold_metrics: list | None = None,
               deflated: dict | None = None, validation: dict | None = None,
               execution: dict | None = None, status: str = "completed",
               termination_reason: str | None = None,
               notes: str = "", code_version: str = "", run_id: str | None = None,
               data_provider: str | None = None, dataset_hash: str | None = None,
               started_at: str | None = None) -> str:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid experiment status: {status}")
        run_id = run_id or f"exp_{uuid.uuid4().hex[:16]}"
        params_json = json.dumps(params, sort_keys=True, default=str)
        self.db.execute(
            """INSERT INTO experiments
               (run_id, strategy_key, strategy_version, dataset_id, params_json,
                split_json, costs_json, metrics_json, oos_metrics_json,
                fold_metrics_json, deflated_json, validation_json, execution_json,
                status, termination_reason, notes, code_version, software_version,
                git_commit, data_provider, dataset_hash, param_hash,
                started_at, completed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (run_id, strategy_key, strategy_version, dataset_id, params_json,
             json.dumps(split, sort_keys=True, default=str),
             json.dumps(costs, sort_keys=True, default=str),
             json.dumps(metrics, sort_keys=True, default=str),
             json.dumps(oos_metrics, sort_keys=True, default=str) if oos_metrics else None,
             json.dumps(fold_metrics, sort_keys=True, default=str) if fold_metrics else None,
             json.dumps(deflated, sort_keys=True, default=str) if deflated else None,
             json.dumps(validation, sort_keys=True, default=str) if validation else None,
             json.dumps(execution, sort_keys=True, default=str) if execution else None,
             status, termination_reason, notes, code_version, software_version(),
             git_commit(), data_provider, dataset_hash, parameter_hash(params),
             started_at),
        )
        exp_id = self.experiment_id(run_id)
        self._event(exp_id, "created", f"status={status}")
        return run_id

    # -- lifecycle -------------------------------------------------------
    def set_status(self, run_id: str, status: str, *, reason: str | None = None) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid experiment status: {status}")
        exp_id = self.experiment_id(run_id)
        if exp_id is None:
            raise KeyError(run_id)
        # Only lifecycle columns are updated; the immutability trigger permits
        # this because identity/metric columns are unchanged.
        self.db.execute(
            "UPDATE experiments SET status=?, termination_reason=?, "
            "completed_at=COALESCE(completed_at, datetime('now')) WHERE run_id=?",
            (status, reason, run_id),
        )
        self._event(exp_id, "status_changed", f"{status}: {reason or ''}".strip())

    def invalidate(self, run_id: str, reason: str) -> None:
        """Mark a result unusable. The record itself is never removed."""
        self.set_status(run_id, "invalidated", reason=reason)

    def _event(self, experiment_id: int | None, event: str, detail: str = "") -> None:
        if experiment_id is None:
            return
        self.db.execute(
            "INSERT INTO experiment_events (experiment_id, event, detail) VALUES (?,?,?)",
            (experiment_id, event, detail),
        )

    def events(self, run_id: str) -> list[dict]:
        exp_id = self.experiment_id(run_id)
        if exp_id is None:
            return []
        rows = self.db.query(
            "SELECT event, detail, created_at FROM experiment_events "
            "WHERE experiment_id=? ORDER BY id", (exp_id,))
        return [dict(r) for r in rows]

    # -- trades ----------------------------------------------------------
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

    # -- read ------------------------------------------------------------
    def get(self, run_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM experiments WHERE run_id=?", (run_id,))
        return self._decode(row) if row else None

    def list(self, *, limit: int = 200, strategy_key: str | None = None,
             status: str | None = None, family_prefix: str | None = None) -> list[dict]:
        sql = "SELECT * FROM experiments"
        clauses, params = [], []
        if strategy_key:
            clauses.append("strategy_key=?")
            params.append(strategy_key)
        if status:
            clauses.append("status=?")
            params.append(status)
        if family_prefix:
            clauses.append("strategy_key LIKE ?")
            params.append(f"{family_prefix}%")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [self._decode(r) for r in self.db.query(sql, params)]

    def search_history(self) -> list[dict]:
        """Full search history, grouped by strategy family.

        Records every experiment ever run, including invalidated ones, so the
        complete search path (which hypotheses were tried, and how) is visible.
        Never used to hide a failed attempt.
        """
        rows = self.db.query(
            "SELECT strategy_key, strategy_version, status, param_hash, "
            "COUNT(*) AS n FROM experiments "
            "GROUP BY strategy_key, strategy_version, status, param_hash "
            "ORDER BY strategy_key, strategy_version")
        return [dict(r) for r in rows]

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

    def distinct_strategy_keys(self, dataset_id: int | None = None) -> set[str]:
        """Strategy keys already stored, optionally for one dataset.

        Used so a follow-up single experiment is deflated for the trials that
        already ran, without treating an unused menu as a completed search.
        """
        if dataset_id is None:
            rows = self.db.query("SELECT DISTINCT strategy_key FROM experiments")
        else:
            rows = self.db.query(
                "SELECT DISTINCT strategy_key FROM experiments WHERE dataset_id=?",
                (dataset_id,))
        return {str(r["strategy_key"]) for r in rows}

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
        for key in _JSON_FIELDS:
            raw = d.get(key)
            short = key.replace("_json", "")
            try:
                d[short] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                d[short] = None
            d.pop(key, None)
        return d
