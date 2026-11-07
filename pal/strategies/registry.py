"""Strategy registry.

Stores every strategy version's configuration and a hash so experiments can be
reproduced exactly. Configurations are version-controlled: re-registering a
changed configuration creates a new version rather than mutating history.
"""
from __future__ import annotations

from pal.db import Database
from pal.strategies.spec import StrategySpec


class StrategyRegistry:
    def __init__(self, db: Database):
        self.db = db

    def register(self, spec: StrategySpec) -> tuple[int, int]:
        """Return (strategy_version_row_id, version_number).

        Re-registering an unchanged config returns the existing version.
        """
        import json

        cfg_hash = spec.config_hash()
        row = self.db.query_one(
            "SELECT id, version FROM strategy_versions WHERE strategy_key=? AND config_hash=?",
            (spec.key, cfg_hash),
        )
        if row:
            return int(row["id"]), int(row["version"])

        latest = self.db.query_one(
            "SELECT MAX(version) AS v FROM strategy_versions WHERE strategy_key=?",
            (spec.key,),
        )
        version = int(latest["v"] or 0) + 1
        cfg = spec.config()
        cfg["description"] = spec.description
        cfg["hypothesis"] = spec.hypothesis
        self.db.execute(
            "INSERT INTO strategy_versions (strategy_key, version, family, config_json, config_hash) "
            "VALUES (?,?,?,?,?)",
            (spec.key, version, spec.family, json.dumps(cfg, sort_keys=True), cfg_hash),
        )

        new = self.db.query_one(
            "SELECT id FROM strategy_versions WHERE strategy_key=? AND version=?",
            (spec.key, version),
        )
        return int(new["id"]), version

    def get(self, key: str, version: int | None = None) -> dict | None:
        if version is None:
            row = self.db.query_one(
                "SELECT * FROM strategy_versions WHERE strategy_key=? ORDER BY version DESC LIMIT 1",
                (key,),
            )
        else:
            row = self.db.query_one(
                "SELECT * FROM strategy_versions WHERE strategy_key=? AND version=?",
                (key, version),
            )
        return dict(row) if row else None

    def list_versions(self, key: str) -> list[dict]:
        rows = self.db.query(
            "SELECT id, strategy_key, version, config_hash, created_at "
            "FROM strategy_versions WHERE strategy_key=? ORDER BY version",
            (key,),
        )
        return [dict(r) for r in rows]

    def list_all(self) -> list[dict]:
        rows = self.db.query(
            "SELECT id, strategy_key, version, config_hash, created_at, config_json "
            "FROM strategy_versions ORDER BY strategy_key, version"
        )
        out = []
        for r in rows:
            d = dict(r)
            import json
            try:
                d["config"] = json.loads(d.pop("config_json"))
            except Exception:
                d["config"] = {}
            out.append(d)
        return out
