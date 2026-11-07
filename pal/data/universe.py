"""Point-in-time universes, delisting and ticker-change awareness.

Survivorship bias is the single most common way a backtest lies: if the
universe only contains stocks that still exist today, every result is
conditioned on survival. This module makes the platform *explicit* about
universe membership as of a date, and about symbols that were delisted or
renamed.

Honesty note
------------
The platform does not ship a licensed point-in-time universe. When no universe
table is supplied, ``Universe`` returns every symbol it has data for and records
that fact as a limitation. It never silently pretends the set is a historical
index membership list.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from pal.db import Database


@dataclass
class UniverseMember:
    symbol: str
    effective_from: str
    effective_to: str | None = None
    reason: str = "listed"

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class Universe:
    """Point-in-time universe membership, stored per-dataset.

    Membership rows are (symbol, effective_from, effective_to). A symbol is a
    member as of date ``d`` when ``effective_from <= d`` and (``effective_to``
    is null or ``d <= effective_to``). Delisted and renamed symbols therefore
    drop out of the universe at the right time instead of surviving forever.
    """

    def __init__(self, db: Database):
        self.db = db

    def add(self, symbol: str, *, effective_from: str,
            effective_to: str | None = None, reason: str = "listed") -> None:
        self.db.execute(
            "INSERT INTO universe_membership (symbol, effective_from, effective_to, reason) "
            "VALUES (?,?,?,?)",
            (symbol.upper(), effective_from, effective_to, reason),
        )

    def add_many(self, rows: list[dict]) -> int:
        """Bulk-insert membership rows. Each row needs ``symbol`` and
        ``effective_from``; ``effective_to`` and ``reason`` are optional."""
        payload = [
            (str(r["symbol"]).upper(), str(r["effective_from"]),
             r.get("effective_to"), r.get("reason") or "listed")
            for r in rows
        ]
        if not payload:
            return 0
        self.db.executemany(
            "INSERT INTO universe_membership (symbol, effective_from, effective_to, reason) "
            "VALUES (?,?,?,?)",
            payload,
        )
        return len(payload)

    def load_csv(self, path: str) -> dict:
        """Import point-in-time membership from a CSV file.

        Required columns: ``symbol``, ``effective_from``. Optional:
        ``effective_to`` (blank = still a member), ``reason``. This is the
        honest path: you supply a genuine point-in-time membership list (e.g.
        from a licensed vendor, an exchange directory with dates, or your own
        research file) and the platform records it as such.

        Returns a summary dict; raises ValueError on a malformed file rather
        than importing partial or silent garbage.
        """
        import csv

        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                raise ValueError("universe CSV is empty")
            cols = {c.strip().lower() for c in reader.fieldnames if c}
            missing = {"symbol", "effective_from"} - cols
            if missing:
                raise ValueError(
                    f"universe CSV missing required column(s): {sorted(missing)}; "
                    f"found {sorted(cols)}")
            rows = []
            for i, raw in enumerate(reader, start=2):
                row = {(k or "").strip().lower(): v for k, v in raw.items()}
                symbol = (row.get("symbol") or "").strip()
                start = (row.get("effective_from") or "").strip()
                if not symbol or not start:
                    raise ValueError(
                        f"universe CSV row {i}: symbol and effective_from are required")
                rows.append({
                    "symbol": symbol,
                    "effective_from": start,
                    "effective_to": (row.get("effective_to") or "").strip() or None,
                    "reason": (row.get("reason") or "").strip() or "listed",
                })
        inserted = self.add_many(rows)
        return {"inserted": inserted, "path": path}

    def load_current_symbols(self, symbols: list[str], *, as_of: str,
                             reason: str = "current_listing") -> dict:
        """Record a *current* symbol list as membership from ``as_of`` onward.

        Warning: a current listing list is **not** point-in-time. It contains
        only symbols listed today, so it is survivorship-biased for any period
        before ``as_of``. It is recorded with that reason so the limitation is
        visible, and ``coverage_note()`` will still report the bias.
        """
        rows = [{"symbol": s, "effective_from": as_of, "effective_to": None,
                 "reason": reason} for s in symbols if s and s.strip()]
        inserted = self.add_many(rows)
        return {"inserted": inserted, "as_of": as_of, "point_in_time": False,
                "note": "current listing only; survivorship-biased before " + as_of}

    def as_of(self, as_of_date: str) -> list[str]:
        rows = self.db.query(
            "SELECT DISTINCT symbol FROM universe_membership "
            "WHERE effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)",
            (as_of_date, as_of_date),
        )
        return [r["symbol"] for r in rows]

    def all_symbols(self) -> list[str]:
        rows = self.db.query("SELECT DISTINCT symbol FROM universe_membership")
        return [r["symbol"] for r in rows]

    def has_membership(self) -> bool:
        row = self.db.query_one("SELECT COUNT(*) AS n FROM universe_membership")
        return bool(row and row["n"] > 0)

    def coverage_note(self) -> str:
        if self.has_membership():
            return "Point-in-time universe membership is recorded for this platform."
        return (
            "No point-in-time universe is loaded. Any universe is the set of "
            "symbols with data, which is subject to survivorship bias. Results "
            "must be read with that limitation in mind."
        )

    def export(self) -> str:
        rows = self.db.query(
            "SELECT symbol, effective_from, effective_to, reason "
            "FROM universe_membership ORDER BY symbol, effective_from")
        return json.dumps([dict(r) for r in rows], indent=2)
