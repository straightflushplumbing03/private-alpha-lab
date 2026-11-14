"""Free point-in-time universe sources.

This module acquires, parses and loads the best *legally usable* free historical
US-equities universe data available, into the platform's existing
``universe_membership`` / security-master tables. It is the acquisition layer
that sits in front of ``pal.data.universe.Universe``; it does not reimplement
membership storage, validation or the point-in-time query.

Design rules
------------
* **Licence first.** Every source carries its licence and whether its data may
  be redistributed. A source with no licence is listed but refused by default
  (``allow_unlicensed=False``); we do not launder an unlicensed dataset into the
  repository. This is a legal constraint, not a preference.
* **No fabrication.** A parser only emits dates the source actually states. A
  still-listed ticker gets an open-ended window (``effective_to=None``); a
  removed one gets the removal date the source gives. We never invent a
  delisting date, a float, or a membership interval.
* **Point-in-time, not current.** These sources give *windows* of membership
  (start and end dates), so a symbol drops out of the universe when it was
  removed. A current-listing file is explicitly not treated as a historical
  universe.
* **Idempotent.** Re-running skips rows already present for a source, so the
  build can be repeated without duplicating membership.

What is deliberately absent
---------------------------
Free sources do **not** provide point-in-time share float or market cap, and do
**not** provide delisted price history. This module recovers membership windows
and identity; it does not and cannot manufacture float or prices. That gap is
reported, never papered over.
"""
from __future__ import annotations

import csv
import io
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from pal.data.ingest import IngestionManifest
from pal.data.universe import Universe
from pal.db import Database

DEFAULT_USER_AGENT = "PrivateAlphaLab research contact@example.com"


# -- source registry -----------------------------------------------------

@dataclass(frozen=True)
class PitSource:
    """A free historical-universe source and its terms of use.

    ``redistributable`` is False when the repository states no licence (or a
    non-redistributable one): the data may still be *fetched and used locally*
    for research if you accept the risk, but it must not be committed to the
    repository or shipped to a third party.
    """

    key: str
    title: str
    page: str
    url: str
    kind: str            # "ticker_windows" | "daily_snapshots"
    license: str | None
    redistributable: bool
    coverage: str
    limitations: str
    columns: str


PIT_SOURCES: dict[str, PitSource] = {
    "fja05680_sp500_windows": PitSource(
        key="fja05680_sp500_windows",
        title="S&P 500 historical components — ticker start/end windows",
        page="https://github.com/fja05680/sp500",
        url=("https://raw.githubusercontent.com/fja05680/sp500/HEAD/"
             "sp500_ticker_start_end.csv"),
        kind="ticker_windows",
        license="MIT",
        redistributable=True,
        coverage=("Every S&P 500 constituent ticker since 1996-01-02, one row "
                  "per membership window with an explicit start and (for removed "
                  "names) end date."),
        limitations=("S&P 500 only — large caps, no broad small/micro-cap "
                     "coverage. No float, no prices. Index membership is a "
                     "survivorship-unbiased universe for large caps but is not "
                     "the full US listing universe."),
        columns="ticker,start_date,end_date",
    ),
    "chinobing_sp500_daily": PitSource(
        key="chinobing_sp500_daily",
        title="S&P 500 historical constituents — daily snapshots 1996→present",
        page="https://github.com/chinobing/historical_sp500_constituents",
        url=("https://raw.githubusercontent.com/chinobing/"
             "historical_sp500_constituents/HEAD/sp_500_historical_components.csv"),
        kind="daily_snapshots",
        license="MIT",
        redistributable=True,
        coverage=("One row per trading day from 1996-01-02, listing the tickers "
                  "in the index that day. Reconstructed here into contiguous "
                  "membership windows."),
        limitations=("S&P 500 only. Reconstructed windows inherit the source's "
                     "daily granularity; a name that left and rejoined the index "
                     "appears as separate windows."),
        columns="date,tickers",
    ),
    # Listed for completeness and transparency. NOT redistributable (no licence).
    "janalytics_us_listed": PitSource(
        key="janalytics_us_listed",
        title="US listed companies (current) with fundamentals — NO LICENCE",
        page="https://github.com/JANalytics/us-stock-universe",
        url=("https://raw.githubusercontent.com/JANalytics/us-stock-universe/"
             "HEAD/us_listed_companies.csv"),
        kind="current_only",
        license=None,
        redistributable=False,
        coverage=("~5,300 *currently listed* US companies with SEC-derived "
                  "fundamentals and current public float."),
        limitations=("CURRENT LISTING ONLY — using it as a historical universe "
                     "is survivorship-biased. Repository states NO LICENCE, so "
                     "the data must not be committed or redistributed. Refused "
                     "by default."),
        columns="Ticker,Issuer Name,... (189 columns)",
    ),
    "johnbrick_sp500_data": PitSource(
        key="johnbrick_sp500_data",
        title="S&P 500 price history — NO LICENCE",
        page="https://github.com/Johnbrick123/sp500-data",
        url="https://github.com/Johnbrick123/sp500-data",
        kind="current_only",
        license=None,
        redistributable=False,
        coverage="S&P 500 daily prices claimed back to 1995.",
        limitations=("Repository states NO LICENCE. Refused by default; a "
                     "repository must not redistribute data whose terms are "
                     "unknown."),
        columns="(prices)",
    ),
}


# -- parsers -------------------------------------------------------------

def parse_ticker_windows(text: str, *, source_key: str) -> list[dict]:
    """Parse a ``ticker,start_date,end_date`` CSV into membership rows.

    A blank end date means the ticker is still a member (open-ended window).
    Only stated dates are emitted.
    """
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError(f"{source_key}: empty CSV")
    cols = {c.strip().lower(): c for c in reader.fieldnames if c}
    for req in ("ticker", "start_date"):
        if req not in cols:
            raise ValueError(f"{source_key}: missing column '{req}'")
    tcol, scol = cols["ticker"], cols["start_date"]
    ecol = cols.get("end_date")
    rows: list[dict] = []
    for r in reader:
        sym = (r.get(tcol) or "").strip().upper()
        start = (r.get(scol) or "").strip()[:10]
        if not sym or not start:
            continue
        end = (r.get(ecol) or "").strip()[:10] if ecol else ""
        rows.append({
            "symbol": sym,
            "effective_from": start,
            "effective_to": end or None,
            "reason": "sp500_member",
            "source": source_key,
            "security_type": "equity",
        })
    return rows


def parse_daily_snapshots(text: str, *, source_key: str) -> list[dict]:
    """Reconstruct contiguous membership windows from daily snapshots.

    Each row is ``date,tickers`` where tickers is a comma-separated list. A
    ticker present on consecutive days forms one window; a gap closes it and a
    reappearance opens a new one (so a leave/rejoin is two windows). A ticker
    still present on the final snapshot gets an open-ended window.
    """
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError(f"{source_key}: empty CSV")
    cols = {c.strip().lower(): c for c in reader.fieldnames if c}
    for req in ("date", "tickers"):
        if req not in cols:
            raise ValueError(f"{source_key}: missing column '{req}'")
    dcol, tcol = cols["date"], cols["tickers"]

    open_window: dict[str, str] = {}      # ticker -> start date
    last_seen: dict[str, str] = {}        # ticker -> last date present
    windows: list[dict] = []
    final_date: str | None = None

    for r in reader:
        day = (r.get(dcol) or "").strip()[:10]
        if not day:
            continue
        final_date = day
        present = {t.strip().upper() for t in (r.get(tcol) or "").split(",") if t.strip()}
        # close windows for tickers that dropped out since the previous day
        for sym in list(open_window):
            if sym not in present:
                windows.append(_window(sym, open_window.pop(sym),
                                       last_seen.pop(sym), source_key))
        for sym in present:
            if sym not in open_window:
                open_window[sym] = day
            last_seen[sym] = day

    for sym, start in open_window.items():
        end = None if last_seen.get(sym) == final_date else last_seen.get(sym)
        windows.append(_window(sym, start, end, source_key))
    return windows


def _window(symbol: str, start: str, end: str | None, source_key: str) -> dict:
    return {
        "symbol": symbol,
        "effective_from": start,
        "effective_to": end,
        "reason": "sp500_member",
        "source": source_key,
        "security_type": "equity",
    }


_PARSERS: dict[str, Callable[..., list[dict]]] = {
    "ticker_windows": parse_ticker_windows,
    "daily_snapshots": parse_daily_snapshots,
}


# -- transport -----------------------------------------------------------

class PitSourceClient:
    """Fetch source files with an on-disk cache.

    ``_get`` is the single choke point (as with ``EdgarUniverseSource``) so a
    test can subclass it and serve fixture text without touching the network.
    """

    def __init__(self, *, cache_dir=None, user_agent: str = DEFAULT_USER_AGENT,
                 timeout: float = 60.0):
        from pathlib import Path

        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.user_agent = user_agent
        self.timeout = timeout

    def _get(self, url: str, cache_name: str | None = None) -> bytes:
        if self.cache_dir and cache_name:
            cached = self.cache_dir / cache_name
            if cached.exists():
                return cached.read_bytes()
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
            body = resp.read()
        if self.cache_dir and cache_name:
            (self.cache_dir / cache_name).write_bytes(body)
        return body

    def fetch(self, source: PitSource) -> str:
        body = self._get(source.url, cache_name=f"{source.key}.csv")
        try:
            return body.decode("utf-8-sig")
        except UnicodeDecodeError:
            return body.decode("latin-1")


# -- build ---------------------------------------------------------------

def _existing_keys_all(db: Database) -> set[tuple[str, str, str | None]]:
    """Every membership window already stored, across all sources.

    Idempotency is keyed on the *window*, not on the source: a window already
    present (from any source) is not inserted again, so re-running a build that
    merges sources does not create duplicates.
    """
    rows = db.query(
        "SELECT symbol, effective_from, effective_to FROM universe_membership")
    return {(r["symbol"], r["effective_from"], r["effective_to"]) for r in rows}


# When two sources disagree about a window, prefer the source that observes the
# index composition at higher resolution. Daily snapshots see the exact day a
# name leaves; a start/end table states a coarser window. This order is applied
# only to break ties, and every tie is recorded as a conflict in the report.
DEFAULT_PRECEDENCE = ("chinobing_sp500_daily", "fja05680_sp500_windows")


def merge_windows(rows: list[dict],
                  precedence: tuple[str, ...] = DEFAULT_PRECEDENCE,
                  ) -> tuple[list[dict], list[dict]]:
    """Collapse membership windows reported by several sources.

    Windows are keyed by ``(symbol, effective_from)``. Two sources that agree on
    the whole window describe one fact and are stored once with both sources
    recorded (``"srcA+srcB"``). When sources disagree on the end date for the
    same ``(symbol, effective_from)``, one is chosen by ``precedence`` and the
    disagreement is returned in the conflicts list — never hidden.

    Storing two rows for the same ``(symbol, effective_from)`` would make
    ``as_of`` ambiguous (the symbol would match while *either* window holds), so
    resolution to one row is required, not merely tidy.
    """
    order = {src: i for i, src in enumerate(precedence)}
    grouped: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        grouped.setdefault((r["symbol"], r["effective_from"]), []).append(r)

    merged: list[dict] = []
    conflicts: list[dict] = []
    for (sym, start), group in grouped.items():
        ends = {r["effective_to"] for r in group}
        if len(ends) == 1:
            sources = sorted({r["source"] for r in group})
            base = dict(group[0])
            base["source"] = "+".join(sources)
            merged.append(base)
            continue
        # conflict: pick by precedence (unknown sources sort last, then name)
        ranked = sorted(group, key=lambda r: (order.get(r["source"], len(order)),
                                              r["source"]))
        chosen = ranked[0]
        conflicts.append({
            "symbol": sym,
            "effective_from": start,
            "candidates": {r["source"]: r["effective_to"] for r in group},
            "chosen_source": chosen["source"],
            "chosen_effective_to": chosen["effective_to"],
        })
        base = dict(chosen)
        merged.append(base)
    return merged, conflicts


def build_pit_universe(*, db: Database, sources: list[str] | None = None,
                       client: PitSourceClient | None = None,
                       export_csv: str | None = None,
                       allow_unlicensed: bool = False) -> dict:
    """Fetch, parse and load the selected free PIT sources.

    Windows reported identically by several sources are merged (one row, both
    sources recorded) so the dataset has no duplicate securities; disagreements
    between sources are reported, not hidden. Returns per-source parse counts,
    merged coverage statistics, the licence of each source, ticker-reuse and
    source-conflict reports, and an explicit list of what could not be obtained.
    """
    client = client or PitSourceClient()
    universe = Universe(db)
    manifest = IngestionManifest(db)

    keys = sources or [k for k, s in PIT_SOURCES.items()
                       if s.redistributable and s.kind != "current_only"]
    unknown = [k for k in keys if k not in PIT_SOURCES]
    if unknown:
        raise ValueError(f"unknown PIT source(s): {unknown}")

    per_source: list[dict] = []
    collected: list[dict] = []
    refused: list[dict] = []

    for key in keys:
        src = PIT_SOURCES[key]
        if not src.redistributable and not allow_unlicensed:
            refused.append({"source": key, "license": src.license,
                            "reason": "no licence: not fetched by default"})
            continue
        if src.kind == "current_only":
            refused.append({"source": key, "license": src.license,
                            "reason": ("current-listing only; not a historical "
                                       "PIT universe")})
            continue

        with manifest.run(source=key, operation="pit_universe") as run:
            text = client.fetch(src)
            parsed = _PARSERS[src.kind](text, source_key=key)
            problems = Universe.validate_rows(parsed)
            if problems:
                raise ValueError(f"{key}: source failed validation: "
                                 f"{'; '.join(problems[:5])}")
            run.rows_written = len(parsed)
            run.notes = f"parsed={len(parsed)}"
            collected.extend(parsed)
            per_source.append({
                "source": key,
                "title": src.title,
                "license": src.license,
                "redistributable": src.redistributable,
                "parsed_rows": len(parsed),
                "coverage": src.coverage,
                "limitations": src.limitations,
            })

    merged, conflicts = merge_windows(collected)
    problems = Universe.validate_rows(merged)
    if problems:
        raise ValueError(f"merged universe failed validation: "
                         f"{'; '.join(problems[:5])}")

    existing = _existing_keys_all(db)
    fresh = [r for r in merged
             if (r["symbol"], r["effective_from"], r["effective_to"]) not in existing]
    inserted = universe.add_many(fresh) if fresh else 0

    stats = universe.coverage_stats()
    report = {
        "sources": per_source,
        "refused": refused,
        "merge": {
            "windows_before": len(collected),
            "windows_after": len(merged),
            "collapsed": len(collected) - len(merged),
            "conflicts": conflicts,
            "inserted": inserted,
            "skipped_existing": len(merged) - inserted,
        },
        "totals": {
            "membership_rows": stats["membership_rows"],
            "distinct_symbols": stats["distinct_symbols"],
            "delisted_rows": stats["inactive_rows"],
            "rows_with_cik": stats["rows_with_cik"],
        },
        "ticker_reuse": _ticker_reuse(db),
        "gaps": [
            "No free point-in-time share float or market cap.",
            "No free delisted-stock price history (membership only).",
            "These sources cover the S&P 500, not the full US listing "
            "universe; broad small/micro-cap membership is not free.",
        ],
    }

    if export_csv:
        report["export"] = {"path": export_csv,
                            "rows": universe.export_csv(export_csv)}
    return report


def enrich_with_cik(*, db: Database, edgar=None) -> dict:
    """Attach the permanent identifier (CIK) to membership rows where known.

    Uses SEC's ``company_tickers_exchange.json`` (free, public domain). It maps
    *currently listed* tickers to CIKs only, so symbols that have since been
    delisted or renamed get no CIK from this source — that is reported, not
    hidden. This is the honest ceiling of free identity linkage.
    """
    from pal.data.edgar_universe import EdgarUniverseSource

    edgar = edgar or EdgarUniverseSource()
    mapping = edgar.ticker_exchange_map()
    by_symbol: dict[str, int] = {}
    for row in mapping:
        sym = (row.get("ticker") or "").strip().upper()
        if sym and row.get("cik"):
            by_symbol.setdefault(sym, int(row["cik"]))

    rows = db.query("SELECT id, symbol FROM universe_membership WHERE cik IS NULL")
    updated = 0
    for r in rows:
        cik = by_symbol.get(r["symbol"])
        if cik is not None:
            db.execute("UPDATE universe_membership SET cik=? WHERE id=?", (cik, r["id"]))
            updated += 1
    unmatched = len(rows) - updated
    return {
        "source": "sec_edgar_ticker_map",
        "candidates": len(rows),
        "enriched": updated,
        "unmatched": unmatched,
        "note": ("SEC maps current tickers only; delisted/renamed symbols get no "
                 "CIK here and remain without a permanent identifier."),
    }


def _ticker_reuse(db: Database) -> dict:
    """Symbols that hold more than one membership window *within a source*.

    Grouping across sources would count a symbol once per source and report
    almost everything as reused; reuse means the same ticker string binds to
    disjoint windows in one dataset (a rename, a leave/rejoin, or reuse).
    """
    rows = db.query(
        "SELECT source, symbol, COUNT(*) AS windows, "
        "COUNT(DISTINCT effective_from) AS starts "
        "FROM universe_membership GROUP BY source, symbol "
        "HAVING windows > 1 ORDER BY windows DESC")
    per_source: dict[str, int] = {}
    for r in rows:
        per_source[r["source"]] = per_source.get(r["source"], 0) + 1
    return {"reused_symbols": len(rows),
            "by_source": per_source,
            "examples": [dict(r) for r in rows[:10]]}
