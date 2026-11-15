"""Append-only history of scanner runs.

A saved scan records the config, the degraded inputs, and each symbol's
result. Rows are never updated or deleted; the database triggers reject both.
This is a research record. It does not place orders.
"""
from __future__ import annotations

import json
import uuid

from pal.db import Database
from pal.version import SOFTWARE_VERSION, git_commit


class ScanStore:
    def __init__(self, db: Database):
        self.db = db

    def record(self, report: dict, *, preset: str | None = None) -> str:
        """Persist ``report`` (a ``ScanResult.to_dict()``) and return its id."""
        scan_id = f"scan_{uuid.uuid4().hex[:16]}"
        config = report.get("config") or {}
        strict = 1 if config.get("strict_missing") else 0
        self.db.execute(
            "INSERT INTO scans (scan_id, scanned_at, as_of, preset, status, "
            "strict_missing, n_symbols, n_eligible, n_degraded, config_json, "
            "universe_note, git_commit, software_version) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                scan_id,
                report.get("scanned_at") or "",
                report.get("as_of"),
                preset,
                report.get("status") or "ok",
                strict,
                int(report.get("n_symbols") or 0),
                int(report.get("n_eligible") or 0),
                int(report.get("n_degraded") or 0),
                json.dumps(config, sort_keys=True, default=str),
                report.get("universe_note") or "",
                git_commit(),
                SOFTWARE_VERSION,
            ),
        )
        rows = []
        for row in report.get("results") or []:
            rows.append((
                scan_id,
                row.get("symbol") or "",
                row.get("rank"),
                1 if row.get("eligible") else 0,
                1 if row.get("degraded") else 0,
                float(row.get("score") or 0.0),
                json.dumps(row.get("missing_inputs") or [], default=str),
                json.dumps(row.get("blockers") or [], default=str),
                json.dumps(row.get("checks") or [], default=str),
                row.get("dataset_id"),
            ))
        if rows:
            self.db.executemany(
                "INSERT INTO scan_results (scan_id, symbol, rank, eligible, "
                "degraded, score, missing_inputs_json, blockers_json, checks_json, "
                "dataset_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
        return scan_id

    def recent(self, limit: int = 25) -> list[dict]:
        rows = self.db.query(
            "SELECT scan_id, scanned_at, as_of, preset, status, strict_missing, "
            "n_symbols, n_eligible, n_degraded, universe_note, git_commit, "
            "software_version, created_at FROM scans "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(limit),),
        )
        return [_scan_summary(row) for row in rows]

    def get(self, scan_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM scans WHERE scan_id=?", (scan_id,))
        if row is None:
            return None
        out = _scan_summary(row)
        out["config"] = _loads(row["config_json"], {})
        symbols = self.db.query(
            "SELECT symbol, rank, eligible, degraded, score, missing_inputs_json, "
            "blockers_json, checks_json, dataset_id FROM scan_results "
            "WHERE scan_id=? ORDER BY rank, symbol",
            (scan_id,),
        )
        out["results"] = [_symbol_row(item) for item in symbols]
        return out


def _loads(raw: str | None, default):
    try:
        return json.loads(raw) if raw else default
    except json.JSONDecodeError:
        return default


def _scan_summary(row) -> dict:
    return {
        "scan_id": row["scan_id"],
        "scanned_at": row["scanned_at"],
        "as_of": row["as_of"],
        "preset": row["preset"],
        "status": row["status"],
        "strict_missing": bool(row["strict_missing"]),
        "n_symbols": row["n_symbols"],
        "n_eligible": row["n_eligible"],
        "n_degraded": row["n_degraded"],
        "universe_note": row["universe_note"],
        "git_commit": row["git_commit"],
        "software_version": row["software_version"],
        "created_at": row["created_at"],
    }


def _symbol_row(row) -> dict:
    return {
        "symbol": row["symbol"],
        "rank": row["rank"],
        "eligible": bool(row["eligible"]),
        "degraded": bool(row["degraded"]),
        "score": row["score"],
        "missing_inputs": _loads(row["missing_inputs_json"], []),
        "blockers": _loads(row["blockers_json"], []),
        "checks": _loads(row["checks_json"], []),
        "dataset_id": row["dataset_id"],
    }
