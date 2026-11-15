"""Coverage and provenance reporting.

A research platform is only as honest as its accounting of what it does *not*
have. This module produces a single report that answers, for the data currently
loaded:

* what datasets exist, over what window, at what completeness;
* which universe and security-master coverage is present;
* which ingestion attempts failed (so missing data is visible);
* which capability the platform **cannot** satisfy with the free sources wired
  in, stated explicitly rather than left for the researcher to discover by
  getting an empty result.

The capability section is static knowledge about the free sources (verified
against the live endpoints during development) and is deliberately pessimistic:
it lists the gaps, not the aspirations.
"""
from __future__ import annotations

from pal.data.ingest import IngestionManifest
from pal.data.security_master import SecurityMaster
from pal.data.service import MarketDataService
from pal.data.universe import Universe
from pal.db import Database

# Capabilities the free, no-key sources wired into this platform cannot satisfy.
# Each entry names the gap and the cheapest realistic way to close it. Costs are
# order-of-magnitude list prices as of 2026 and must be re-checked before buying.
FREE_SOURCE_GAPS = [
    {
        "capability": "Delisted / inactive stock OHLCV",
        "status": "unavailable from free sources",
        "detail": ("Yahoo (via yfinance) and Stooq return zero rows for a delisted "
                   "ticker (verified: TWTR, LEHMQ, ENRNQ all 404/empty). EDGAR "
                   "proves the company existed and when, but serves no prices. "
                   "Honest historical small-cap research therefore cannot include "
                   "delisted names' prices without a paid feed."),
        "closest_free": "EDGAR identity + filing-activity universe (no prices)",
        "paid_options": ["Polygon.io", "Nasdaq Data Link (formerly Quandl)",
                         "Databento", "EODHD", "Tiingo"],
    },
    {
        "capability": "Individual futures contract history",
        "status": "unavailable from free sources",
        "detail": ("Yahoo serves only a pre-spliced continuous front-month series "
                   "and rejects individual contract tickers (verified: "
                   "MNQZ24.CME / ESZ24.CME return 'No data found'). Building an "
                   "honest roll-aware series needs per-contract bars, which must "
                   "be supplied (CSV) or bought."),
        "closest_free": "CSV import of per-contract bars -> pal continuous splice",
        "paid_options": ["Databento (CME MDP)", "Barchart OnDemand",
                         "CME DataMine"],
    },
    {
        "capability": "Point-in-time float / shares outstanding",
        "status": "unavailable from free sources",
        "detail": ("Yahoo exposes only the CURRENT float, applied to every bar; it "
                   "is wrong for historical bars after any share-count change. "
                   "Point-in-time float requires a fundamentals history."),
        "closest_free": "EDGAR share-count from cover pages (periodic, lagged)",
        "paid_options": ["Polygon.io", "Financial Modeling Prep", "Sharadar (SF1)"],
    },
    {
        "capability": "One-minute intraday history beyond ~30-60 days",
        "status": "partial / capped",
        "detail": ("Yahoo caps 1-minute bars to the last ~7-30 days and coarser "
                   "intraday to ~60 days (730 days for hourly). Long intraday "
                   "history is not free."),
        "closest_free": "Yahoo intraday within the rolling window",
        "paid_options": ["Polygon.io", "Databento", "Alpaca", "FirstRate Data"],
    },
    {
        "capability": "Historical corporate-action-adjusted prices (audited)",
        "status": "unverified from free sources",
        "detail": ("Yahoo returns adjusted prices but the adjustment method is not "
                   "documented or audited, and the platform records it as "
                   "'not verified'. Splits/dividends cannot be independently "
                   "reconciled from a free feed."),
        "closest_free": "Yahoo auto_adjust=False raw + platform records the gap",
        "paid_options": ["Polygon.io", "Nasdaq Data Link", "CRSP (academic)"],
    },
    {
        "capability": "Historical news / catalyst timestamps",
        "status": "partial",
        "detail": ("pal.catalyst reads SEC EDGAR filings at acceptance time "
                   "(8-K items, registration statements, 424B, EFFECT, S-8, Form 25) "
                   "and can attach recent yfinance headlines plus the current "
                   "Nasdaq and NYSE halt lists. That is not a historical news "
                   "archive: EDGAR submissions are the recent window plus older "
                   "shards, phrase rules miss paraphrases, yfinance headlines are "
                   "recent and unofficial, and the halt feeds are current lists. "
                   "A paid headline archive is still required for historical news."),
        "closest_free": "pal.catalyst (EDGAR acceptance times; recent headlines; current halts)",
        "paid_options": ["Benzinga", "RavenPack", "Polygon.io news"],
    },
]


class CoverageReport:
    def __init__(self, db: Database):
        self.db = db
        self.data = MarketDataService(db)
        self.universe = Universe(db)
        self.master = SecurityMaster(db)
        self.manifest = IngestionManifest(db)

    def dataset_coverage(self) -> dict:
        rows = self.db.query(
            "SELECT name, symbol, asset_class, interval, source, session, "
            "row_count, missing_bars, completeness, coverage_start, coverage_end, "
            "corporate_action, license FROM datasets ORDER BY asset_class, name")
        datasets = [dict(r) for r in rows]
        by_class: dict[str, dict] = {}
        for d in datasets:
            c = by_class.setdefault(d["asset_class"] or "unknown",
                                    {"datasets": 0, "rows": 0, "sessions": set()})
            c["datasets"] += 1
            c["rows"] += d["row_count"] or 0
            if d["session"]:
                c["sessions"].add(d["session"])
        for c in by_class.values():
            c["sessions"] = sorted(c["sessions"])
        return {"datasets": datasets, "by_asset_class": by_class,
                "count": len(datasets)}

    def universe_coverage(self) -> dict:
        return {"stats": self.universe.coverage_stats(),
                "note": self.universe.coverage_note()}

    def identity_coverage(self) -> dict:
        return self.master.stats()

    def ingestion_health(self) -> dict:
        return {"summary": self.manifest.summary(),
                "recent_failures": self.manifest.failures(limit=20)}

    def gaps(self) -> list[dict]:
        return FREE_SOURCE_GAPS

    def build(self) -> dict:
        return {
            "datasets": self.dataset_coverage(),
            "universe": self.universe_coverage(),
            "identity": self.identity_coverage(),
            "ingestion": self.ingestion_health(),
            "unsatisfied_capabilities": self.gaps(),
        }

    def render_text(self) -> str:
        r = self.build()
        lines = []
        lines.append("=== dataset coverage ===")
        dc = r["datasets"]
        if not dc["count"]:
            lines.append("  (no datasets loaded)")
        for d in dc["datasets"]:
            lines.append(
                f"  {d['name']:<28} {d['asset_class']:<8} {d['interval']:<4} "
                f"rows={d['row_count']:<7} completeness={d['completeness']} "
                f"{d['coverage_start']}..{d['coverage_end']}")
            lines.append(f"      source={d['source']} session={d['session']} "
                         f"corp_action={d['corporate_action']}")
        lines.append("=== universe ===")
        u = r["universe"]["stats"]
        lines.append(f"  membership_rows={u['membership_rows']} "
                     f"distinct_symbols={u['distinct_symbols']} "
                     f"inactive_rows={u['inactive_rows']} "
                     f"point_in_time={u['point_in_time']}")
        lines.append(f"  {r['universe']['note']}")
        lines.append("=== identity (security master) ===")
        m = r["identity"]
        lines.append(f"  securities={m['securities']} active={m['active']} "
                     f"inactive={m['inactive']} symbol_rows={m['symbol_rows']} "
                     f"reused_symbols={len(m['reused_symbols'])}")
        lines.append("=== ingestion health ===")
        ing = r["ingestion"]["summary"]
        lines.append(f"  by_status={ing['by_status']}")
        for s in ing["by_source"]:
            lines.append(f"  {s['source']:<22} runs={s['n']} failed={s['failed']}")
        lines.append("=== unsatisfied capabilities (free sources) ===")
        for g in r["unsatisfied_capabilities"]:
            lines.append(f"  - {g['capability']}: {g['status']}")
        return "\n".join(lines)
