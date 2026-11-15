"""Exchange halt notices.

Nasdaq Trader publishes a public RSS feed. NYSE publishes a public JSON
document used by its halt page. Both were readable without a key on
2026-11-15. Halt clocks in both feeds are US Eastern; this module converts
them to UTC and records that assumption in the evidence. NYSE has no separate
historical halt archive here, and neither feed is a long history: a halt that
is still listed days later is returned and flagged stale / re-reported.

The fetch function is injectable. Tests pass the raw feed and do not connect.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

from pal.catalyst.model import Catalyst, Rejection, SourceBatch, SourceReport
from pal.catalyst.timestamps import NEWS_EARLIEST, check_timestamp, iso_z
from pal.data.edgar_universe import DEFAULT_USER_AGENT

NASDAQ_HALT_URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
NYSE_HALT_URL = "https://www.nyse.com/api/trade-halts/current"
_ET = ZoneInfo("America/New_York")
_NS = {"ndaq": "http://www.nasdaqtrader.com/"}

# Published Nasdaq reason codes. The code is always kept; the label is only
# added when it is one of these. An unknown code does not change the type.
NASDAQ_REASONS = {
    "T1": "News Pending",
    "T2": "News Released",
    "T3": "News and Resumption Times",
    "T5": "Single Stock Trading Pause",
    "T6": "Extraordinary Market Activity",
    "T8": "ETF",
    "T12": "Additional Information Requested by NASDAQ",
    "H4": "Non-compliance",
    "H9": "Not current",
    "H10": "SEC Trading Suspension",
    "H11": "Regulatory Concern",
    "LUDP": "Volatility Trading Pause",
    "LUDS": "Volatility Trading Pause - Straddle Condition",
    "MWC1": "Market Wide Circuit Breaker Halt - Level 1",
    "MWC2": "Market Wide Circuit Breaker Halt - Level 2",
    "MWC3": "Market Wide Circuit Breaker Halt - Level 3",
    "M": "Volatility Trading Pause",
    "D": "Security Deletion",
}


class HaltFeedError(RuntimeError):
    """The feed was fetched but its contents could not be read as halt notices."""


class NasdaqHaltSource:
    name = "nasdaq_halts"

    def __init__(self, *, feed_text: str | None = None, fetcher=None,
                 user_agent: str = DEFAULT_USER_AGENT, url: str = NASDAQ_HALT_URL):
        self.feed_text = feed_text
        self.fetcher = fetcher
        self.user_agent = user_agent
        self.url = url

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        try:
            text = self._load()
            notices, observed_raw, observed = parse_nasdaq_feed(text)
        except (HaltFeedError, OSError, ET.ParseError) as exc:
            return SourceBatch([], [SourceReport(
                self.name, "error", f"{type(exc).__name__}: {exc}", None, 0)], [], [])
        return _notices_to_batch(
            self.name, self.url, notices, tickers, observed_raw, observed,
            start=start, end=end, now=now, reason_labels=NASDAQ_REASONS)

    def _load(self) -> str:
        if self.feed_text is not None:
            return self.feed_text
        if self.fetcher is not None:
            return _as_text(self.fetcher(self.url))
        return _as_text(http_get(self.url, user_agent=self.user_agent))


class NyseHaltSource:
    name = "nyse_halts"

    def __init__(self, *, feed_text: str | None = None, fetcher=None,
                 user_agent: str = DEFAULT_USER_AGENT, url: str = NYSE_HALT_URL):
        self.feed_text = feed_text
        self.fetcher = fetcher
        self.user_agent = user_agent
        self.url = url

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        try:
            text = self._load()
            notices, observed_raw, observed = parse_nyse_feed(text)
        except (HaltFeedError, OSError, json.JSONDecodeError) as exc:
            return SourceBatch([], [SourceReport(
                self.name, "error", f"{type(exc).__name__}: {exc}", None, 0)], [], [])
        return _notices_to_batch(
            self.name, self.url, notices, tickers, observed_raw, observed,
            start=start, end=end, now=now, reason_labels={})

    def _load(self) -> str:
        if self.feed_text is not None:
            return self.feed_text
        if self.fetcher is not None:
            return _as_text(self.fetcher(self.url))
        return _as_text(http_get(self.url, user_agent=self.user_agent))


def http_get(url: str, *, user_agent: str, timeout: float = 30.0) -> bytes:
    """One GET. Failures raise ``OSError`` so the source can report them."""
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "application/xml, application/json, text/xml, */*",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise OSError(f"HTTP {exc.code} for {url}") from exc
    except OSError:
        raise
    except Exception as exc:
        raise OSError(f"request failed for {url}: {exc}") from exc


def parse_nasdaq_feed(text: str) -> tuple[list[dict], str, datetime | None]:
    """Parse the Nasdaq Trader trade-halts RSS.

    Returns notices, the channel pubDate raw string, and that instant in UTC
    when it parses. An item's own pubDate is midnight Eastern for the halt
    date, not the halt clock, so it is not used as the event time.
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise HaltFeedError(f"Nasdaq halt feed was not XML: {exc}") from exc
    channel = root.find("channel")
    if channel is None:
        raise HaltFeedError("Nasdaq halt feed has no channel")
    observed_raw = (channel.findtext("pubDate") or "").strip()
    observed = _rfc2822(observed_raw)
    items = channel.findall("item")
    notices: list[dict] = []
    symbols = 0
    for item in items:
        labeled = _labeled_fields(item.findtext("description") or "")
        symbol = _ndaq(item, "IssueSymbol") or labeled.get("issue symbol", "")
        if not symbol:
            title = (item.findtext("title") or "").strip()
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,9}", title):
                symbol = title
        if not symbol:
            continue
        symbols += 1
        halt_date = _ndaq(item, "HaltDate") or labeled.get("halt date", "")
        halt_time = _ndaq(item, "HaltTime") or labeled.get("halt time", "")
        notice = {
            "symbol": symbol.upper(),
            "name": _ndaq(item, "IssueName"),
            "market": _ndaq(item, "Market") or "NASDAQ",
            "reason": _ndaq(item, "ReasonCode") or labeled.get("reason code", ""),
            "halt_date": halt_date,
            "halt_time": halt_time,
            "resumption_date": (_ndaq(item, "ResumptionDate")
                                or labeled.get("resumption date", "")),
            "resumption_time": (_ndaq(item, "ResumptionTradeTime")
                                or labeled.get("resumption trade time", "")),
        }
        notices.append(notice)
    if items and symbols == 0:
        raise HaltFeedError("Nasdaq halt feed items had no issue symbol")
    return notices, observed_raw, observed


def parse_nyse_feed(text: str) -> tuple[list[dict], str, datetime | None]:
    """Parse ``/api/trade-halts/current``.

    ``formatedHaltDate`` / ``formatedHaltTime`` are the exchange's spelling.
    ``lastUpdatedTime`` has no zone; it matched US Eastern when checked
    against the response clock, so it is read as America/New_York.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HaltFeedError(f"NYSE halt feed was not JSON: {exc}") from exc
    if not isinstance(data, dict) or "results" not in data:
        raise HaltFeedError("NYSE halt payload missing results")
    results = data.get("results") or {}
    if not isinstance(results, dict) or not isinstance(results.get("tradeHalts"), list):
        raise HaltFeedError("NYSE halt payload missing results.tradeHalts")
    observed_raw = str(results.get("lastUpdatedTime") or "").strip()
    observed = _exchange_local(observed_raw) if observed_raw else None
    notices = []
    symbols = 0
    for row in results["tradeHalts"]:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        symbols += 1
        notices.append({
            "symbol": symbol,
            "name": str(row.get("issuerName") or "").strip(),
            "market": str(row.get("sourceExchange") or "NYSE").strip(),
            "reason": str(row.get("reason") or "").strip(),
            "halt_date": str(row.get("formatedHaltDate") or "").strip(),
            "halt_time": str(row.get("formatedHaltTime") or "").strip(),
            "resumption_date": str(row.get("formatedResumptionDate") or "").strip(),
            "resumption_time": str(row.get("formatedResumptionTime") or "").strip(),
        })
    if results["tradeHalts"] and symbols == 0:
        raise HaltFeedError("NYSE halt rows had no symbol")
    return notices, observed_raw, observed


def _notices_to_batch(source: str, url: str, notices: list[dict],
                      tickers: list[str], observed_raw: str,
                      observed: datetime | None, *, start: datetime,
                      end: datetime, now: datetime,
                      reason_labels: dict[str, str]) -> SourceBatch:
    wanted = {t.upper() for t in tickers}
    catalysts: list[Catalyst] = []
    rejections: list[Rejection] = []
    matched = 0
    observed_iso = iso_z(observed) if observed is not None else None
    for notice in notices:
        if notice["symbol"] not in wanted:
            continue
        matched += 1
        label = reason_labels.get(notice["reason"].upper(), "")
        evidence = _evidence(notice, label, observed_raw)
        title = f"{notice['symbol']} {notice['market']} {notice['reason']}".strip()
        halt = _clock_catalyst(
            source, url, notice, "halt", notice["halt_date"], notice["halt_time"],
            evidence, title, observed_iso, observed_raw, start, end, now, rejections)
        if halt is not None:
            catalysts.append(halt)
        if notice["resumption_date"] and notice["resumption_time"]:
            resume = _clock_catalyst(
                source, url, notice, "resumption", notice["resumption_date"],
                notice["resumption_time"], evidence, title, observed_iso,
                observed_raw, start, end, now, rejections)
            if resume is not None:
                catalysts.append(resume)
    if catalysts:
        status, message = "ok", (
            f"{len(notices)} notice(s), {len(catalysts)} matched {sorted(wanted)}")
    elif matched:
        status, message = "empty", (
            f"{matched} notice(s) for the requested tickers were rejected or "
            "outside the window")
    else:
        status, message = "empty", (
            f"{len(notices)} notice(s) in the feed, none for {sorted(wanted)}")
    return SourceBatch(
        catalysts, [SourceReport(source, status, message, None, len(catalysts))],
        rejections, [])


def _clock_catalyst(source, url, notice, type_, date_text, time_text, evidence,
                    title, observed_iso, observed_raw, start, end, now,
                    rejections) -> Catalyst | None:
    local = _combine(date_text, time_text)
    raw = f"{date_text} {time_text}".strip()
    if local is None:
        rejections.append(Rejection(
            source, notice["symbol"], "missing_halt_timestamp",
            f"type={type_} symbol={notice['symbol']} clock={raw or '-'} "
            f"reason={notice['reason'] or '-'}"))
        return None
    checked = check_timestamp(
        local, raw=raw, now=now, quality="exchange", earliest=NEWS_EARLIEST)
    if checked.rejected or checked.utc is None:
        rejections.append(Rejection(
            source, notice["symbol"], checked.reason or "rejected",
            f"type={type_} symbol={notice['symbol']} clock={raw} "
            f"reason={notice['reason'] or '-'}"))
        return None
    if checked.utc < start or checked.utc > end:
        return None
    when = iso_z(checked.utc)
    return Catalyst(
        type=type_,
        ticker=notice["symbol"],
        status="confirmed",
        event_time=when,
        event_time_raw=f"{raw} America/New_York",
        timestamp_quality=checked.quality,
        source=source,
        source_url=url,
        evidence=evidence,
        dedupe_key=f"{notice['symbol']}|{type_}|{when}|{source}",
        family=type_,
        title=title,
        rule=f"halt_feed:{type_}",
        observed_time=observed_iso,
        observed_time_raw=observed_raw or None,
        timestamp_flags=checked.flags,
    )


def _evidence(notice: dict, label: str, observed_raw: str) -> str:
    reason = notice["reason"] or "-"
    if label:
        reason = f"{reason} ({label})"
    return (
        f"symbol={notice['symbol']} name={notice['name'] or '-'} "
        f"market={notice['market'] or '-'} reason={reason} "
        f"halt_date={notice['halt_date'] or '-'} halt_time={notice['halt_time'] or '-'} "
        f"resumption_date={notice['resumption_date'] or '-'} "
        f"resumption_time={notice['resumption_time'] or '-'} "
        f"halt_time_zone=America/New_York feed_updated={observed_raw or '-'}"
    )


def _combine(date_text: str, time_text: str) -> datetime | None:
    day = _parse_date(date_text)
    clock = _parse_clock(time_text)
    if day is None or clock is None:
        return None
    hour, minute, second, micro = clock
    return datetime(day.year, day.month, day.day, hour, minute, second, micro, tzinfo=_ET)


def _parse_date(text: str) -> datetime | None:
    text = (text or "").strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_clock(text: str) -> tuple[int, int, int, int] | None:
    text = (text or "").strip()
    for fmt in ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.hour, parsed.minute, parsed.second, parsed.microsecond
    return None


def _exchange_local(text: str) -> datetime | None:
    text = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            naive = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return naive.replace(tzinfo=_ET)
    return _rfc2822(text)


def _rfc2822(text: str) -> datetime | None:
    """Channel pubDate. This is feed metadata, so it is not run through the
    future-timestamp rejection applied to event clocks."""
    from email.utils import parsedate_to_datetime
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=_ET)
    return parsed


def _ndaq(item: ET.Element, tag: str) -> str:
    node = item.find(f"ndaq:{tag}", _NS)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _labeled_fields(text: str) -> dict[str, str]:
    found = {}
    for match in re.finditer(
            r"(Halt Date|Halt Time|Issue Symbol|Reason Code|"
            r"Resumption Date|Resumption Trade Time)\s*[:=]\s*([^\s<|,]+)",
            text or "", re.I):
        found[match.group(1).lower()] = match.group(2).strip()
    return found


def _as_text(payload) -> str:
    if isinstance(payload, bytes):
        return payload.decode("utf-8", errors="replace")
    return str(payload)
