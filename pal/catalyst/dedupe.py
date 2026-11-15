"""Collapse the same event reported by more than one source.

Distinct SEC filings are never merged: two accessions are two filings even
when they are days apart. A headline is attached to the nearest filing or
halt of the same family inside the corroboration window. Headlines with the
same title are treated as one story even when the later one is a republish,
and that republish is flagged.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from pal.catalyst.model import Catalyst, Sighting
from pal.catalyst.timestamps import iso_z, parse_iso_z

HALT_SOURCES = {"nasdaq_halts", "nyse_halts"}
_SAME_STORY = timedelta(days=120)
_HALT_GAP = timedelta(minutes=10)


def dedupe(catalysts: list[Catalyst], *, now: datetime,
           freshness: timedelta, dedupe_window: timedelta) -> list[Catalyst]:
    filings = [c for c in catalysts if c.source == "sec_edgar"]
    halts = [c for c in catalysts if c.source in HALT_SOURCES]
    news = [c for c in catalysts if c.source not in {"sec_edgar"} | HALT_SOURCES]

    groups: list[list[Catalyst]] = [[c] for c in filings]
    groups.extend(_cluster_halts(halts))

    leftover: list[Catalyst] = []
    for item in news:
        slot = _nearest(groups, item, dedupe_window)
        if slot is None:
            leftover.append(item)
        else:
            groups[slot].append(item)
    groups.extend(_cluster_news(leftover))

    collapsed = [collapse(group, now=now, freshness=freshness) for group in groups if group]
    collapsed.sort(key=lambda c: (c.event_time, c.ticker, c.type), reverse=True)
    return _unique_keys(collapsed)


def collapse(group: list[Catalyst], *, now: datetime,
             freshness: timedelta) -> Catalyst:
    primary = min(group, key=lambda c: (_rank(c), parse_iso_z(c.event_time)))
    event = parse_iso_z(primary.event_time)
    stale = (now - event) > freshness
    rereported = False
    for other in group:
        reported = parse_iso_z(other.observed_time or other.event_time)
        if reported - event > freshness:
            rereported = True
            break
    flags = list(primary.timestamp_flags)
    if stale and "stale" not in flags:
        flags.append("stale")
    if rereported and "rereported" not in flags:
        flags.append("rereported")
    others = [c for c in group if c is not primary]
    sources = {c.source for c in group}
    sightings = tuple(
        Sighting(
            source=c.source, source_url=c.source_url, status=c.status,
            event_time=c.event_time, evidence=_short(c.evidence), title=c.title,
        )
        for c in others
    )
    anchor = primary.accession or _norm_title(primary.title) or primary.source_url
    key = (f"{primary.ticker}|{primary.family}|{primary.event_time[:10]}|"
           f"{anchor}|{primary.type}")
    return Catalyst(
        type=primary.type,
        ticker=primary.ticker,
        status=_status(group),
        event_time=iso_z(event),
        event_time_raw=primary.event_time_raw,
        timestamp_quality=primary.timestamp_quality,
        source=primary.source,
        source_url=primary.source_url,
        evidence=primary.evidence,
        dedupe_key=key,
        family=primary.family,
        title=primary.title,
        rule=primary.rule,
        observed_time=primary.observed_time,
        observed_time_raw=primary.observed_time_raw,
        timestamp_flags=tuple(flags),
        stale=stale,
        accession=primary.accession,
        cik=primary.cik,
        form=primary.form,
        items=primary.items,
        corroborated=len(sources) > 1,
        corroborating=sightings,
    )


def _status(group: list[Catalyst]) -> str:
    """A primary source confirms the event. A hedge does not un-confirm a filing."""
    if any(c.status == "confirmed" and _rank(c) <= 2 for c in group):
        return "confirmed"
    if any(c.status == "speculation" for c in group):
        return "speculation"
    if any(c.status == "confirmed" for c in group):
        return "confirmed"
    return "unverified"


def _rank(catalyst: Catalyst) -> int:
    if catalyst.source == "sec_edgar":
        return 0
    if catalyst.source in HALT_SOURCES:
        return 1
    if catalyst.status == "confirmed":
        return 2
    if catalyst.status == "speculation":
        return 4
    return 3


def _cluster_halts(halts: list[Catalyst]) -> list[list[Catalyst]]:
    ordered = sorted(halts, key=lambda c: (c.ticker, c.family, c.event_time))
    groups: list[list[Catalyst]] = []
    for halt in ordered:
        placed = False
        for group in groups:
            anchor = group[0]
            if anchor.ticker != halt.ticker or anchor.family != halt.family:
                continue
            if abs(parse_iso_z(anchor.event_time) - parse_iso_z(halt.event_time)) <= _HALT_GAP:
                group.append(halt)
                placed = True
                break
        if not placed:
            groups.append([halt])
    return groups


def _cluster_news(items: list[Catalyst]) -> list[list[Catalyst]]:
    groups: list[list[Catalyst]] = []
    for item in items:
        placed = False
        for group in groups:
            if _same_story(group[0], item):
                group.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])
    return groups


def _same_story(left: Catalyst, right: Catalyst) -> bool:
    if left.ticker != right.ticker or left.family != right.family:
        return False
    if abs(parse_iso_z(left.event_time) - parse_iso_z(right.event_time)) > _SAME_STORY:
        return False
    if left.source_url and left.source_url == right.source_url:
        return True
    return _similar_title(left.title, right.title)


def _nearest(groups: list[list[Catalyst]], item: Catalyst,
             window: timedelta) -> int | None:
    best: int | None = None
    best_delta: timedelta | None = None
    when = parse_iso_z(item.event_time)
    for index, group in enumerate(groups):
        anchor = group[0]
        if anchor.ticker != item.ticker or anchor.family != item.family:
            continue
        delta = abs(parse_iso_z(anchor.event_time) - when)
        if delta > window:
            continue
        if best_delta is None or delta < best_delta:
            best = index
            best_delta = delta
    return best


def _similar_title(left: str, right: str) -> bool:
    a, b = _norm_title(left), _norm_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 40 and (a in b or b in a):
        return True
    return False


def _norm_title(title: str) -> str:
    text = (title or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _short(text: str, limit: int = 500) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + " [truncated]"


def _unique_keys(catalysts: list[Catalyst]) -> list[Catalyst]:
    seen: dict[str, int] = {}
    out: list[Catalyst] = []
    for catalyst in catalysts:
        key = catalyst.dedupe_key
        if key in seen:
            seen[key] += 1
            key = f"{key}|{seen[key]}"
            catalyst = Catalyst(
                type=catalyst.type, ticker=catalyst.ticker, status=catalyst.status,
                event_time=catalyst.event_time, event_time_raw=catalyst.event_time_raw,
                timestamp_quality=catalyst.timestamp_quality, source=catalyst.source,
                source_url=catalyst.source_url, evidence=catalyst.evidence,
                dedupe_key=key, family=catalyst.family, title=catalyst.title,
                rule=catalyst.rule, observed_time=catalyst.observed_time,
                observed_time_raw=catalyst.observed_time_raw,
                timestamp_flags=catalyst.timestamp_flags, stale=catalyst.stale,
                accession=catalyst.accession, cik=catalyst.cik, form=catalyst.form,
                items=catalyst.items, corroborated=catalyst.corroborated,
                corroborating=catalyst.corroborating,
            )
        else:
            seen[key] = 1
        out.append(catalyst)
    return out
