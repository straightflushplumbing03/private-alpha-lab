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
            effective_to: str | None = None, reason: str = "listed",
            **identity) -> None:
        self.add_many([{"symbol": symbol, "effective_from": effective_from,
                        "effective_to": effective_to, "reason": reason, **identity}])

    def add_many(self, rows: list[dict]) -> int:
        """Bulk-insert membership rows.

        Each row needs ``symbol`` and ``effective_from``. Optional keys:
        ``effective_to``, ``reason``, and the identity fields ``source``,
        ``cik``, ``exchange``, ``entity_name``, ``security_type``.
        """
        payload = [
            (str(r["symbol"]).upper(), str(r["effective_from"]),
             r.get("effective_to"), r.get("reason") or "listed",
             r.get("source"), r.get("cik"), r.get("exchange"),
             r.get("entity_name"), r.get("security_type"))
            for r in rows
        ]
        if not payload:
            return 0
        self.db.executemany(
            "INSERT INTO universe_membership "
            "(symbol, effective_from, effective_to, reason, source, cik, "
            " exchange, entity_name, security_type) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            payload,
        )
        return len(payload)

    def load_csv(self, path: str) -> dict:
        """Import point-in-time membership from a CSV file.

        Required columns: ``symbol``, ``effective_from``. Optional:
        ``effective_to`` (blank = still a member), ``reason``, and the identity
        columns ``source``, ``cik``, ``exchange``, ``entity_name``,
        ``security_type``. This is the honest path: you supply a genuine
        point-in-time membership list (e.g. from a licensed vendor, an exchange
        directory with dates, or your own research file) and the platform
        records it as such.

        Returns a summary dict; raises ValueError on a malformed file rather
        than importing partial or silent garbage.
        """
        import csv

        optional = ("effective_to", "reason", "source", "cik", "exchange",
                    "entity_name", "security_type")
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
                entry = {"symbol": symbol, "effective_from": start,
                         "reason": (row.get("reason") or "").strip() or "listed"}
                for key in optional:
                    if key == "reason":
                        continue
                    val = (row.get(key) or "").strip()
                    if key == "cik":
                        entry["cik"] = int(val) if val.isdigit() else None
                    else:
                        entry[key] = val or None
                rows.append(entry)
        problems = self.validate_rows(rows)
        if problems:
            raise ValueError(
                "universe CSV failed validation: " + "; ".join(problems[:5]))
        inserted = self.add_many(rows)
        return {"inserted": inserted, "path": path,
                "inactive_rows": sum(1 for r in rows if r.get("effective_to"))}

    @staticmethod
    def validate_rows(rows: list[dict]) -> list[str]:
        """Return a list of problems with membership rows (empty = clean).

        Catches the mistakes that silently create bias: reversed date ranges,
        rows missing a start, and duplicate (symbol, effective_from) pairs.
        """
        from datetime import date as _date
        problems: list[str] = []
        seen: set[tuple[str, str]] = set()
        for i, r in enumerate(rows, start=1):
            sym = str(r.get("symbol") or "").strip().upper()
            start = str(r.get("effective_from") or "").strip()
            end = r.get("effective_to")
            end = str(end).strip() if end else None
            if not sym:
                problems.append(f"row {i}: missing symbol")
                continue
            for label, val in (("effective_from", start), ("effective_to", end)):
                if val:
                    try:
                        _date.fromisoformat(val[:10])
                    except ValueError:
                        problems.append(f"row {i} ({sym}): {label} '{val}' is not a date")
            if start and end and end[:10] < start[:10]:
                problems.append(f"row {i} ({sym}): effective_to precedes effective_from")
            key = (sym, start[:10])
            if key in seen:
                problems.append(f"row {i} ({sym}): duplicate membership at {start[:10]}")
            seen.add(key)
        return problems

    def validate(self) -> dict:
        """Validate the stored universe; report problems without deleting rows."""
        rows = [dict(r) for r in self.db.query(
            "SELECT symbol, effective_from, effective_to, reason, source, cik "
            "FROM universe_membership")]
        problems = self.validate_rows(rows)
        return {"rows": len(rows), "clean": not problems,
                "problems": problems[:20], "problem_count": len(problems)}

    def coverage_stats(self) -> dict:
        """Summarise the universe's point-in-time and delisted coverage."""
        row = self.db.query_one(
            "SELECT COUNT(*) AS n, "
            "SUM(CASE WHEN effective_to IS NOT NULL THEN 1 ELSE 0 END) AS inactive, "
            "SUM(CASE WHEN cik IS NOT NULL THEN 1 ELSE 0 END) AS with_cik, "
            "SUM(CASE WHEN exchange IS NOT NULL THEN 1 ELSE 0 END) AS with_exchange "
            "FROM universe_membership")
        symbols = self.db.query_one(
            "SELECT COUNT(DISTINCT symbol) AS n FROM universe_membership")
        sources = self.db.query(
            "SELECT COALESCE(source,'unspecified') AS source, COUNT(*) AS n "
            "FROM universe_membership GROUP BY source ORDER BY n DESC")
        return {
            "membership_rows": (row["n"] if row else 0) or 0,
            "distinct_symbols": (symbols["n"] if symbols else 0) or 0,
            "inactive_rows": (row["inactive"] if row else 0) or 0,
            "rows_with_cik": (row["with_cik"] if row else 0) or 0,
            "rows_with_exchange": (row["with_exchange"] if row else 0) or 0,
            "by_source": [dict(r) for r in sources],
            "point_in_time": self.has_membership(),
        }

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
            "WHERE effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?) "
            "ORDER BY symbol",
            (as_of_date, as_of_date),
        )
        return [r["symbol"] for r in rows]

    def all_symbols(self) -> list[str]:
        rows = self.db.query(
            "SELECT DISTINCT symbol FROM universe_membership ORDER BY symbol")
        return [r["symbol"] for r in rows]

    def has_membership(self) -> bool:
        row = self.db.query_one("SELECT COUNT(*) AS n FROM universe_membership")
        return bool(row and row["n"] > 0)

    def coverage_note(self) -> str:
        if not self.has_membership():
            return (
                "No point-in-time universe is loaded. Any universe is the set of "
                "symbols with data, which is subject to survivorship bias. Results "
                "must be read with that limitation in mind."
            )
        stats = self.coverage_stats()
        sources = ", ".join(s["source"] for s in stats["by_source"]) or "unspecified"
        inactive = stats["inactive_rows"]
        if inactive:
            return (
                f"Point-in-time universe loaded from {sources}: "
                f"{stats['distinct_symbols']} symbols, {inactive} rows for "
                f"delisted/inactive/renamed entities. Survivorship bias is "
                "reduced but not eliminated: coverage depends on the source, and "
                "price history for delisted names may still be absent."
            )
        return (
            f"Universe membership loaded from {sources} "
            f"({stats['distinct_symbols']} symbols) but contains NO inactive/"
            "delisted rows. If those came from a current-listing list, the "
            "universe is still survivorship-biased for historical dates."
        )

    def export(self) -> str:
        rows = self.db.query(
            "SELECT symbol, effective_from, effective_to, reason, source, cik, "
            "exchange, entity_name, security_type "
            "FROM universe_membership ORDER BY symbol, effective_from")
        return json.dumps([dict(r) for r in rows], indent=2)

    def export_csv(self, path: str) -> int:
        """Write stored membership back to a CSV in the import schema."""
        import csv
        rows = self.db.query(
            "SELECT symbol, effective_from, effective_to, reason, source, cik, "
            "exchange, entity_name, security_type "
            "FROM universe_membership ORDER BY symbol, effective_from")
        cols = ["symbol", "effective_from", "effective_to", "reason", "source",
                "cik", "exchange", "entity_name", "security_type"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: ("" if r[c] is None else r[c]) for c in cols})
        return len(rows)
