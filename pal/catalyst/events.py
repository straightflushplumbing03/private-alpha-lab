"""Turn a detected :class:`~pal.catalyst.model.Catalyst` into a ``CatalystEvent``.

``pal.ranking`` accepts only ``pal.contracts.CatalystEvent``. It does not
convert the detector record, and it does not treat a dict as "no catalyst".
This module is that conversion. ``verified``, ``promotional``, and
``confidence`` are set from the record in hand. None of them has a silent
default that would let an unknown event count toward A+.

Verified
    True only when ``status`` is ``confirmed``, the source is a primary record
    (SEC filing or an exchange halt notice), and the timestamp quality is an
    authoritative clock: ``acceptance`` or ``exchange``. Speculation,
    unverified headlines, a publish-time headline (including a company wire),
    ``date_only``, and ``assumed_utc`` are not verified.

Promotional
    True when the title or evidence contains paid-promotion wording.
    False when the source is an SEC filing or an exchange halt notice and that
    wording is absent: those documents are regulator or exchange records.
    False when the headline publisher is a company wire and that wording is
    absent. Every other source is ``promotional=True``. An unknown publisher
    is not assumed clean, because a clean default would let it count toward A+.

Confidence
    In ``[0, 1]``, from status and whether another source corroborated the
    same event. Promotional does not change the number; it is its own flag.

    | status | corroborated | confidence |
    |---|---|---|
    | confirmed | yes | 0.90 |
    | confirmed | no | 0.75 |
    | unverified | yes | 0.45 |
    | unverified | no | 0.30 |
    | speculation | yes | 0.35 |
    | speculation | no | 0.20 |

Timestamps
    ``source_published_at_utc`` is the detector's event time (SEC acceptance,
    exchange halt clock, or headline publish time). ``first_seen_at_utc`` is
    ``checked_at``, the moment this conversion observed the record. It is
    never replaced with an earlier event time. ``usable_at(as_of)`` uses the
    later of the two, so backfilling first-seen would let a filing count
    before this process had seen it. Omit ``checked_at`` and the observation
    time is the current UTC clock, not the filing clock.

``event_id`` and ``content_hash`` are SHA-256 of the source identity and the
evidence. They do not include ``checked_at``, so a later observation of the
same filing keeps the same id and hash.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from pal.catalyst.classify import base_form, is_company_release
from pal.catalyst.engine import get_catalysts
from pal.catalyst.model import Catalyst, CatalystResult
from pal.contracts import CatalystEvent, Verification

# Clocks the detector treats as the source's own time, not a scrape time.
_AUTHORITATIVE_QUALITY = {"acceptance", "exchange"}
_PRIMARY_SOURCES = {"sec_edgar", "nasdaq_halts", "nyse_halts"}
_WEAK_FLAGS = {"date_only", "assumed_utc", "missing", "unparseable", "future", "implausible"}

# Wording that says the item is a promotion. A bare "offering" is not this.
_PROMO = re.compile(
    r"\bpaid promotion\b|\bpaid advertisement\b|\bstock promotion\b|"
    r"\binvestor awareness campaign\b|\bthird[- ]party advertiser\b|"
    r"\bsponsored (?:content|advertisement|post)\b|"
    r"\bthis is a paid\b|"
    r"\bpromotional material\b|\bnewsletter promotion\b|"
    r"\bpromoter compensation\b",
    re.I,
)

_CONFIDENCE = {
    ("confirmed", True): 0.90,
    ("confirmed", False): 0.75,
    ("unverified", True): 0.45,
    ("unverified", False): 0.30,
    ("speculation", True): 0.35,
    ("speculation", False): 0.20,
}


@dataclass(frozen=True)
class CatalystEventQuery:
    """Converted events plus the detection result that produced them.

    Source errors stay on ``detection``. They are not turned into events.
    """

    events: tuple[CatalystEvent, ...]
    detection: CatalystResult


def is_eight_k(catalyst: Catalyst) -> bool:
    """True for an 8-K or 8-K/A. Other forms, headlines, and halts are not."""
    return base_form(catalyst.form or "") == "8-K"


def to_catalyst_event(catalyst: Catalyst, *,
                      checked_at: datetime | str | None = None) -> CatalystEvent:
    """Convert one detector record. A dict is refused, not interpreted."""
    if not isinstance(catalyst, Catalyst):
        raise TypeError(
            "to_catalyst_event requires a pal.catalyst.model.Catalyst; "
            "a dict is not converted into an event")
    observed = observation_time(checked_at)
    verified = is_verified(catalyst)
    promotional, promo_reason = promotional_decision(catalyst)
    corroborated = bool(catalyst.corroborated or catalyst.corroborating)
    return CatalystEvent(
        event_id=event_id_for(catalyst),
        symbol=catalyst.ticker,
        cik=None if catalyst.cik is None else str(catalyst.cik),
        headline=catalyst.title,
        category=catalyst.type,
        source=catalyst.source,
        source_url=catalyst.source_url,
        source_published_at_utc=catalyst.event_time,
        first_seen_at_utc=observed,
        content_hash=content_hash_for(catalyst),
        verified=verified,
        verification=Verification(
            method=verification_method(catalyst, verified=verified, promo_reason=promo_reason),
            corroborating_sources=corroborating_sources(catalyst),
            checked_at=observed,
        ),
        promotional=promotional,
        confidence=_CONFIDENCE[(catalyst.status, corroborated)],
    )


def get_catalyst_events(tickers, *, start=None, end=None, sources=None, now=None,
                        checked_at: datetime | str | None = None,
                        eight_k_only: bool = False, freshness=None,
                        dedupe_window=None, lookback_days: int = 30,
                        user_agent: str | None = None,
                        cache_dir=None) -> CatalystEventQuery:
    """Detect catalysts and convert them.

    ``eight_k_only`` drops everything whose form is not an 8-K. ``checked_at``
    is the observation time stored as ``first_seen_at_utc``. When it is
    omitted, the query clock (``now``, otherwise the current UTC time) is
    used. The filing's acceptance time is not substituted for it.
    """
    observed = checked_at if checked_at is not None else now
    result = get_catalysts(
        tickers, start=start, end=end, sources=sources,
        now=now if now is not None else observed,
        freshness=freshness, dedupe_window=dedupe_window,
        lookback_days=lookback_days, user_agent=user_agent, cache_dir=cache_dir)
    stamp = checked_at if checked_at is not None else observed
    events = tuple(
        to_catalyst_event(row, checked_at=stamp)
        for row in result.catalysts
        if not eight_k_only or is_eight_k(row)
    )
    return CatalystEventQuery(events, result)


def is_verified(catalyst: Catalyst) -> bool:
    """Confirmed primary source with an acceptance or exchange clock."""
    if catalyst.status != "confirmed":
        return False
    if catalyst.source not in _PRIMARY_SOURCES:
        return False
    if catalyst.timestamp_quality not in _AUTHORITATIVE_QUALITY:
        return False
    if _WEAK_FLAGS.intersection(catalyst.timestamp_flags):
        return False
    return True


def promotional_decision(catalyst: Catalyst) -> tuple[bool, str]:
    """``(promotional, reason)``. Unknown sources stay promotional."""
    text = f"{catalyst.title}\n{catalyst.evidence}"
    match = _PROMO.search(text)
    if match:
        return True, "wording:" + " ".join(match.group(0).lower().split())
    if catalyst.source in _PRIMARY_SOURCES:
        return False, "regulator_or_exchange_record"
    publisher = _publisher(catalyst)
    if is_company_release(publisher):
        return False, "company_wire:" + publisher
    return True, "undecided_source_kept_out_of_a_plus"


def observation_time(checked_at: datetime | str | None) -> datetime | str:
    """The time we observed the record. Never the event's own earlier clock."""
    if checked_at is None:
        return datetime.now(timezone.utc)
    if isinstance(checked_at, datetime):
        if checked_at.tzinfo is None:
            raise ValueError("checked_at must be timezone-aware")
        return checked_at.astimezone(timezone.utc)
    return checked_at


def event_id_for(catalyst: Catalyst) -> str:
    """Stable id for one source record. Independent of when we looked."""
    material = "\n".join((
        catalyst.source,
        catalyst.ticker.upper(),
        catalyst.type,
        catalyst.accession or "",
        catalyst.source_url,
        catalyst.event_time,
        catalyst.rule,
    ))
    return hashlib.sha256(material.encode()).hexdigest()


def content_hash_for(catalyst: Catalyst) -> str:
    """Hash of the evidence text the detector stored."""
    material = "\n".join((
        catalyst.evidence,
        catalyst.event_time_raw,
        catalyst.source_url,
        catalyst.type,
    ))
    return hashlib.sha256(material.encode()).hexdigest()


def verification_method(catalyst: Catalyst, *, verified: bool, promo_reason: str) -> str:
    decision = "verified" if verified else "not_verified"
    return (
        f"status={catalyst.status};timestamp_quality={catalyst.timestamp_quality};"
        f"rule={catalyst.rule};{decision};promotional={promo_reason}"
    )


def corroborating_sources(catalyst: Catalyst) -> tuple[str, ...]:
    """Other sources that reported the same event. The primary source is not repeated."""
    out: list[str] = []
    for sighting in catalyst.corroborating:
        label = sighting.source.strip()
        url = (sighting.source_url or "").strip()
        text = f"{label} {url}".strip() if url else label
        if text and text not in out:
            out.append(text)
    return tuple(out)


def _publisher(catalyst: Catalyst) -> str:
    for line in catalyst.evidence.splitlines():
        if line.lower().startswith("publisher="):
            return line.split("=", 1)[1].strip()
    return ""
