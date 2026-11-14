"""Tests for the free point-in-time universe source pipeline.

Offline: the HTTP choke point (``PitSourceClient._get``) is subclassed to serve
fixture text, so no test touches the network. The fixture data is small and
hand-written so the expected windows are checkable by eye.
"""
from __future__ import annotations

import os
import tempfile
import unittest

from pal.data.pit_sources import (
    PIT_SOURCES,
    PitSourceClient,
    build_pit_universe,
    enrich_with_cik,
    merge_windows,
    parse_daily_snapshots,
    parse_ticker_windows,
)
from pal.data.universe import Universe
from pal.db import Database


def _db() -> Database:
    path = os.path.join(tempfile.mkdtemp(), "pit.sqlite3")
    db = Database(path)
    db.initialize()
    return db


class _FakeClient(PitSourceClient):
    """A PitSourceClient whose transport is replaced by canned text."""

    def __init__(self, payloads: dict[str, str]):
        super().__init__(cache_dir=None)
        self.payloads = payloads

    def fetch(self, source) -> str:  # type: ignore[override]
        if source.key not in self.payloads:
            raise AssertionError(f"no fixture for {source.key}")
        return self.payloads[source.key]


WINDOWS_CSV = """ticker,start_date,end_date
A,2000-06-05,
AABA,1999-12-08,2017-06-19
AAL,1996-01-02,1997-01-15
AAL,2015-03-23,2024-09-23
"""

SNAPSHOTS_CSV = """date,tickers
2020-01-02,"AAA,BBB,CCC"
2020-01-03,"AAA,BBB,CCC"
2020-01-06,"AAA,CCC"
2020-01-07,"AAA,CCC,DDD"
2020-01-08,"AAA,DDD"
"""


class TestTickerWindowParser(unittest.TestCase):
    def test_blank_end_is_open_ended(self):
        rows = parse_ticker_windows(WINDOWS_CSV, source_key="s")
        a = [r for r in rows if r["symbol"] == "A"][0]
        self.assertIsNone(a["effective_to"])
        self.assertEqual(a["effective_from"], "2000-06-05")

    def test_reused_ticker_yields_two_windows(self):
        rows = parse_ticker_windows(WINDOWS_CSV, source_key="s")
        aal = [r for r in rows if r["symbol"] == "AAL"]
        self.assertEqual(len(aal), 2)
        self.assertEqual(aal[0]["effective_to"], "1997-01-15")
        self.assertEqual(aal[1]["effective_from"], "2015-03-23")

    def test_missing_required_column_raises(self):
        with self.assertRaises(ValueError):
            parse_ticker_windows("foo,bar\n1,2\n", source_key="s")

    def test_blank_rows_skipped(self):
        rows = parse_ticker_windows("ticker,start_date,end_date\n,,\n", source_key="s")
        self.assertEqual(rows, [])


class TestDailySnapshotParser(unittest.TestCase):
    def test_contiguous_days_form_one_window(self):
        w = parse_daily_snapshots(SNAPSHOTS_CSV, source_key="s")
        aaa = [r for r in w if r["symbol"] == "AAA"][0]
        self.assertEqual(aaa["effective_from"], "2020-01-02")
        self.assertIsNone(aaa["effective_to"])  # present on the final day

    def test_dropout_closes_window_without_inventing_dates(self):
        w = parse_daily_snapshots(SNAPSHOTS_CSV, source_key="s")
        bbb = [r for r in w if r["symbol"] == "BBB"]
        self.assertEqual(len(bbb), 1)
        self.assertEqual(bbb[0]["effective_from"], "2020-01-02")
        self.assertEqual(bbb[0]["effective_to"], "2020-01-03")

    def test_late_entry_and_final_day_is_open_ended(self):
        # DDD first appears 2020-01-07 and is still present on the final
        # snapshot (2020-01-08), so its window is open-ended.
        w = parse_daily_snapshots(SNAPSHOTS_CSV, source_key="s")
        ddd = [r for r in w if r["symbol"] == "DDD"][0]
        self.assertEqual(ddd["effective_from"], "2020-01-07")
        self.assertIsNone(ddd["effective_to"])

    def test_dropout_on_final_day_closes_window(self):
        # CCC is present through 2020-01-07 but absent on 2020-01-08, so it
        # closes on its last-seen day rather than surviving.
        w = parse_daily_snapshots(SNAPSHOTS_CSV, source_key="s")
        ccc = [r for r in w if r["symbol"] == "CCC"][0]
        self.assertEqual(ccc["effective_from"], "2020-01-02")
        self.assertEqual(ccc["effective_to"], "2020-01-07")

    def test_missing_column_raises(self):
        with self.assertRaises(ValueError):
            parse_daily_snapshots("date,other\n2020-01-02,x\n", source_key="s")


class TestMergeWindows(unittest.TestCase):
    def test_identical_windows_from_two_sources_collapse(self):
        rows = [
            {"symbol": "A", "effective_from": "2000-01-01", "effective_to": None,
             "source": "s1", "reason": "r", "security_type": "equity"},
            {"symbol": "A", "effective_from": "2000-01-01", "effective_to": None,
             "source": "s2", "reason": "r", "security_type": "equity"},
        ]
        merged, conflicts = merge_windows(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source"], "s1+s2")
        self.assertEqual(conflicts, [])

    def test_end_date_disagreement_resolved_by_precedence_and_recorded(self):
        rows = [
            {"symbol": "A", "effective_from": "2000-01-01", "effective_to": "2010-01-01",
             "source": "fja05680_sp500_windows", "reason": "r", "security_type": "equity"},
            {"symbol": "A", "effective_from": "2000-01-01", "effective_to": "2012-01-01",
             "source": "chinobing_sp500_daily", "reason": "r", "security_type": "equity"},
        ]
        merged, conflicts = merge_windows(rows)
        self.assertEqual(len(merged), 1)  # resolved to one row
        # chinobing has precedence (daily resolution)
        self.assertEqual(merged[0]["effective_to"], "2012-01-01")
        self.assertEqual(merged[0]["source"], "chinobing_sp500_daily")
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["symbol"], "A")
        self.assertEqual(conflicts[0]["chosen_source"], "chinobing_sp500_daily")
        self.assertIn("fja05680_sp500_windows", conflicts[0]["candidates"])


class TestBuildPitUniverse(unittest.TestCase):
    def test_build_loads_windows_and_reports_coverage(self):
        db = _db()
        client = _FakeClient({
            "fja05680_sp500_windows": WINDOWS_CSV,
            "chinobing_sp500_daily": SNAPSHOTS_CSV,
        })
        out = build_pit_universe(db=db, client=client)
        # distinct symbols across both fixtures: A, AABA, AAL, AAA, BBB, CCC, DDD
        self.assertEqual(out["totals"]["distinct_symbols"], 7)
        # no duplicates: merging collapses nothing here (disjoint windows)
        self.assertEqual(out["merge"]["conflicts"], [])
        self.assertEqual(out["refused"], [])
        self.assertTrue(all(s["license"] == "MIT" for s in out["sources"]))
        self.assertTrue(out["gaps"])

    def test_overlapping_window_from_two_sources_is_stored_once(self):
        db = _db()
        # both sources report the same S&P 500 window for AAA
        client = _FakeClient({
            "fja05680_sp500_windows": "ticker,start_date,end_date\nAAA,1996-01-02,\n",
            "chinobing_sp500_daily": "date,tickers\n1996-01-02,\"AAA\"\n1996-01-03,\"AAA\"\n",
        })
        out = build_pit_universe(db=db, client=client)
        self.assertEqual(out["merge"]["windows_before"], 2)
        self.assertEqual(out["merge"]["windows_after"], 1)  # collapsed
        self.assertEqual(out["totals"]["membership_rows"], 1)
        row = db.query_one("SELECT source FROM universe_membership WHERE symbol='AAA'")
        self.assertEqual(row["source"], "chinobing_sp500_daily+fja05680_sp500_windows")

    def test_as_of_query_drops_delisted(self):
        db = _db()
        client = _FakeClient({"fja05680_sp500_windows": WINDOWS_CSV})
        build_pit_universe(db=db, sources=["fja05680_sp500_windows"], client=client)
        u = Universe(db)
        self.assertIn("AABA", u.as_of("2010-01-01"))
        self.assertNotIn("AABA", u.as_of("2020-01-01"))  # delisted 2017

    def test_rerun_is_idempotent(self):
        db = _db()
        client = _FakeClient({"fja05680_sp500_windows": WINDOWS_CSV})
        first = build_pit_universe(db=db, sources=["fja05680_sp500_windows"], client=client)
        second = build_pit_universe(db=db, sources=["fja05680_sp500_windows"], client=client)
        self.assertEqual(first["merge"]["inserted"], 4)
        self.assertEqual(second["merge"]["inserted"], 0)
        self.assertEqual(second["merge"]["skipped_existing"], 4)
        self.assertEqual(second["totals"]["membership_rows"], 4)

    def test_unlicensed_source_refused_by_default(self):
        db = _db()
        client = _FakeClient({})
        out = build_pit_universe(db=db, sources=["janalytics_us_listed"], client=client)
        self.assertEqual(out["sources"], [])
        self.assertEqual(len(out["refused"]), 1)
        self.assertIn("no licence", out["refused"][0]["reason"])

    def test_unknown_source_raises(self):
        with self.assertRaises(ValueError):
            build_pit_universe(db=_db(), sources=["nope"], client=_FakeClient({}))

    def test_export_csv_round_trips(self):
        db = _db()
        client = _FakeClient({"fja05680_sp500_windows": WINDOWS_CSV})
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pit.csv")
            out = build_pit_universe(db=db, sources=["fja05680_sp500_windows"],
                                     client=client, export_csv=path)
            self.assertTrue(os.path.exists(path))
            self.assertEqual(out["export"]["rows"], 4)
            # re-import into a fresh DB
            db2 = _db()
            n = Universe(db2).load_csv(path)["inserted"]
            self.assertEqual(n, 4)

    def test_ticker_reuse_counted_per_source(self):
        db = _db()
        client = _FakeClient({"fja05680_sp500_windows": WINDOWS_CSV})
        out = build_pit_universe(db=db, sources=["fja05680_sp500_windows"], client=client)
        self.assertEqual(out["ticker_reuse"]["reused_symbols"], 1)  # AAL
        self.assertEqual(out["ticker_reuse"]["by_source"]["fja05680_sp500_windows"], 1)


class _FakeEdgar:
    def ticker_exchange_map(self, **kw):
        return [{"cik": 320193, "ticker": "AAA"}, {"cik": 789019, "ticker": "DDD"}]


class TestCikEnrichment(unittest.TestCase):
    def test_enriches_known_current_symbols_only(self):
        db = _db()
        client = _FakeClient({
            "fja05680_sp500_windows": WINDOWS_CSV,
            "chinobing_sp500_daily": SNAPSHOTS_CSV,
        })
        build_pit_universe(db=db, client=client)
        out = enrich_with_cik(db=db, edgar=_FakeEdgar())
        self.assertEqual(out["enriched"], 2)  # AAA + DDD
        self.assertGreater(out["unmatched"], 0)
        row = db.query_one("SELECT cik FROM universe_membership WHERE symbol='AAA' LIMIT 1")
        self.assertEqual(row["cik"], 320193)


class TestSourceRegistry(unittest.TestCase):
    def test_every_source_declares_licence_and_limitations(self):
        for key, s in PIT_SOURCES.items():
            self.assertTrue(s.title)
            self.assertTrue(s.page)
            self.assertTrue(s.coverage)
            self.assertTrue(s.limitations)
            # a non-redistributable source must state it has no licence
            if not s.redistributable:
                self.assertIsNone(s.license)

    def test_expected_sources_present(self):
        for key in ("fja05680_sp500_windows", "chinobing_sp500_daily"):
            self.assertIn(key, PIT_SOURCES)
            self.assertTrue(PIT_SOURCES[key].redistributable)


if __name__ == "__main__":
    unittest.main()
