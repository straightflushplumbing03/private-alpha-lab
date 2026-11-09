"""Security master: stable identity, historical ticker mapping and delisting.

Why a security master and not just tickers
------------------------------------------
A ticker is a *label*, not an identity. Tickers change (FB -> META), they get
reused by unrelated companies after a delisting, and a company can carry several
tickers across its life. A backtest that keys only on the string "AAPL" is
quietly wrong the moment a symbol is reused or renamed. The stable identifier is
the SEC CIK: it follows the issuing company across renames and survives
delisting.

This module stores three things, all CIK-anchored where a CIK is known:

* ``securities`` — one row per identity (CIK, legal name, exchange, type).
* ``security_symbols`` — the ticker(s) a security traded under, each over a
  half-open date range, so ``resolve(symbol, as_of)`` returns the *right*
  company for a historical date and ``symbols_for(cik)`` returns the history.
* ``security_names`` — legal-name history (EDGAR former names).

Honesty rules
-------------
* A ticker is only recorded with a date range when a date is defensible. When
  EDGAR gives only a current snapshot (the ticker/exchange map), the symbol is
  recorded from the snapshot date forward, and the row's ``source`` says so. The
  platform never back-dates a symbol to a date it cannot support.
* ``is_active`` reflects whether the source currently lists a ticker. A security
  with no current ticker is *inactive* — delisted, acquired, bankrupt or renamed
  away — which is exactly the population a survivorship-biased universe drops.
"""
from __future__ import annotations

from dataclasses import dataclass

from pal.db import Database


@dataclass
class Security:
    id: int
    cik: int | None
    entity_name: str | None
    security_type: str
    exchange: str | None
    is_active: bool

    def to_dict(self) -> dict:
        return {"id": self.id, "cik": self.cik, "entity_name": self.entity_name,
                "security_type": self.security_type, "exchange": self.exchange,
                "is_active": self.is_active}


class SecurityMaster:
    """Read/write access to the identity tables."""

    def __init__(self, db: Database):
        self.db = db

    # -- writes ----------------------------------------------------------
    def upsert_security(self, *, cik: int | None, entity_name: str | None,
                        exchange: str | None = None,
                        security_type: str = "equity",
                        is_active: bool = True,
                        source: str | None = None,
                        first_seen: str | None = None,
                        last_seen: str | None = None) -> int:
        """Insert or update one security, returning its id.

        A security is keyed by CIK when one is known. Without a CIK there is no
        stable key, so the caller must supply one — silently minting a synthetic
        id would defeat the purpose of the master.
        """
        if cik is None:
            raise ValueError("upsert_security requires a cik (the stable key)")
        with self.db.connect() as conn:
            row = conn.execute("SELECT id FROM securities WHERE cik=?", (cik,)).fetchone()
            if row is None:
                cur = conn.execute(
                    "INSERT INTO securities (cik, entity_name, security_type, exchange, "
                    "first_seen, last_seen, is_active, source) VALUES (?,?,?,?,?,?,?,?)",
                    (cik, entity_name, security_type, exchange,
                     first_seen, last_seen, 1 if is_active else 0, source))
                return int(cur.lastrowid)
            # Update the mutable fields; never downgrade a known name to null.
            conn.execute(
                "UPDATE securities SET entity_name=COALESCE(?, entity_name), "
                "exchange=COALESCE(?, exchange), security_type=COALESCE(?, security_type), "
                "is_active=?, first_seen=COALESCE(first_seen, ?), "
                "last_seen=COALESCE(?, last_seen), source=COALESCE(?, source) "
                "WHERE cik=?",
                (entity_name, exchange, security_type, 1 if is_active else 0,
                 first_seen, last_seen, source, cik))
            return int(row["id"])

    def add_symbol(self, *, security_id: int, symbol: str, effective_from: str,
                   effective_to: str | None = None, exchange: str | None = None,
                   source: str | None = None) -> None:
        if not symbol or not effective_from:
            raise ValueError("add_symbol requires symbol and effective_from")
        self.db.execute(
            "INSERT OR IGNORE INTO security_symbols "
            "(security_id, symbol, effective_from, effective_to, exchange, source) "
            "VALUES (?,?,?,?,?,?)",
            (security_id, symbol.upper(), effective_from, effective_to, exchange, source))

    def add_name(self, *, security_id: int, name: str,
                 effective_from: str | None = None,
                 effective_to: str | None = None, source: str | None = None) -> None:
        if not name:
            return
        self.db.execute(
            "INSERT OR IGNORE INTO security_names "
            "(security_id, name, effective_from, effective_to, source) VALUES (?,?,?,?,?)",
            (security_id, name, effective_from, effective_to, source))

    def record_entity(self, *, cik: int, entity_name: str | None,
                      exchange: str | None = None, security_type: str = "equity",
                      ticker: str | None = None, former_names: list[dict] | None = None,
                      effective_from: str | None = None,
                      effective_to: str | None = None,
                      source: str = "sec_edgar") -> int:
        """Write one EDGAR-style entity into the master.

        ``effective_from`` bounds the *current* ticker's validity (the first
        filing date is a defensible lower bound). ``effective_to`` is set for an
        inactive filer. Former names are stored in the name history.
        """
        sid = self.upsert_security(
            cik=cik, entity_name=entity_name, exchange=exchange,
            security_type=security_type,
            is_active=bool(ticker) and effective_to is None,
            source=source, first_seen=effective_from, last_seen=effective_to)
        if ticker and effective_from:
            self.add_symbol(security_id=sid, symbol=ticker,
                            effective_from=effective_from,
                            effective_to=effective_to, exchange=exchange,
                            source=source)
        for fn in (former_names or []):
            self.add_name(security_id=sid, name=fn.get("name"),
                          effective_from=(fn.get("from") or "")[:10] or None,
                          effective_to=(fn.get("to") or "")[:10] or None,
                          source=source)
        if entity_name:
            self.add_name(security_id=sid, name=entity_name,
                          effective_from=effective_from, source=source)
        return sid

    # -- reads -----------------------------------------------------------
    def resolve(self, symbol: str, as_of: str) -> dict | None:
        """Return the security that traded under ``symbol`` on ``as_of``.

        A symbol is bound to a security over [effective_from, effective_to]. If
        a symbol was reused, the row whose window contains ``as_of`` wins; when
        no window contains it, the most recent prior binding is returned with a
        flag so the caller can see the date is outside the known window rather
        than getting a silent wrong answer.
        """
        rows = self.db.query(
            "SELECT ss.symbol, ss.effective_from, ss.effective_to, ss.exchange, "
            "s.id AS security_id, s.cik, s.entity_name, s.is_active, s.security_type "
            "FROM security_symbols ss JOIN securities s ON s.id = ss.security_id "
            "WHERE ss.symbol=? ORDER BY ss.effective_from", (symbol.upper(),))
        if not rows:
            return None
        for r in rows:
            end = r["effective_to"]
            if r["effective_from"] <= as_of and (end is None or as_of <= end):
                return {**dict(r), "in_window": True}
        prior = [r for r in rows if r["effective_from"] <= as_of]
        chosen = prior[-1] if prior else rows[0]
        return {**dict(chosen), "in_window": False}

    def symbols_for(self, cik: int) -> list[dict]:
        rows = self.db.query(
            "SELECT symbol, effective_from, effective_to, exchange FROM "
            "security_symbols WHERE security_id=(SELECT id FROM securities WHERE cik=?) "
            "ORDER BY effective_from", (cik,))
        return [dict(r) for r in rows]

    def names_for(self, cik: int) -> list[dict]:
        rows = self.db.query(
            "SELECT name, effective_from, effective_to FROM security_names "
            "WHERE security_id=(SELECT id FROM securities WHERE cik=?) "
            "ORDER BY effective_from", (cik,))
        return [dict(r) for r in rows]

    def lookup(self, cik: int) -> Security | None:
        row = self.db.query_one("SELECT * FROM securities WHERE cik=?", (cik,))
        if row is None:
            return None
        return Security(id=int(row["id"]), cik=row["cik"],
                        entity_name=row["entity_name"],
                        security_type=row["security_type"],
                        exchange=row["exchange"],
                        is_active=bool(row["is_active"]))

    def stats(self) -> dict:
        sec = self.db.query_one("SELECT COUNT(*) AS n FROM securities")
        act = self.db.query_one(
            "SELECT COUNT(*) AS n FROM securities WHERE is_active=1")
        sym = self.db.query_one(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT symbol) AS d FROM security_symbols")
        reused = self.db.query(
            "SELECT symbol, COUNT(DISTINCT security_id) AS c FROM security_symbols "
            "GROUP BY symbol HAVING c > 1 ORDER BY c DESC")
        sources = self.db.query(
            "SELECT COALESCE(source,'unspecified') AS source, COUNT(*) AS n "
            "FROM securities GROUP BY source ORDER BY n DESC")
        return {
            "securities": (sec["n"] if sec else 0) or 0,
            "active": (act["n"] if act else 0) or 0,
            "inactive": ((sec["n"] if sec else 0) or 0) - ((act["n"] if act else 0) or 0),
            "symbol_rows": (sym["n"] if sym else 0) or 0,
            "distinct_symbols": (sym["d"] if sym else 0) or 0,
            "reused_symbols": [dict(r) for r in reused],
            "by_source": [dict(r) for r in sources],
        }
