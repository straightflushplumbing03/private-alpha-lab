"""Append-only record of every declarative screen that was run.

A screen states which criteria were applied, against which datasets, and what
the outcome was. Recording it makes a "why was this symbol in my universe"
question answerable later, and it means a screen cannot be quietly re-run with
different criteria and presented as the same thing. Rows are never updated or
deleted (enforced by database triggers on the ``screens`` table), matching the
platform's other audit tables.

This is the screener's store. The market scanner has its own ``ScanStore`` and
its own ``scans``/``scan_results`` tables; the two tools are deliberately
separate so neither report is confused with the other.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from pal.db import Database
from pal.version import git_commit, software_version


def _criteria_hash(criteria: list[dict]) -> str:
    blob = json.dumps(criteria, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class ScreenStore:
    def __init__(self, db: Database):
        self.db = db

    def record(self, *, report: dict, preset: str | None = None,
               dataset_ids: list[int] | None = None, notes: str = "") -> str:
        """Persist a screen report and return its ``scan_id``."""
        scan_id = f"screen_{uuid.uuid4().hex[:16]}"
        criteria = report.get("criteria", [])
        self.db.execute(
            "INSERT INTO screens (scan_id, preset, criteria_json, criteria_hash, "
            "dataset_ids_json, status, counts_json, matched_json, degraded_json, "
            "notes, git_commit, software_version) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                scan_id,
                preset,
                json.dumps(criteria, sort_keys=True, default=str),
                _criteria_hash(criteria),
                json.dumps(dataset_ids or [], default=str),
                report.get("status", "ok"),
                json.dumps(report.get("counts", {}), sort_keys=True, default=str),
                json.dumps([r["symbol"] for r in report.get("matched", [])], default=str),
                json.dumps([r["symbol"] for r in report.get("degraded", [])], default=str),
                notes or " | ".join(report.get("notes", [])),
                git_commit(),
                software_version(),
            ),
        )
        return scan_id

    def recent(self, limit: int = 25) -> list[dict]:
        rows = self.db.query(
            "SELECT scan_id, preset, status, counts_json, matched_json, "
            "degraded_json, notes, git_commit, software_version, created_at "
            "FROM screens ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        )
        out = []
        for r in rows:
            d = dict(r)
            for field in ("counts_json", "matched_json", "degraded_json"):
                key = field[:-5]
                try:
                    d[key] = json.loads(d.pop(field) or "null")
                except (json.JSONDecodeError, TypeError):
                    d[key] = None
            out.append(d)
        return out

    def get(self, scan_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM screens WHERE scan_id=?", (scan_id,))
        if row is None:
            return None
        d = dict(row)
        for field in ("criteria_json", "dataset_ids_json", "counts_json",
                      "matched_json", "degraded_json"):
            key = field[:-5]
            try:
                d[key] = json.loads(d.pop(field) or "null")
            except (json.JSONDecodeError, TypeError):
                d[key] = None
        return d
