"""Conversion of detector records into CatalystEvent, offline.

The ranker is called only to prove a converted 8-K is what it counts. This
file does not change pal.contracts or pal.ranking.
"""
from __future__ import annotations

import urllib.request
from datetime import datetime, timezone

import pytest

from pal.catalyst.edgar_source import EdgarFilingSource
from pal.catalyst.events import get_catalyst_events, to_catalyst_event
from pal.catalyst.halts import NasdaqHaltSource
from pal.catalyst.model import Catalyst, Sighting
from pal.catalyst.news_source import YFinanceNewsSource
from pal.contracts import Provenance, ScanCandidate
from pal.ldms.scoring import DEFAULT_WEIGHTS, score_setup
from pal.ranking.setups import rank_setup

AS_OF = datetime(2024, 6, 4, 13, 45, tzinfo=timezone.utc)
AS_OF_TEXT = "2024-06-04T13:45:00Z"


def _block_network(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("catalyst event test tried to use the network")

    monkeypatch.setattr(urllib.request, "urlopen", boom)


def _filing(form, when, items, accession, description, document="doc.htm"):
    return form, when, items, accession, description, document


def _edgar():
    rows = [
        _filing("S-3", "2024-06-04T11:00:00.000Z", "",
                "0001234567-24-000001", "S-3", "s3.htm"),
        _filing("8-K", "2024-06-04T12:00:00.000Z", "2.02",
                "0001234567-24-000002", "8-K", "earn.htm"),
        _filing("8-K", "2024-06-04T12:10:00.000Z", "2.02",
                "0001234567-24-000003", "Results and a paid promotion", "promo.htm"),
    ]
    columns = {name: [] for name in (
        "accessionNumber", "filingDate", "acceptanceDateTime", "form", "items",
        "primaryDocument", "primaryDocDescription")}
    for form, when, items, accession, description, document in rows:
        columns["accessionNumber"].append(accession)
        columns["filingDate"].append(when[:10])
        columns["acceptanceDateTime"].append(when)
        columns["form"].append(form)
        columns["items"].append(items)
        columns["primaryDocument"].append(document)
        columns["primaryDocDescription"].append(description)
    doc = {
        "cik": "0001234567",
        "name": "ABCD Therapeutics, Inc.",
        "tickers": ["ABCD"],
        "filings": {"recent": columns, "files": []},
    }
    texts = {
        "0001234567-24-000002": "Item 2.02 Results of Operations and Financial Condition.",
        "0001234567-24-000003": "Item 2.02. The company also disclosed a paid promotion.",
    }
    return EdgarFilingSource(
        ticker_cik={"ABCD": 1234567},
        submissions_by_cik={1234567: doc},
        texts=texts,
    )


class _News:
    def __init__(self, items):
        self._items = items

    def Ticker(self, _ticker):  # noqa: N802 - yfinance spelling
        return self

    @property
    def news(self):
        return self._items


def _speculation_source():
    published = "2024-06-04T12:20:00Z"
    return YFinanceNewsSource(_News([{
        "content": {
            "title": "ABCD reportedly considering a reverse split",
            "summary": "Sources say the board is exploring it.",
            "pubDate": published,
            "canonicalUrl": {"url": "https://news.example.com/abcd-rumor"},
            "provider": {"displayName": "Example Desk"},
        },
    }]))


def _query(**kwargs):
    sources = kwargs.pop("sources", [_edgar(), _speculation_source()])
    return get_catalyst_events(
        ["ABCD"], start="2024-06-04", end="2024-06-04",
        sources=sources, now=AS_OF, checked_at=AS_OF, **kwargs)


def _by_accession(events):
    return {event.verification.method: event for event in events}


def _candidate():
    return ScanCandidate(
        symbol="ABCD",
        cik="0001234567",
        as_of_utc=AS_OF_TEXT,
        session="regular",
        scan_id="scan-1",
        price=1.9,
        gap_pct=26.6,
        float_shares=8_000_000.0,
        float_as_of="2024-06-04",
        float_source="test",
        rvol=3.0,
        rvol_baseline="premarket+regular to date / mean of the prior 20 regular sessions",
        premarket_volume_cum=1_500_001.0,
        dollar_volume_20d=2_000_000.0,
        spread_bps=50.0,
        status="matched",
        missing_features=None,
        provenance=Provenance(
            source="test", retrieved_at="2024-06-04T13:46:00Z", dataset_id=1),
    )


def _scores():
    return score_setup(
        htf_aligned=True, sweep_quality=1.0, displacement_structure=True,
        fvg_ob_confluence=True, vwap_confirmed=True, relative_volume=3.0,
        relative_strength=0.02, catalyst_verified=None)


def _catalyst_component(ranked):
    found = [item for item in ranked.components if item.name == "verified_catalyst"]
    assert len(found) == 1
    return found[0]


def _hand(**overrides) -> Catalyst:
    fields = dict(
        type="earnings", ticker="ABCD", status="confirmed",
        event_time="2024-06-04T12:00:00.000Z",
        event_time_raw="2024-06-04T12:00:00.000Z",
        timestamp_quality="acceptance",
        source="sec_edgar",
        source_url="https://www.sec.gov/Archives/edgar/data/1234567/earn.htm",
        evidence="accession=0001234567-24-000002 form=8-K items=2.02",
        dedupe_key="ABCD|earnings|2024-06-04|0001234567-24-000002|earnings",
        family="earnings", title="8-K", rule="item:2.02",
        form="8-K", accession="0001234567-24-000002", cik=1234567,
    )
    fields.update(overrides)
    return Catalyst(**fields)


# -- conversion rules --------------------------------------------------------

def test_confirmed_8k_is_verified_and_not_backfilled(monkeypatch):
    _block_network(monkeypatch)
    query = _query(eight_k_only=True)
    earnings = next(event for event in query.events if "paid promotion" not in event.headline)
    promo = next(event for event in query.events if "paid promotion" in event.headline)
    assert earnings.verified is True
    assert earnings.promotional is False
    assert earnings.confidence == 0.75
    assert earnings.category == "earnings"
    assert earnings.source == "sec_edgar"
    assert earnings.cik == "1234567"
    assert earnings.source_published_at_utc == "2024-06-04T12:00:00Z"
    assert earnings.first_seen_at_utc == AS_OF_TEXT
    assert earnings.first_seen_at_utc != earnings.source_published_at_utc
    assert earnings.verification.checked_at == AS_OF_TEXT
    assert earnings.verification.corroborating_sources == ()
    assert "verified" in earnings.verification.method
    assert "regulator_or_exchange_record" in earnings.verification.method
    assert promo.verified is True
    assert promo.promotional is True
    assert "wording:paid promotion" in promo.verification.method
    assert {event.category for event in query.events} == {"earnings"}
    assert "S-3" in {row.form for row in query.detection.catalysts}


def test_eight_k_only_drops_other_forms_headlines_and_halts(monkeypatch):
    _block_network(monkeypatch)
    mixed = _query(eight_k_only=False)
    kinds = {event.category for event in mixed.events}
    assert "offering.shelf" in kinds
    assert "reverse_split" in kinds
    assert "earnings" in kinds
    only = _query(eight_k_only=True)
    assert {event.category for event in only.events} == {"earnings"}
    assert len(only.events) == 2
    halt = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/">
      <channel><pubDate>Mon, 15 Jan 2024 18:00:00 GMT</pubDate>
        <item>
          <ndaq:IssueSymbol>ABCD</ndaq:IssueSymbol>
          <ndaq:HaltDate>01/15/2024</ndaq:HaltDate>
          <ndaq:HaltTime>09:30:00</ndaq:HaltTime>
          <ndaq:ReasonCode>T1</ndaq:ReasonCode>
          <ndaq:Market>NASDAQ</ndaq:Market>
        </item>
      </channel>
    </rss>"""
    when = datetime(2024, 1, 15, 18, tzinfo=timezone.utc)
    halted = get_catalyst_events(
        ["ABCD"], start="2024-01-15", end="2024-01-15",
        sources=[NasdaqHaltSource(feed_text=halt)], now=when, checked_at=when)
    assert len(halted.events) == 1
    assert halted.events[0].verified is True
    assert halted.events[0].promotional is False
    assert halted.events[0].source_published_at_utc == "2024-01-15T14:30:00Z"
    assert halted.events[0].first_seen_at_utc == "2024-01-15T18:00:00Z"
    skipped = get_catalyst_events(
        ["ABCD"], start="2024-01-15", end="2024-01-15", eight_k_only=True,
        sources=[NasdaqHaltSource(feed_text=halt)], now=when, checked_at=when)
    assert skipped.events == ()
    assert skipped.detection.catalysts


def test_speculation_wire_and_date_only_are_not_verified():
    rumor = to_catalyst_event(_hand(
        type="reverse_split", status="speculation", timestamp_quality="published",
        source="yfinance_news",
        source_url="https://news.example.com/abcd-rumor",
        evidence="publisher=Example Desk\nABCD reportedly considering a reverse split",
        title="ABCD reportedly considering a reverse split",
        rule="text:reverse_split", form=None, accession=None, cik=None,
        family="reverse_split",
        event_time="2024-06-04T12:20:00.000Z",
        event_time_raw="2024-06-04T12:20:00Z",
        dedupe_key="news-rumor",
    ), checked_at=AS_OF)
    assert rumor.verified is False
    assert rumor.promotional is True
    assert rumor.confidence == 0.20
    assert "undecided_source_kept_out_of_a_plus" in rumor.verification.method

    wire = to_catalyst_event(_hand(
        status="confirmed", timestamp_quality="published", source="yfinance_news",
        source_url="https://www.businesswire.com/news/abcd",
        evidence="publisher=Business Wire\nABCD announces results",
        title="ABCD announces results", rule="text:earnings",
        form=None, accession=None, cik=None,
        event_time="2024-06-04T12:20:00.000Z",
        event_time_raw="2024-06-04T12:20:00Z",
        dedupe_key="wire",
    ), checked_at=AS_OF)
    assert wire.verified is False
    assert wire.promotional is False
    assert "company_wire:Business Wire" in wire.verification.method
    assert wire.confidence == 0.75

    dated = to_catalyst_event(_hand(
        timestamp_quality="date_only",
        timestamp_flags=("date_only",),
        event_time="2024-06-04T00:00:00.000Z",
        event_time_raw="2024-06-04",
    ), checked_at=AS_OF)
    assert dated.verified is False
    assert dated.promotional is False
    assert dated.confidence == 0.75


def test_ids_are_deterministic_and_first_seen_follows_the_observation():
    early = datetime(2024, 6, 4, 12, 30, tzinfo=timezone.utc)
    later = datetime(2024, 6, 4, 16, tzinfo=timezone.utc)
    first = to_catalyst_event(_hand(), checked_at=early)
    second = to_catalyst_event(_hand(), checked_at=later)
    assert first.event_id == second.event_id
    assert first.content_hash == second.content_hash
    assert first.first_seen_at_utc == "2024-06-04T12:30:00Z"
    assert second.first_seen_at_utc == "2024-06-04T16:00:00Z"
    assert first.source_published_at_utc == "2024-06-04T12:00:00Z"
    changed = to_catalyst_event(_hand(evidence="different evidence"), checked_at=early)
    assert changed.content_hash != first.content_hash
    corroborated = to_catalyst_event(_hand(
        corroborated=True,
        corroborating=(Sighting(
            source="yfinance_news",
            source_url="https://news.example.com/abcd",
            status="speculation",
            event_time="2024-06-04T12:20:00.000Z",
            evidence="publisher=Example Desk\nrumor",
            title="rumor",
        ),),
    ), checked_at=early)
    assert corroborated.confidence == 0.90
    assert corroborated.verification.corroborating_sources == (
        "yfinance_news https://news.example.com/abcd",)
    live = to_catalyst_event(_hand())
    assert live.first_seen_at_utc > live.source_published_at_utc
    with pytest.raises(TypeError):
        to_catalyst_event({"type": "earnings"})  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        to_catalyst_event(_hand(), checked_at=datetime(2024, 6, 4, 12, 0))


def test_confidence_stays_inside_the_unit_interval():
    for status, corroborated, expected in (
        ("confirmed", False, 0.75),
        ("confirmed", True, 0.90),
        ("unverified", False, 0.30),
        ("unverified", True, 0.45),
        ("speculation", False, 0.20),
        ("speculation", True, 0.35),
    ):
        event = to_catalyst_event(_hand(
            status=status,
            timestamp_quality="published" if status != "confirmed" else "acceptance",
            source="yfinance_news" if status != "confirmed" else "sec_edgar",
            corroborated=corroborated,
            corroborating=(Sighting(
                source="nasdaq_halts",
                source_url="https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts",
                status="confirmed",
                event_time="2024-06-04T12:00:00.000Z",
                evidence="halt",
                title="halt",
            ),) if corroborated else (),
        ), checked_at=AS_OF)
        assert event.confidence == expected
        assert 0.0 <= event.confidence <= 1.0


# -- ranker -------------------------------------------------------------------

def test_converted_8k_counts_and_speculation_promo_and_future_do_not(monkeypatch):
    _block_network(monkeypatch)
    query = _query(eight_k_only=True)
    good = next(event for event in query.events if event.promotional is False)
    promo = next(event for event in query.events if event.promotional is True)
    rumor = to_catalyst_event(_hand(
        type="reverse_split", status="speculation", timestamp_quality="published",
        source="yfinance_news",
        source_url="https://news.example.com/abcd-rumor",
        evidence="publisher=Example Desk\nABCD reportedly considering a reverse split",
        title="ABCD reportedly considering a reverse split",
        rule="text:reverse_split", form=None, accession=None, cik=None,
        family="reverse_split",
        event_time="2024-06-04T12:20:00.000Z",
        event_time_raw="2024-06-04T12:20:00Z",
        dedupe_key="news-rumor",
    ), checked_at=AS_OF)
    future = to_catalyst_event(_hand(
        event_time="2024-06-04T18:00:00.000Z",
        event_time_raw="2024-06-04T18:00:00.000Z",
        accession="0001234567-24-000099",
        source_url="https://www.sec.gov/Archives/edgar/data/1234567/future.htm",
        dedupe_key="future",
    ), checked_at=datetime(2024, 6, 4, 18, 5, tzinfo=timezone.utc))
    assert future.verified is True
    assert future.usable_at(AS_OF_TEXT) is False
    assert good.usable_at(AS_OF_TEXT) is True

    scores = _scores()
    candidate = _candidate()
    awarded = rank_setup(candidate, [good], scores)
    component = _catalyst_component(awarded)
    assert component.points == DEFAULT_WEIGHTS["verified_catalyst"]
    assert good.event_id in component.reason
    assert awarded.classification == "A+"
    assert awarded.inputs_ref.catalyst_event_ids == (good.event_id,)

    for blocked in (rumor, promo, future):
        ranked = rank_setup(candidate, [blocked], scores)
        missed = _catalyst_component(ranked)
        assert missed.points == 0
        assert ranked.classification != "A+"
    assert "unverified" in _catalyst_component(rank_setup(candidate, [rumor], scores)).reason
    assert "promotional" in _catalyst_component(rank_setup(candidate, [promo], scores)).reason
    assert "not usable" in _catalyst_component(rank_setup(candidate, [future], scores)).reason

    detected_rumor = next(
        event for event in _query(eight_k_only=False).events
        if event.category == "reverse_split")
    detected_rank = rank_setup(candidate, [detected_rumor], scores)
    assert _catalyst_component(detected_rank).points == 0
    assert detected_rank.classification != "A+"
