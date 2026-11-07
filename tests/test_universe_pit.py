"""Point-in-time universe: EDGAR identity ingestion and membership validation.

These tests run entirely offline. Network paths (EDGAR HTTP) are exercised by
injecting a fake transport, so the suite is deterministic and does not depend on
sec.gov being reachable. Live EDGAR behaviour is covered by a separate,
skippable integration test in ``test_edgar_live.py``.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from pal.data.edgar_universe import EdgarEntity, EdgarError, EdgarUniverseSource
from pal.data.universe import Universe
from pal.db import Database


@pytest.fixture()
def universe(tmp_path):
    db = Database(tmp_path / "u.sqlite3")
    db.initialize()
    return Universe(db)


# -- EdgarEntity semantics ---------------------------------------------------

def test_entity_without_ticker_is_inactive():
    e = EdgarEntity(cik=886158, name="Bed Bath & Beyond", ticker=None,
                    exchange=None, first_filing="2010-06-30",
                    last_filing="2023-12-04")
    assert e.is_inactive and not e.is_current
    row = e.to_universe_row()
    assert row["reason"] == "sec_filer_inactive"
    assert row["effective_from"] == "2010-06-30"
    assert row["effective_to"] == "2023-12-04"
    assert row["cik"] == 886158


def test_entity_with_ticker_is_current_and_open_ended():
    e = EdgarEntity(cik=320193, name="Apple Inc.", ticker="AAPL",
                    exchange="Nasdaq", first_filing="2015-10-05",
                    last_filing="2026-11-06")
    assert e.is_current and not e.is_inactive
    row = e.to_universe_row()
    assert row["symbol"] == "AAPL"
    assert row["effective_to"] is None
    assert row["exchange"] == "Nasdaq"


def test_membership_rows_skip_entities_without_a_start_date():
    """No filing date => no defensible start => skip, never invent one."""
    src = EdgarUniverseSource()
    ents = [
        EdgarEntity(cik=1, name="NoDates", ticker=None, exchange=None),
        EdgarEntity(cik=2, name="HasDates", ticker="XYZ", exchange="NYSE",
                    first_filing="2020-01-01", last_filing="2021-01-01"),
    ]
    rows = src.membership_rows(ents)
    assert len(rows) == 1
    assert rows[0]["symbol"] == "XYZ"


# -- fake transport ----------------------------------------------------------

class _FakeSource(EdgarUniverseSource):
    """An EdgarUniverseSource whose HTTP layer is replaced by canned JSON."""

    def __init__(self, payloads: dict[str, bytes]):
        super().__init__(cache_dir=None)
        self.payloads = payloads
        self.requested: list[str] = []

    def _get(self, url: str, cache_name: str | None = None) -> bytes:
        self.requested.append(url)
        for needle, body in self.payloads.items():
            if needle in url:
                return body
        raise EdgarError(f"no fake payload for {url}")


def _submissions(cik, name, tickers, exchanges, former, filing_dates):
    return json.dumps({
        "cik": cik, "name": name, "tickers": tickers, "exchanges": exchanges,
        "formerNames": former,
        "filings": {"recent": {"filingDate": filing_dates}},
    }).encode()


def test_entity_parses_former_names_and_filing_window():
    body = _submissions(
        886158, "20230930-DK-Butterfly-1, Inc.", [], [],
        [{"name": "BED BATH & BEYOND INC", "from": "1992-01-01T00:00:00.000Z",
          "to": "2023-04-01T00:00:00.000Z"}],
        ["2023-01-15", "2023-12-04", "2022-11-01"])
    src = _FakeSource({"submissions": body})
    e = src.entity(886158)
    assert e.ticker is None and e.is_inactive
    assert e.first_filing == "2022-11-01"   # sorted, earliest
    assert e.last_filing == "2023-12-04"
    assert e.filing_count == 3
    assert e.former_names[0]["name"] == "BED BATH & BEYOND INC"


def test_load_into_reports_inactive_coverage(universe):
    bodies = {
        "0000320193": _submissions(320193, "Apple Inc.", ["AAPL"], ["Nasdaq"],
                                   [], ["2020-01-02", "2026-11-06"]),
        "0001132979": _submissions(1132979, "FIRST REPUBLIC BANK", [], [],
                                   [], ["2020-06-01", "2024-02-09"]),
    }
    src = _FakeSource(bodies)
    out = src.load_into(universe, [320193, 1132979])
    assert out["entities"] == 2
    assert out["active_filers"] == 1
    assert out["inactive_filers"] == 1
    assert out["rows_inserted"] == 2
    # The failed bank drops out of the universe after its last filing.
    assert universe.as_of("2023-01-01") == ["AAPL", "CIK0001132979"]
    assert universe.as_of("2025-01-01") == ["AAPL"]


def test_quarter_index_parsing_is_offline_and_handles_padding():
    def idx_line(name, form, cik, date):
        return f"{name:<62}{form:<12}{cik:<12}{date:<10}  edgar/data/x.txt"
    text = (
        "Description:           Master Index of EDGAR Dissemination Feed\n"
        "Last Data Received:    March 31, 2023\n"
        "\n"
        "CIK|Company Name|Form Type|Date Filed|File Name\n"
        "--------------------------------------------------------\n"
        + idx_line("Apple Inc.", "10-K", "0000320193", "2023-03-15") + "\n"
        + idx_line("Bed Bath & Beyond Inc.", "10-Q", "0000886158", "2023-01-10") + "\n"
        + idx_line("bad row", "4", "NOTANUMBER", "2023-02-01") + "\n"
    )
    rows = EdgarUniverseSource.parse_index(text, year=2023, quarter=1)
    assert [r["cik"] for r in rows] == [320193, 886158]
    assert rows[0]["form"] == "10-K"
    assert rows[0]["date"] == "2023-03-15"
    assert rows[0]["quarter"] == "2023Q1"


def test_quarter_index_parses_forms_containing_spaces():
    """Real EDGAR forms like 'SC 13G/A' contain a space and must survive."""
    def idx_line(name, form, cik, date):
        return f"{name:<62}{form:<12}{cik:<12}{date:<10}  edgar/data/x.txt"
    text = ("hdr\n" + "-" * 40 + "\n"
            + idx_line("Some Holder LP", "SC 13G/A", "0001071360", "2024-01-09") + "\n")
    rows = EdgarUniverseSource.parse_index(text, year=2024, quarter=1)
    assert len(rows) == 1
    assert rows[0]["form"] == "SC 13G/A"
    assert rows[0]["cik"] == 1071360


# -- membership validation ---------------------------------------------------

def test_validate_rows_catches_reversed_range():
    problems = Universe.validate_rows([
        {"symbol": "AAA", "effective_from": "2023-01-01", "effective_to": "2020-01-01"},
    ])
    assert any("precedes" in p for p in problems)


def test_validate_rows_catches_duplicate_and_bad_date():
    problems = Universe.validate_rows([
        {"symbol": "AAA", "effective_from": "2023-01-01"},
        {"symbol": "AAA", "effective_from": "2023-01-01"},
        {"symbol": "BBB", "effective_from": "not-a-date"},
    ])
    assert any("duplicate" in p for p in problems)
    assert any("not a date" in p for p in problems)


def test_csv_import_rejects_reversed_range(universe, tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("symbol,effective_from,effective_to\nAAA,2023-01-01,2020-01-01\n")
    with pytest.raises(ValueError, match="validation"):
        universe.load_csv(str(p))


def test_csv_import_persists_identity_columns(universe, tmp_path):
    p = tmp_path / "good.csv"
    p.write_text(
        "symbol,effective_from,effective_to,reason,source,cik,exchange,entity_name\n"
        "TWTR,2013-11-07,2022-10-27,acquired,sec_edgar,1418091,NYSE,Twitter Inc.\n"
        "AAPL,1980-12-12,,listed,sec_edgar,320193,Nasdaq,Apple Inc.\n")
    out = universe.load_csv(str(p))
    assert out["inserted"] == 2 and out["inactive_rows"] == 1
    rows = json.loads(universe.export())
    twtr = next(r for r in rows if r["symbol"] == "TWTR")
    assert twtr["cik"] == 1418091 and twtr["exchange"] == "NYSE"
    assert twtr["reason"] == "acquired"
    # Point-in-time: TWTR present before acquisition, absent after.
    assert "TWTR" in universe.as_of("2022-01-01")
    assert "TWTR" not in universe.as_of("2023-01-01")


def test_coverage_stats_reports_inactive_and_sources(universe):
    universe.add_many([
        {"symbol": "AAA", "effective_from": "2020-01-01", "source": "sec_edgar",
         "cik": 1},
        {"symbol": "BBB", "effective_from": "2020-01-01", "effective_to": "2021-01-01",
         "source": "sec_edgar", "cik": 2},
    ])
    stats = universe.coverage_stats()
    assert stats["membership_rows"] == 2
    assert stats["inactive_rows"] == 1
    assert stats["rows_with_cik"] == 2
    assert stats["by_source"][0]["source"] == "sec_edgar"
    assert stats["point_in_time"] is True


def test_coverage_note_warns_when_no_inactive_rows(universe):
    """A universe of only current listings must still be flagged as biased."""
    universe.load_current_symbols(["AAA", "BBB"], as_of="2024-01-01")
    note = universe.coverage_note()
    assert "NO inactive" in note or "survivorship" in note.lower()


def test_export_csv_roundtrips(universe, tmp_path):
    universe.add_many([{"symbol": "AAA", "effective_from": "2020-01-01",
                        "source": "sec_edgar", "cik": 1}])
    out = tmp_path / "out.csv"
    n = universe.export_csv(str(out))
    assert n == 1
    with out.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["symbol"] == "AAA" and rows[0]["cik"] == "1"


def test_add_is_a_thin_wrapper_over_add_many(universe):
    universe.add("zzz", effective_from="2020-01-01", source="test")
    assert universe.as_of("2021-01-01") == ["ZZZ"]
