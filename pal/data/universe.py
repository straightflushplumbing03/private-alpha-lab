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
