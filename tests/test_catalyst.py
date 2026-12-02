"""Offline catalyst detection.

Fixtures under ``tests/fixtures/catalyst`` are sample EDGAR submissions, filing
text, headlines, and halt feeds. Nothing in this module opens a socket unless
``PAL_CATALYST_LIVE=1``, and that test is skipped by default.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pal.catalyst.classify import (
    classify_filing,
    classify_headline,
    speculation_reason,
)
from pal.catalyst.edgar_source import EdgarFilingSource
from pal.catalyst.engine import get_catalysts, normalize_tickers
from pal.catalyst.halts import NasdaqHaltSource, NyseHaltSource
from pal.catalyst.model import Catalyst
from pal.catalyst.news_source import YFinanceNewsSource
from pal.catalyst.timestamps import (
    NEWS_EARLIEST,
    SEC_EARLIEST,
    check_timestamp,
    iso_z,
)
from pal.config import load_settings
from pal.data.edgar_universe import EdgarError, EdgarUniverseSource

FIX = Path(__file__).resolve().parent / "fixtures" / "catalyst"
NOW = datetime(2024, 4, 1, 12, tzinfo=timezone.utc)
TEXT_FILES = {
    "0001234567-24-000002": "424b5_atm.htm",
    "0001234567-24-000003": "424b5_registered_direct.txt",
    "0001234567-24-000004": "424b5_takedown.txt",
    "0001234567-24-000005": "424b4_underwritten.txt",
    "0001234567-24-000006": "8k_pipe.htm",
    "0001234567-24-000007": "8k_unregistered.txt",
    "0001234567-24-000008": "8k_reverse.htm",
    "0001234567-24-000009": "8k_authorized.txt",
    "0001234567-24-000010": "8k_warrants.txt",
    "0001234567-24-000011": "8k_convertible.htm",
    "0001234567-24-000014": "8k_earnings.txt",
    "0001234567-24-000015": "8k_ma.txt",
    "0001234567-24-000016": "8k_fda.txt",
    "0001234567-24-000017": "8k_delisting.txt",
    "0001234567-24-000019": "8k_regfd.txt",
    "0001234567-24-000020": "8k_officer.txt",
    "0001234567-24-000025": "8k_date_only.txt",
    "0001234567-24-000026": "posam_atm.txt",
}


def _block_network(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("catalyst test tried to use the network")
    monkeypatch.setattr(urllib.request, "urlopen", boom)


def _load_texts() -> dict[str, str]:
    return {acc: (FIX / name).read_text() for acc, name in TEXT_FILES.items()}


def _edgar_source() -> EdgarFilingSource:
    doc = json.loads((FIX / "submissions_abcd.json").read_text())
    return EdgarFilingSource(
        ticker_cik={"ABCD": 1234567},
        submissions_by_cik={1234567: doc},
        texts=_load_texts(),
    )


def _query(*sources, tickers=("ABCD",), start="2024-03-01", end="2024-04-01",
           now=NOW, freshness=timedelta(hours=72), lookback_days=30):
    return get_catalysts(
        list(tickers), start=start, end=end, sources=list(sources), now=now,
        freshness=freshness, lookback_days=lookback_days)


# -- timestamps --------------------------------------------------------------

def test_timestamps_normalize_to_utc_and_keep_the_raw_value():
    checked = check_timestamp(
        "2024-03-01T10:00:00-05:00", raw="2024-03-01T10:00:00-05:00",
        now=NOW, quality="acceptance", earliest=SEC_EARLIEST)
    assert checked.rejected is False
    assert checked.utc == datetime(2024, 3, 1, 15, tzinfo=timezone.utc)
    assert checked.raw == "2024-03-01T10:00:00-05:00"
    assert "assumed_utc" not in checked.flags
    assert iso_z(checked.utc).endswith("Z")


def test_timestamps_flag_date_only_and_naive_clocks():
    date_only = check_timestamp(
        "2024-03-28", raw="2024-03-28", now=NOW, quality="acceptance",
        earliest=SEC_EARLIEST)
    assert date_only.rejected is False
    assert date_only.quality == "date_only"
    assert "date_only" in date_only.flags
    assert date_only.utc == datetime(2024, 3, 28, tzinfo=timezone.utc)

    naive = check_timestamp(
        "2024-03-01T15:00:00", raw="2024-03-01T15:00:00", now=NOW,
        quality="published", earliest=NEWS_EARLIEST)
    assert naive.rejected is False
    assert "assumed_utc" in naive.flags
    assert naive.utc == datetime(2024, 3, 1, 15, tzinfo=timezone.utc)


def test_timestamps_accept_unix_and_rfc2822():
    unix = check_timestamp(
        1710514800, raw="1710514800", now=NOW, quality="published",
        earliest=NEWS_EARLIEST)
    assert unix.utc == datetime(2024, 3, 15, 15, tzinfo=timezone.utc)
    millis = check_timestamp(
        1710514800000, raw="1710514800000", now=NOW, quality="published",
        earliest=NEWS_EARLIEST)
    assert millis.utc == unix.utc
    mail = check_timestamp(
        "Fri, 15 Mar 2024 15:00:00 GMT", raw="Fri, 15 Mar 2024 15:00:00 GMT",
        now=NOW, quality="published", earliest=NEWS_EARLIEST)
    assert mail.utc == unix.utc
    assert mail.rejected is False


def test_timestamps_reject_missing_future_implausible_and_garbage():
    missing = check_timestamp(
        "", raw="", now=NOW, quality="acceptance", earliest=SEC_EARLIEST)
    assert missing.rejected and missing.reason == "missing"
    future = check_timestamp(
        "2030-01-01T00:00:00Z", raw="2030-01-01T00:00:00Z", now=NOW,
        quality="acceptance", earliest=SEC_EARLIEST)
    assert future.rejected and future.reason == "future"
    old = check_timestamp(
        "1970-01-02T00:00:00Z", raw="1970-01-02T00:00:00Z", now=NOW,
        quality="acceptance", earliest=SEC_EARLIEST)
    assert old.rejected and old.reason == "implausible"
    garbage = check_timestamp(
        "not-a-date", raw="not-a-date", now=NOW, quality="published",
        earliest=NEWS_EARLIEST)
    assert garbage.rejected and garbage.reason == "unparseable"
    with pytest.raises(ValueError):
        check_timestamp("2024-01-01", raw="2024-01-01",
                        now=datetime(2024, 1, 1), quality="published",
                        earliest=NEWS_EARLIEST)
    with pytest.raises(ValueError):
        iso_z(datetime(2024, 1, 1))


def test_catalyst_cannot_be_built_without_evidence_or_source():
    with pytest.raises(ValueError):
        Catalyst(
            type="halt", ticker="ABCD", status="confirmed",
            event_time="2024-01-01T00:00:00.000Z", event_time_raw="x",
            timestamp_quality="exchange", source="nasdaq_halts",
            source_url="https://example.com/halts", evidence="",
            dedupe_key="k", family="halt", title="t", rule="r")


# -- classification ----------------------------------------------------------

def test_speculation_language_and_may_as_a_date():
    assert speculation_reason("ABCD reportedly considering a deal") == "reportedly"
    assert speculation_reason("sources say a buyer is in talks") == "sources say"
    assert speculation_reason("ABCD may announce an offering") == "may"
    assert speculation_reason("On May 15 ABCD priced an offering") is None
    assert speculation_reason("The deal closed in May 2024") is None
    kinds = classify_headline("ABCD may announce an offering", "")
    assert [d.type for d in kinds] == ["offering"]
    priced = classify_headline("On May 15 ABCD priced a registered direct offering", "")
    assert [d.type for d in priced] == ["offering.registered_direct"]


def test_filing_rules_do_not_guess_from_boilerplate():
    assert classify_filing("10-K", "", "The FDA granted clearance and the company may sell shares") == []
    s1 = classify_filing("S-1", "", "The FDA granted clearance. This is an at-the-market offering.")
    assert [d.type for d in s1] == ["offering.registration"]
    amended = classify_filing("8-K/A", "2.02", None)
    assert [d.type for d in amended] == ["earnings"]
    assert [d.type for d in classify_filing("DEFM14A", "", None)] == ["ma"]
    assert classify_filing("8-K", "7.01", "Item 7.01 Regulation FD Disclosure only.") == []
    assert classify_filing("8-K", "1.01", "Item 1.01 entry into a material definitive agreement.") == []
    # A phrase on an 8-K is evidence. The same phrase on a 10-K is not.
    fda = classify_filing("8-K", "8.01", "The FDA granted clearance for the device.")
    assert [d.type for d in fda] == ["fda"]


# -- EDGAR fixture -----------------------------------------------------------

def test_edgar_fixture_covers_each_catalyst_type(monkeypatch):
    _block_network(monkeypatch)
    result = _query(_edgar_source(), tickers=("ABCD", "ZZZZ"))
    by_acc: dict[str, set[str]] = {}
    for catalyst in result.catalysts:
        assert catalyst.status == "confirmed"
        assert catalyst.source == "sec_edgar"
        assert catalyst.event_time.endswith("Z")
        assert catalyst.event_time_raw
        assert catalyst.evidence
        assert catalyst.accession
        assert catalyst.cik == 1234567
        assert catalyst.source_url.startswith("https://www.sec.gov/Archives/edgar/data/1234567/")
        assert catalyst.accession.replace("-", "") in catalyst.source_url
        by_acc.setdefault(catalyst.accession, set()).add(catalyst.type)

    assert by_acc == {
        "0001234567-24-000001": {"offering.shelf"},
        "0001234567-24-000002": {"offering.atm"},
        "0001234567-24-000003": {"offering.registered_direct"},
        "0001234567-24-000004": {"offering.shelf_takedown"},
        "0001234567-24-000005": {"offering.underwritten"},
        "0001234567-24-000006": {"offering.pipe", "dilution.warrant"},
        "0001234567-24-000007": {"offering.unregistered"},
        "0001234567-24-000008": {"reverse_split"},
        "0001234567-24-000009": {"dilution.share_authorization"},
        "0001234567-24-000010": {"dilution.warrant"},
        "0001234567-24-000011": {"dilution.convertible"},
        "0001234567-24-000012": {"dilution.s8"},
        "0001234567-24-000013": {"offering.effective"},
        "0001234567-24-000014": {"earnings"},
        "0001234567-24-000015": {"ma"},
        "0001234567-24-000016": {"fda"},
        "0001234567-24-000017": {"delisting"},
        "0001234567-24-000018": {"delisting"},
        "0001234567-24-000020": {"management_change"},
        "0001234567-24-000025": {"earnings"},
        "0001234567-24-000026": {"offering.atm"},
        "0001234567-24-000027": {"offering.shelf"},
        "0001234567-24-000028": {"ma"},
    }
    # "may sell" in the ATM prospectus is boilerplate, not speculation.
    atm = next(c for c in result.catalysts if c.accession.endswith("000002"))
    assert "at-the-market" in atm.evidence or "at the market" in atm.evidence
    assert atm.form == "424B5"
    date_only = next(c for c in result.catalysts if c.accession.endswith("000025"))
    assert date_only.timestamp_quality == "date_only"
    assert "date_only" in date_only.timestamp_flags
    assert date_only.stale is True
    fresh = next(c for c in result.catalysts if c.accession.endswith("000020"))
    assert fresh.stale is False
    old_shelf = next(c for c in result.catalysts if c.accession.endswith("000001"))
    assert old_shelf.stale is True
    reasons = {r.reason for r in result.rejections}
    assert {"missing", "future", "implausible", "insufficient_evidence"} <= reasons
    assert not any("10-K" in r.detail and r.reason != "missing_form" for r in result.rejections)
    assert all("000099" not in (c.accession or "") for c in result.catalysts)
    assert result.warnings == ()
    errors = [r for r in result.reports if r.status == "error"]
    assert len(errors) == 1 and "ZZZZ" in errors[0].message and "not guessing" in errors[0].message
    keys = [c.dedupe_key for c in result.catalysts]
    assert len(keys) == len(set(keys))
    payload = result.to_dict()
    json.dumps(payload)
    assert payload["errors"][0]["ticker"] == "ZZZZ"
    assert payload["count"] == len(result.catalysts)


def test_distinct_filings_are_not_deduped(monkeypatch):
    _block_network(monkeypatch)
    result = _query(_edgar_source())
    shelves = [c for c in result.catalysts if c.type == "offering.shelf"]
    assert len(shelves) == 2
    assert {c.accession for c in shelves} == {
        "0001234567-24-000001", "0001234567-24-000027"}


def test_empty_submissions_emit_nothing(monkeypatch):
    _block_network(monkeypatch)
    source = EdgarFilingSource(
        ticker_cik={"ABCD": 1},
        submissions_by_cik={1: {"cik": "1", "tickers": ["ABCD"], "filings": {"recent": {}}}},
    )
    result = _query(source)
    assert result.catalysts == ()
    assert result.reports[0].status == "empty"
    assert result.reports[0].message


def test_older_submission_shard_is_read_and_a_failed_shard_is_not_invented(monkeypatch):
    _block_network(monkeypatch)
    recent = {
        "cik": "9", "tickers": ["ABCD"],
        "filings": {
            "recent": {
                "accessionNumber": ["0000000009-24-000050"],
                "acceptanceDateTime": ["2024-06-01T00:00:00.000Z"],
                "filingDate": ["2024-06-01"],
                "form": ["S-3"],
                "items": [""],
                "primaryDocument": ["s3.htm"],
                "primaryDocDescription": ["S-3"],
            },
            "files": [{
                "name": "CIK0000000009-submissions-001.json",
                "filingFrom": "2024-03-01", "filingTo": "2024-03-31",
            }],
        },
    }
    shard = {
        "accessionNumber": ["0000000009-24-000008"],
        "acceptanceDateTime": ["2024-03-08T15:00:00.000Z"],
        "filingDate": ["2024-03-08"],
        "form": ["8-K"],
        "items": ["2.02"],
        "primaryDocument": ["earn.htm"],
        "primaryDocDescription": ["8-K"],
    }
    name = "CIK0000000009-submissions-001.json"
    ok = EdgarFilingSource(
        ticker_cik={"ABCD": 9}, submissions_by_cik={9: recent},
        archives={name: shard}, texts={"0000000009-24-000008": "Item 2.02 results."})
    found = _query(ok)
    assert [c.type for c in found.catalysts] == ["earnings"]
    assert found.catalysts[0].accession.endswith("000008")

    failed = EdgarFilingSource(
        ticker_cik={"ABCD": 9}, submissions_by_cik={9: recent},
        archives={name: EdgarError("shard down")})
    missed = _query(failed)
    assert missed.catalysts == ()
    assert any("shard down" in warning for warning in missed.warnings)


def test_text_fetch_failure_does_not_invent_a_subtype(monkeypatch):
    _block_network(monkeypatch)

    class _Down:
        def fetch_bytes(self, url, cache_name=None):
            raise EdgarError(f"HTTP 503 for {url}")

    doc = {
        "tickers": ["ABCD"],
        "filings": {"recent": {
            "accessionNumber": ["0000000009-24-000003", "0000000009-24-000008"],
            "acceptanceDateTime": ["2024-03-05T15:00:00.000Z", "2024-03-11T15:00:00.000Z"],
            "filingDate": ["2024-03-05", "2024-03-11"],
            "form": ["424B5", "8-K"],
            "items": ["", "5.03"],
            "primaryDocument": ["rd.htm", "split.htm"],
            "primaryDocDescription": ["424B5", "8-K"],
        }},
    }
    source = EdgarFilingSource(
        edgar=_Down(), ticker_cik={"ABCD": 9}, submissions_by_cik={9: doc})
    result = _query(source)
    assert [c.type for c in result.catalysts] == ["offering.shelf_takedown"]
    assert result.catalysts[0].accession.endswith("000003")
    assert not any(c.type == "reverse_split" for c in result.catalysts)
    assert any("unavailable" in w or "not loaded" in w or "no filing text" in w
               for w in result.warnings)
    assert any(r.reason == "insufficient_evidence" and "000008" in r.detail
               for r in result.rejections)


def test_live_edgar_client_is_used_for_transport(monkeypatch):
    """The catalyst reader must share the EDGAR User-Agent and throttle."""
    calls = []
    sleeps = []

    class _Resp:
        def __init__(self, payload: bytes):
            self._payload = payload

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_open(req, timeout=30):
        calls.append((req.full_url, req.get_header("User-agent")))
        url = req.full_url
        if url.endswith("company_tickers.json"):
            body = json.dumps({"0": {"cik_str": 55, "ticker": "ABCD", "title": "ABCD"}}).encode()
        elif "CIK0000000055.json" in url:
            body = json.dumps({"filings": {"recent": {
                "accessionNumber": ["0000000055-24-000001"],
                "acceptanceDateTime": ["2024-03-05T15:00:00.000Z"],
                "filingDate": ["2024-03-05"],
                "form": ["424B5"],
                "items": [""],
                "primaryDocument": ["rd.htm"],
                "primaryDocDescription": ["424B5"],
            }}}).encode()
        elif "Archives/edgar" in url:
            body = b"<html><p>registered direct offering of common stock</p></html>"
        else:
            raise AssertionError(url)
        return _Resp(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    monkeypatch.setattr(time, "sleep", lambda seconds: sleeps.append(seconds))
    edgar = EdgarUniverseSource(
        user_agent="PrivateAlphaLab qa@example.com", cache_dir=None, min_interval=0.12)
    source = EdgarFilingSource(edgar=edgar)
    result = _query(source)
    assert [c.type for c in result.catalysts] == ["offering.registered_direct"]
    assert len(calls) == 3
    assert {agent for _url, agent in calls} == {"PrivateAlphaLab qa@example.com"}
    assert edgar.min_interval >= 0.1
    assert sleeps and all(seconds > 0 for seconds in sleeps)


# -- headlines ---------------------------------------------------------------

class _News:
    def __init__(self, items):
        self.items = items

    def Ticker(self, _ticker):  # noqa: N802 - yfinance spells it this way
        return self

    @property
    def news(self):
        return self.items


def test_headlines_classify_confirmed_speculation_and_unverified(monkeypatch):
    _block_network(monkeypatch)
    items = json.loads((FIX / "news.json").read_text())
    result = _query(YFinanceNewsSource(_News(items)))
    by_title = {}
    for catalyst in result.catalysts:
        by_title.setdefault(catalyst.title, []).append(catalyst)
        assert catalyst.source == "yfinance_news"
        assert catalyst.source_url.startswith("http")
        assert catalyst.evidence
        assert catalyst.event_time.endswith("Z")

    wire = by_title["ABCD Announces Registered Direct Offering"][0]
    assert wire.status == "confirmed" and wire.type == "offering.registered_direct"
    assert "Business Wire" in wire.evidence

    rumor = by_title["ABCD reportedly considering a reverse split"][0]
    assert rumor.status == "speculation" and rumor.type == "reverse_split"

    priced = by_title["On May 15 ABCD priced a registered direct offering"][0]
    assert priced.status == "unverified"
    assert priced.type == "offering.registered_direct"
    assert priced.event_time.startswith("2024-03-15T15:00:00")

    hedged = by_title["ABCD may announce an offering next month"][0]
    assert hedged.status == "speculation" and hedged.type == "offering"

    halt_titles = by_title["ABCD trading halt lifted after the company issued a statement"]
    assert {c.type for c in halt_titles} == {"halt", "resumption"}
    assert all(c.status == "unverified" for c in halt_titles)

    assert "ABCD won a local business award" not in by_title
    reasons = {r.reason for r in result.rejections}
    assert "missing_url" in reasons
    assert "future" in reasons
    assert not any(c.event_time.startswith("2030") for c in result.catalysts)


def test_wire_headline_with_a_hedge_stays_speculation(monkeypatch):
    _block_network(monkeypatch)
    items = [{
        "title": "ABCD reportedly considering an offering",
        "publisher": "Business Wire",
        "link": "https://www.businesswire.com/news/rumor",
        "providerPublishTime": int(datetime(2024, 3, 10, 15, tzinfo=timezone.utc).timestamp()),
    }]
    result = _query(YFinanceNewsSource(_News(items)))
    assert len(result.catalysts) == 1
    assert result.catalysts[0].status == "speculation"
    assert result.catalysts[0].type == "offering"


def test_headline_is_corroborated_by_a_filing_and_a_repeat_is_flagged(monkeypatch):
    _block_network(monkeypatch)
    filing = {
        "tickers": ["ABCD"],
        "filings": {"recent": {
            "accessionNumber": ["0000000009-24-000003"],
            "acceptanceDateTime": ["2024-03-05T15:00:00.000Z"],
            "filingDate": ["2024-03-05"],
            "form": ["424B5"],
            "items": [""],
            "primaryDocument": ["rd.htm"],
            "primaryDocDescription": ["424B5"],
        }},
    }
    edgar = EdgarFilingSource(
        ticker_cik={"ABCD": 9}, submissions_by_cik={9: filing},
        texts={"0000000009-24-000003": "registered direct offering"})
    headline = [{
        "title": "ABCD reportedly considering a registered direct offering",
        "publisher": "Example Desk",
        "link": "https://news.example.com/abcd-rd",
        "summary": "Sources say a registered direct offering is being explored.",
        "providerPublishTime": int(datetime(2024, 3, 5, 18, tzinfo=timezone.utc).timestamp()),
    }]
    merged = _query(edgar, YFinanceNewsSource(_News(headline)))
    assert len(merged.catalysts) == 1
    catalyst = merged.catalysts[0]
    assert catalyst.source == "sec_edgar"
    assert catalyst.status == "confirmed"
    assert catalyst.type == "offering.registered_direct"
    assert catalyst.corroborated is True
    assert catalyst.corroborating[0].source == "yfinance_news"
    assert catalyst.corroborating[0].status == "speculation"
    assert "registered direct" in catalyst.evidence

    first = int(datetime(2024, 3, 1, tzinfo=timezone.utc).timestamp())
    second = int(datetime(2024, 3, 20, tzinfo=timezone.utc).timestamp())
    repeats = [
        {"title": "ABCD Announces Registered Direct Offering",
         "publisher": "Reuters", "link": "https://news.example.com/a",
         "providerPublishTime": first},
        {"title": "ABCD Announces Registered Direct Offering",
         "publisher": "Reuters", "link": "https://news.example.com/b",
         "providerPublishTime": second},
    ]
    republished = _query(
        YFinanceNewsSource(_News(repeats)),
        now=datetime(2024, 3, 21, tzinfo=timezone.utc),
        start="2024-02-01", end="2024-03-21")
    assert len(republished.catalysts) == 1
    assert republished.catalysts[0].stale is True
    assert "rereported" in republished.catalysts[0].timestamp_flags
    assert republished.catalysts[0].event_time.startswith("2024-03-01")


def test_missing_yfinance_is_an_error_and_not_a_guess(monkeypatch):
    real_import = __import__

    def guarded(name, *args, **kwargs):
        if name == "yfinance":
            raise ImportError("no yfinance")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", guarded)
    result = _query(YFinanceNewsSource())
    assert result.catalysts == ()
    assert result.reports[0].status == "error"
    assert "yfinance" in result.reports[0].message


def test_a_failing_source_does_not_drop_the_others(monkeypatch):
    _block_network(monkeypatch)

    class _Boom:
        name = "sec_edgar"

        def fetch(self, *_args, **_kwargs):
            raise RuntimeError("sec down")

    news = YFinanceNewsSource(_News(json.loads((FIX / "news.json").read_text())))
    result = _query(_Boom(), news)
    assert any(r.status == "error" and "sec down" in r.message for r in result.reports)
    assert result.catalysts
    assert {c.source for c in result.catalysts} == {"yfinance_news"}


def test_empty_headline_list_is_reported(monkeypatch):
    _block_network(monkeypatch)
    result = _query(YFinanceNewsSource(_News([])))
    assert result.catalysts == ()
    assert result.reports[0].status == "empty"
    assert "no headlines" in result.reports[0].message


# -- halts -------------------------------------------------------------------

def test_halt_feeds_convert_eastern_time_and_dedupe(monkeypatch):
    _block_network(monkeypatch)
    nasdaq = NasdaqHaltSource(feed_text=(FIX / "nasdaq_halts.xml").read_text())
    nyse = NyseHaltSource(feed_text=(FIX / "nyse_halts.json").read_text())
    now = datetime(2024, 1, 15, 18, tzinfo=timezone.utc)
    result = _query(nasdaq, nyse, start="2024-01-15", end="2024-01-15", now=now)
    assert {c.ticker for c in result.catalysts} == {"ABCD"}
    by_type = {c.type: c for c in result.catalysts}
    assert set(by_type) == {"halt", "resumption"}
    halt = by_type["halt"]
    assert halt.status == "confirmed"
    assert halt.timestamp_quality == "exchange"
    assert halt.event_time.startswith("2024-01-15T14:30:00")
    assert "America/New_York" in halt.event_time_raw
    assert halt.corroborated is True
    assert halt.stale is False
    sources = {halt.source} | {s.source for s in halt.corroborating}
    assert sources == {"nasdaq_halts", "nyse_halts"}
    assert by_type["resumption"].event_time.startswith("2024-01-15T15:15:00")
    blob = " ".join(c.evidence for c in result.catalysts)
    assert "T1" in blob and "News Pending" in blob
    assert all(c.source_url.startswith("http") for c in result.catalysts)


def test_summer_halt_uses_daylight_time(monkeypatch):
    _block_network(monkeypatch)
    feed = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/">
      <channel><pubDate>Mon, 15 Jul 2024 18:00:00 GMT</pubDate>
        <item>
          <ndaq:IssueSymbol>ABCD</ndaq:IssueSymbol>
          <ndaq:HaltDate>07/15/2024</ndaq:HaltDate>
          <ndaq:HaltTime>09:30:00</ndaq:HaltTime>
          <ndaq:ReasonCode>T5</ndaq:ReasonCode>
          <ndaq:Market>NASDAQ</ndaq:Market>
        </item>
      </channel>
    </rss>"""
    result = _query(
        NasdaqHaltSource(feed_text=feed),
        start="2024-07-15", end="2024-07-15",
        now=datetime(2024, 7, 15, 20, tzinfo=timezone.utc))
    assert len(result.catalysts) == 1
    assert result.catalysts[0].event_time.startswith("2024-07-15T13:30:00")


def test_labeled_halt_description_and_bad_feeds(monkeypatch):
    _block_network(monkeypatch)
    labeled = """<?xml version="1.0"?>
    <rss><channel><pubDate>Mon, 15 Jan 2024 17:00:00 GMT</pubDate>
      <item>
        <title>Trade Halt: ABCD</title>
        <description>Issue Symbol: ABCD Halt Date: 01/15/2024 Halt Time: 09:30:00 Reason Code: T12</description>
      </item>
    </channel></rss>"""
    parsed = _query(
        NasdaqHaltSource(feed_text=labeled),
        start="2024-01-15", end="2024-01-15",
        now=datetime(2024, 1, 15, 18, tzinfo=timezone.utc))
    assert len(parsed.catalysts) == 1
    assert parsed.catalysts[0].event_time.startswith("2024-01-15T14:30:00")
    assert "T12" in parsed.catalysts[0].evidence

    empty = _query(
        NasdaqHaltSource(feed_text=(
            "<?xml version='1.0'?><rss><channel>"
            "<pubDate>Mon, 15 Jan 2024 17:00:00 GMT</pubDate></channel></rss>")),
        start="2024-01-15", end="2024-01-15",
        now=datetime(2024, 1, 15, 18, tzinfo=timezone.utc))
    assert empty.catalysts == ()
    assert empty.reports[0].status == "empty"

    broken = _query(NasdaqHaltSource(feed_text="<rss>"), now=NOW)
    assert broken.catalysts == ()
    assert broken.reports[0].status == "error"
    bad_json = _query(NyseHaltSource(feed_text='{"nope": true}'), now=NOW)
    assert bad_json.catalysts == ()
    assert bad_json.reports[0].status == "error"


def test_old_halt_still_on_the_feed_is_stale_and_rereported(monkeypatch):
    _block_network(monkeypatch)
    feed = {
        "results": {
            "lastUpdatedTime": "2024-01-15 12:00:00",
            "tradeHalts": [{
                "formatedHaltDate": "2024-01-02",
                "formatedHaltTime": "09:30:00",
                "symbol": "ABCD",
                "issuerName": "ABCD Therapeutics",
                "sourceExchange": "NYSE American",
                "reason": "News Pending",
                "formatedResumptionDate": None,
                "formatedResumptionTime": None,
            }],
        }
    }
    result = _query(
        NyseHaltSource(feed_text=json.dumps(feed)),
        start="2024-01-01", end="2024-01-15",
        now=datetime(2024, 1, 15, 18, tzinfo=timezone.utc))
    assert len(result.catalysts) == 1
    halt = result.catalysts[0]
    assert halt.stale is True
    assert "rereported" in halt.timestamp_flags
    assert halt.event_time.startswith("2024-01-02T14:30:00")


def test_halt_feed_http_failure_emits_nothing(monkeypatch):
    def fail(_url):
        raise OSError("HTTP 503")
    result = _query(NasdaqHaltSource(fetcher=fail), now=NOW)
    assert result.catalysts == ()
    assert result.reports[0].status == "error"
    assert "503" in result.reports[0].message


# -- entry points ------------------------------------------------------------

def test_default_window_and_input_validation():
    assert normalize_tickers("abcd, ABCD zzzz") == ["ABCD", "ZZZZ"]
    with pytest.raises(ValueError):
        normalize_tickers("")
    with pytest.raises(ValueError):
        normalize_tickers("this-is-way-too-long")
    with pytest.raises(ValueError):
        normalize_tickers("NO!")
    with pytest.raises(ValueError):
        get_catalysts(["ABCD"], sources=[])
    filing = {
        "tickers": ["ABCD"],
        "filings": {"recent": {
            "accessionNumber": ["0000000009-24-000014"],
            "acceptanceDateTime": ["2024-03-20T15:00:00.000Z"],
            "filingDate": ["2024-03-20"],
            "form": ["8-K"], "items": ["2.02"],
            "primaryDocument": ["e.htm"], "primaryDocDescription": ["8-K"],
        }},
    }
    source = EdgarFilingSource(
        ticker_cik={"ABCD": 9}, submissions_by_cik={9: filing},
        texts={"0000000009-24-000014": "Item 2.02"})
    now = datetime(2024, 4, 1, tzinfo=timezone.utc)
    included = get_catalysts(
        ["ABCD"], sources=[source], now=now, lookback_days=30, freshness=timedelta(days=30))
    assert len(included.catalysts) == 1
    excluded = get_catalysts(
        ["ABCD"], sources=[source], now=now, lookback_days=5, freshness=timedelta(days=30))
    assert excluded.catalysts == ()


def test_configured_user_agent_is_what_the_default_sources_use(tmp_path, monkeypatch):
    _block_network(monkeypatch)
    monkeypatch.setenv("PAL_SEC_USER_AGENT", "PrivateAlphaLab qa@example.com")
    monkeypatch.delenv("EDGAR_USER_AGENT", raising=False)
    assert load_settings().sec_user_agent == "PrivateAlphaLab qa@example.com"
    from pal.config import Settings
    from pal.catalyst.engine import build_default_sources
    settings = Settings(data_dir=tmp_path, sec_user_agent="PrivateAlphaLab qa@example.com")
    sources = build_default_sources(settings)
    assert sources[0].edgar.user_agent == "PrivateAlphaLab qa@example.com"
    assert sources[0].edgar.min_interval >= 0.1
    assert [s.name for s in sources] == [
        "sec_edgar", "yfinance_news", "nasdaq_halts", "nyse_halts"]


def test_service_returns_injected_catalysts(monkeypatch, db):
    _block_network(monkeypatch)
    source = _edgar_source()
    from pal.api.services import ResearchService

    out = ResearchService(db).catalysts_for(
        "ABCD", start="2024-03-01", end="2024-04-01",
        freshness_hours=72, sources=[source], now=NOW)
    assert out["count"] >= 20
    assert out["catalysts"][0]["evidence"]
    assert all(row["source"] == "sec_edgar" for row in out["catalysts"])


def test_cli_prints_json_and_refuses_a_disabled_scan(tmp_path, monkeypatch, capsys):
    _block_network(monkeypatch)
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    import pal.catalyst.engine as engine
    from pal.cli import main

    monkeypatch.setattr(engine, "build_default_sources", lambda _settings: [_edgar_source()])
    code = main(["catalysts", "--tickers", "ABCD", "--start", "2024-03-01",
                 "--end", "2024-04-01"])
    captured = capsys.readouterr()
    assert code == 0
    body = json.loads(captured.out)
    assert body["count"] >= 20
    assert body["catalysts"][0]["accession"]

    assert main(["catalysts", "--ticker", "ABCD", "--no-edgar", "--no-news",
                 "--no-halts"]) == 2
    assert main(["catalysts"]) == 2


@pytest.mark.network
@pytest.mark.skipif(os.environ.get("PAL_CATALYST_LIVE") != "1",
                    reason="live network; set PAL_CATALYST_LIVE=1 to run")
def test_live_edgar_submissions_are_not_fabricated():
    from pal.catalyst.engine import build_default_sources
    from pal.config import Settings
    settings = Settings()
    sources = [s for s in build_default_sources(settings) if s.name == "sec_edgar"]
    result = get_catalysts(
        ["AAPL"], start="2026-11-01", end="2026-11-12", sources=sources,
        now=datetime(2026, 11, 15, tzinfo=timezone.utc))
    assert all(report.status != "error" for report in result.reports)
    for catalyst in result.catalysts:
        assert catalyst.accession
        assert catalyst.evidence
        assert catalyst.event_time.endswith("Z")
        assert catalyst.source == "sec_edgar"


def test_form4_only_emits_direct_priced_code_p_purchases():
    xml = """<ownershipDocument>
      <reportingOwner><reportingOwnerId><rptOwnerName>Jane Insider</rptOwnerName></reportingOwnerId></reportingOwner>
      <nonDerivativeTable>
        <nonDerivativeTransaction>
          <transactionDate><value>2024-03-18</value></transactionDate>
          <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>10000</value></transactionShares>
            <transactionPricePerShare><value>1.25</value></transactionPricePerShare>
          </transactionAmounts>
          <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
          <transactionAmounts><transactionShares><value>5000</value></transactionShares><transactionPricePerShare><value>0.50</value></transactionPricePerShare></transactionAmounts>
          <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
          <transactionAmounts><transactionShares><value>20000</value></transactionShares><transactionPricePerShare><value>1.10</value></transactionPricePerShare></transactionAmounts>
          <ownershipNature><directOrIndirectOwnership><value>I</value></directOrIndirectOwnership></ownershipNature>
        </nonDerivativeTransaction>
      </nonDerivativeTable>
    </ownershipDocument>"""
    from pal.catalyst.classify import needs_text

    detections = classify_filing("4", "", xml)
    assert needs_text("4")
    assert len(detections) == 1
    assert detections[0].type == "insider.open_market_purchase"
    assert "Jane Insider" in detections[0].evidence
    assert "10000.0 shares at $1.2500" in detections[0].evidence
    assert "5000.0 shares" not in detections[0].evidence
    assert "20000.0 shares" not in detections[0].evidence


def test_form4_without_priced_direct_purchase_is_not_an_insider_buy():
    xml = """<ownershipDocument><nonDerivativeTable>
      <nonDerivativeTransaction>
        <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
        <transactionAmounts><transactionShares><value>1000</value></transactionShares><transactionPricePerShare><value>1.00</value></transactionPricePerShare></transactionAmounts>
        <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
      </nonDerivativeTransaction>
    </nonDerivativeTable></ownershipDocument>"""
    assert classify_filing("4", "", xml) == []


def test_insider_purchase_clusters_require_distinct_people_and_filings():
    from pal.catalyst.insider import cluster_insider_purchases

    def filing(owner, accession, day, price):
        return {
            "type": "insider.open_market_purchase",
            "ticker": "ABCD",
            "accession": accession,
            "source_url": "https://www.sec.gov/example/" + accession,
            "details": {
                "owner_names": [owner],
                "transactions": [{
                    "transaction_code": "P", "ownership": "direct",
                    "trade_date": day, "shares": 10000, "price": price,
                }],
            },
        }

    rows = [
        filing("CEO One", "accession-1", "2024-03-01", 1.20),
        filing("Director Two", "accession-2", "2024-03-07", 1.25),
        filing("CFO Three", "accession-3", "2024-03-10", 1.18),
    ]
    clusters = cluster_insider_purchases(rows)
    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster["ticker"] == "ABCD"
    assert cluster["independent_insider_count"] == 3
    assert cluster["distinct_filing_count"] == 3
    assert cluster["purchase_type_caveat"].startswith("SEC code P")
    assert cluster["shares_bought"] == 30000


def test_insider_purchase_cluster_rejects_repeated_filing_and_distant_price():
    from pal.catalyst.insider import cluster_insider_purchases

    def filing(owner, accession, day, price):
        return {
            "type": "insider.open_market_purchase", "ticker": "ABCD",
            "accession": accession,
            "details": {"owner_names": [owner], "transactions": [{
                "transaction_code": "P", "ownership": "direct",
                "trade_date": day, "shares": 1000, "price": price,
            }]},
        }

    rows = [
        filing("Same Insider", "one-accession", "2024-03-01", 1.00),
        filing("Same Insider", "one-accession", "2024-03-02", 1.01),
        filing("Other Insider", "other-accession", "2024-03-03", 1.50),
    ]
    assert cluster_insider_purchases(rows) == []
