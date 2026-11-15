"""Contracts, catalyst timing, setup gates, and the scanner adapter."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from pal.api.services import ResearchService
from pal.contracts import (
    CatalystEvent,
    Provenance,
    RankedSetup,
    ScanCandidate,
    UnmappedScannerSession,
    Verification,
    adapt_scan,
    scan_candidate_from_scanner,
)
from pal.ldms.scoring import DEFAULT_WEIGHTS, score_setup
from pal.ldms.service import LDMSResearch
from pal.ranking.setups import SetupRankConfig, rank_setup
from pal.scanner import ScannerEngine

ET = ZoneInfo("America/New_York")


def et(date: str, hour: int, minute: int) -> str:
    stamp = datetime.fromisoformat(f"{date}T{hour:02d}:{minute:02d}").replace(tzinfo=ET)
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_candidate(**overrides) -> ScanCandidate:
    fields = dict(
        symbol="abcd",
        cik="0001234567",
        as_of_utc="2024-06-04T13:45:00Z",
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
    fields.update(overrides)
    return ScanCandidate(**fields)


def make_event(**overrides) -> CatalystEvent:
    verification = overrides.pop("verification", None) or Verification(
        method="edgar",
        corroborating_sources=("sec",),
        checked_at="2024-06-04T12:06:00Z",
    )
    fields = dict(
        event_id="evt-1",
        symbol="ABCD",
        cik="0001234567",
        headline="Company awarded a supply contract",
        category="contract",
        source="sec",
        source_url="https://www.sec.gov/Archives/example",
        source_published_at_utc="2024-06-04T12:00:00Z",
        first_seen_at_utc="2024-06-04T12:05:00Z",
        content_hash="abc123",
        verified=True,
        verification=verification,
        promotional=False,
        confidence=0.9,
    )
    fields.update(overrides)
    return CatalystEvent(**fields)


def full_ldms(**overrides):
    fields = dict(
        htf_aligned=True, sweep_quality=1.0, displacement_structure=True,
        fvg_ob_confluence=True, vwap_confirmed=True, relative_volume=3.0,
        relative_strength=0.02, catalyst_verified=None,
    )
    fields.update(overrides)
    return score_setup(**fields)


def _component(ranked, name):
    found = [item for item in ranked.components if item.name == name]
    assert len(found) == 1
    return found[0]


# -- contracts -----------------------------------------------------------

def test_records_round_trip_through_json():
    candidate = make_candidate()
    assert candidate.symbol == "ABCD"
    assert ScanCandidate.from_json(candidate.to_json()) == candidate

    event = make_event()
    assert CatalystEvent.from_json(event.to_json()) == event
    assert event.usable_at("2024-06-04T13:45:00Z") is True
    assert event.usable_at("2024-06-04T12:05:00Z") is True

    ranked = rank_setup(candidate, [event], full_ldms(), ldms_signal_id="sig-9")
    assert RankedSetup.from_json(ranked.to_json()) == ranked
    assert ranked.inputs_ref.scan_id == "scan-1"
    assert ranked.inputs_ref.catalyst_event_ids == ("evt-1",)
    assert ranked.inputs_ref.ldms_signal_id == "sig-9"


def test_validation_rejects_a_hidden_gap_and_a_bad_session():
    with pytest.raises(ValueError, match="session"):
        make_candidate(session="closed")
    with pytest.raises(ValueError, match="missing_features"):
        make_candidate(missing_features=("not-a-real-gap",))
    with pytest.raises(ValueError, match="matched"):
        make_candidate(spread_bps=None, status="matched")
    with pytest.raises(ValueError, match="timezone-aware"):
        make_event(source_published_at_utc="2024-06-04T12:00:00")


def test_usable_at_rejects_a_future_publication_or_sighting():
    as_of = "2024-06-04T13:45:00Z"
    published_later = make_event(source_published_at_utc="2024-06-04T14:00:00Z")
    seen_later = make_event(first_seen_at_utc="2024-06-04T14:00:00Z")
    assert published_later.usable_at(as_of) is False
    assert seen_later.usable_at(as_of) is False
    # The later of the two times is what matters, even if the other is early.
    assert published_later.usable_at("2024-06-04T14:00:00Z") is True


def test_ranked_setup_cannot_claim_a_plus_without_catalyst_points():
    event = make_event()
    ranked = rank_setup(make_candidate(), [event], full_ldms())
    payload = ranked.to_dict()
    catalyst = next(item for item in payload["components"] if item["name"] == "verified_catalyst")
    catalyst["points"] = 0
    catalyst["reason"] = "cleared by hand"
    payload["total"] = round(payload["total"] - ranked.components[-1].points, 4)
    # The catalyst component may not be last after construction; recompute.
    payload["total"] = round(sum(item["points"] for item in payload["components"]), 4)
    payload["classification"] = "A+"
    with pytest.raises(ValueError, match="A\\+"):
        RankedSetup.from_dict(payload)


# -- gates and score -----------------------------------------------------

def test_each_hard_gate_rejects_on_its_own():
    scores = full_ldms()
    event = [make_event()]
    cases = {
        "price": dict(price=0.49),
        "float": dict(float_shares=25_000_000),
        "spread": dict(spread_bps=200.01),
        "liquidity": dict(premarket_volume_cum=999_999),
    }
    for gate, overrides in cases.items():
        ranked = rank_setup(make_candidate(**overrides), event, scores)
        assert ranked.hard_gates_failed == (gate,), gate
        assert ranked.classification == "reject"
    missing_cases = {
        "price": dict(price=None, status="rejected"),
        "float": dict(float_shares=None, float_source="missing", status="degraded"),
        "spread": dict(spread_bps=None, status="degraded"),
        "liquidity": dict(premarket_volume_cum=None, status="degraded"),
    }
    for gate, overrides in missing_cases.items():
        ranked = rank_setup(make_candidate(**overrides), event, scores)
        assert gate in ranked.hard_gates_failed
        assert ranked.classification == "reject"
        assert ranked.total >= 0


def test_gate_boundaries_match_the_stated_universe():
    scores = full_ldms()
    event = [make_event()]
    inside = rank_setup(make_candidate(price=0.50, spread_bps=200), event, scores)
    assert inside.hard_gates_failed == ()
    assert rank_setup(make_candidate(price=5), event, scores).hard_gates_failed == ()
    assert "float" in rank_setup(
        make_candidate(float_shares=25_000_000), event, scores).hard_gates_failed
    assert "float" not in rank_setup(
        make_candidate(float_shares=24_999_999), event, scores).hard_gates_failed
    assert "liquidity" not in rank_setup(
        make_candidate(premarket_volume_cum=1_000_000), event, scores).hard_gates_failed
    dollar = SetupRankConfig(min_dollar_volume_20d=5_000_000)
    blocked = rank_setup(
        make_candidate(dollar_volume_20d=4_000_000), event, scores, config=dollar)
    assert blocked.hard_gates_failed == ("liquidity",)
    unknown = rank_setup(
        make_candidate(dollar_volume_20d=None, status="degraded"), event, scores, config=dollar)
    assert "liquidity" in unknown.hard_gates_failed


def test_a_missing_component_caps_the_score_and_is_listed():
    ranked = rank_setup(
        make_candidate(), [make_event()], full_ldms(htf_aligned=None))
    htf = _component(ranked, "htf_alignment")
    assert htf.available is False
    assert htf.points == 0
    assert "htf_alignment" in ranked.missing
    complete = rank_setup(make_candidate(), [make_event()], full_ldms())
    assert ranked.total == pytest.approx(complete.total - DEFAULT_WEIGHTS["htf_alignment"])
    assert ranked.classification != "A+"


def test_no_a_plus_without_a_verified_non_promotional_usable_catalyst():
    candidate = make_candidate()
    scores = full_ldms()
    bare = rank_setup(candidate, None, scores)
    assert "verified_catalyst" in bare.missing
    assert bare.classification != "A+"
    assert _component(bare, "verified_catalyst").points == 0

    promotional = rank_setup(candidate, [make_event(promotional=True)], scores)
    assert _component(promotional, "verified_catalyst").points == 0
    assert "promotional" in _component(promotional, "verified_catalyst").reason
    assert promotional.classification != "A+"

    unverified = rank_setup(candidate, [make_event(verified=False)], scores)
    assert "unverified" in _component(unverified, "verified_catalyst").reason
    assert unverified.classification != "A+"

    future = rank_setup(
        candidate, [make_event(first_seen_at_utc="2024-06-04T14:00:00Z")], scores)
    assert "not usable" in _component(future, "verified_catalyst").reason
    assert future.classification != "A+"

    other_symbol = rank_setup(candidate, [make_event(symbol="ZZZZ")], scores)
    assert other_symbol.classification != "A+"

    awarded = rank_setup(candidate, [make_event()], scores)
    assert awarded.classification == "A+"
    assert _component(awarded, "verified_catalyst").points == DEFAULT_WEIGHTS["verified_catalyst"]


def test_correlated_volume_and_strength_are_not_both_counted():
    candidate = make_candidate(rvol=9.0)
    # The LDMS score itself still lists both. The ranker must not.
    ldms = full_ldms(catalyst_verified=True)
    assert _points(ldms, "relative_volume") > 0
    assert _points(ldms, "relative_strength") > 0
    ranked = rank_setup(candidate, [make_event()], ldms)
    volume = _component(ranked, "relative_volume")
    strength = _component(ranked, "relative_strength")
    assert volume.points == DEFAULT_WEIGHTS["relative_volume"]
    assert strength.points == 0
    assert "correlated with relative_volume" in strength.reason
    assert [item.name for item in ranked.components].count("relative_volume") == 1
    assert all(item.name != "rvol" for item in ranked.components)
    # Catalyst is replaced, not added on top of the LDMS catalyst award,
    # and the dropped strength points stay out of the total.
    assert ranked.total == pytest.approx(
        sum(DEFAULT_WEIGHTS.values()) - DEFAULT_WEIGHTS["relative_strength"])


def _points(score, name) -> float:
    return next(item.points for item in score.components if item.name == name)


# -- scanner adapter -----------------------------------------------------

def _bars():
    return pd.DataFrame([
        {"ts": et("2024-06-03", 10, 0), "open": 1.50, "high": 1.55, "low": 1.40,
         "close": 1.50, "volume": 100_000},
        {"ts": et("2024-06-04", 8, 0), "open": 1.60, "high": 1.62, "low": 1.58,
         "close": 1.60, "volume": 1_500_001},
        {"ts": et("2024-06-04", 9, 45), "open": 1.90, "high": 1.92, "low": 1.75,
         "close": 1.90, "volume": 50_000, "float": 8_000_000,
         "bid": 1.90, "ask": 1.91},
    ])


def test_scanner_output_adapts_and_round_trips():
    scan = ScannerEngine().scan(frames={"abcd": _bars()})
    from_object, skipped = adapt_scan(scan)
    from_dict, skipped_dict = adapt_scan(scan.to_dict())
    assert skipped == []
    assert skipped_dict == []
    assert len(from_object) == 1
    assert from_dict[0] == from_object[0]
    candidate = from_object[0]
    assert ScanCandidate.from_json(candidate.to_json()) == candidate
    assert candidate.symbol == "ABCD"
    assert candidate.session == "regular"
    assert candidate.price == pytest.approx(1.90)
    assert candidate.gap_pct == pytest.approx(26.666667)
    assert candidate.float_shares == pytest.approx(8_000_000)
    assert candidate.premarket_volume_cum == pytest.approx(1_500_001)
    assert candidate.rvol == pytest.approx(15.50001)
    assert "prior" in candidate.rvol_baseline
    assert "session" in candidate.rvol_baseline
    assert candidate.spread_bps == pytest.approx((0.01 / 1.905) * 10_000)
    assert candidate.dollar_volume_20d is None
    assert candidate.float_as_of is None
    assert "dollar_volume_20d" in candidate.missing_features
    assert "float_as_of" in candidate.missing_features
    assert candidate.status == "degraded"
    assert candidate.scan_id == f"{scan.scanner_version}:{scan.scanned_at}"
    assert candidate.provenance.source == "scanner"
    # The same row, once the snapshot carries the keys the ranker needs.
    payload = scan.results[0].to_dict()
    payload["snapshot"]["dollar_volume_20d"] = 2_000_000
    payload["snapshot"]["float_as_of"] = "2024-06-04"
    payload["snapshot"]["cik"] = 1234567
    completed = scan_candidate_from_scanner(
        payload, scan_id=candidate.scan_id, retrieved_at=scan.scanned_at)
    assert completed.status == "matched"
    assert completed.cik == "1234567"
    assert completed.missing_features == ()
    assert ScanCandidate.from_json(completed.to_json()) == completed


def test_scanner_phase_maps_to_the_contract_session():
    premarket = ScannerEngine().scan(
        frames={"ABCD": _bars()}, as_of="2024-06-04T12:00:00Z")
    assert scan_candidate_from_scanner(premarket.results[0]).session == "premarket"
    after = pd.DataFrame([
        {"ts": et("2024-06-03", 10, 0), "open": 1.0, "high": 1.0, "low": 1.0,
         "close": 1.0, "volume": 10},
        {"ts": et("2024-06-04", 16, 5), "open": 1.2, "high": 1.2, "low": 1.2,
         "close": 1.2, "volume": 10},
    ])
    scanned = ScannerEngine().scan(frames={"ABCD": after})
    assert scan_candidate_from_scanner(scanned.results[0]).session == "after"
    closed = pd.DataFrame([
        {"ts": et("2024-06-08", 10, 0), "open": 1.0, "high": 1.0, "low": 1.0,
         "close": 1.0, "volume": 10},
    ])
    weekend = ScannerEngine().scan(frames={"ABCD": closed})
    candidates, skipped = adapt_scan(weekend)
    assert candidates == []
    assert skipped[0]["phase"] == "closed"
    with pytest.raises(UnmappedScannerSession):
        scan_candidate_from_scanner(weekend.results[0])


def test_rank_setups_service_stays_research_only(market):
    scan = ScannerEngine().scan(frames={"ABCD": _bars()})
    payload = ResearchService(market.db).rank_setups(scan.to_dict())
    assert payload["live_trading"] is False
    assert payload["note"]
    assert payload["ranked"]
    row = payload["ranked"][0]
    assert row["classification"] != "A+"
    assert "verified_catalyst" in row["missing"]


def test_ldms_score_uses_a_real_catalyst_event(market):
    dataset_id, md = market.fetch_and_store(
        "synthetic", "MNQ", interval="5m", start="2024-01-02", end="2024-01-05")
    research = LDMSResearch(market.db)
    bare = research.setup_score(dataset_id)
    assert "verified_catalyst" in bare["missing"]
    event = make_event(
        symbol="MNQ",
        source_published_at_utc="2024-01-01T00:00:00Z",
        first_seen_at_utc="2024-01-01T00:01:00Z",
        verification=Verification(
            method="edgar", corroborating_sources=(), checked_at="2024-01-01T00:02:00Z"),
    )
    awarded = research.setup_score(dataset_id, catalysts=[event])
    assert "verified_catalyst" not in awarded["missing"]
    assert awarded["inputs"]["catalyst_verified"] is True
    assert awarded["inputs"]["catalyst_event_ids"] == ["evt-1"]
    late = make_event(
        symbol="MNQ",
        event_id="evt-late",
        source_published_at_utc="2026-12-01T00:00:00Z",
        first_seen_at_utc="2026-12-01T00:01:00Z",
        verification=Verification(
            method="edgar", corroborating_sources=(), checked_at="2026-12-01T00:02:00Z"),
    )
    missed = research.setup_score(dataset_id, catalysts=[late])
    assert missed["inputs"]["catalyst_verified"] is False
    assert "verified_catalyst" not in missed["missing"]
    assert md.frame["ts"].iloc[-1] < "2026-12-01T00:00:00Z"
