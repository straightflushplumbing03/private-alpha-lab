"""Yahoo headline source via an injectable ``yfinance``-shaped module.

Headlines are a secondary source. A wire (Business Wire, PR Newswire,
GlobeNewswire, Accesswire, Newsfile, Cision) with no hedge is ``confirmed``.
Hedge language is ``speculation`` even on a wire. Anything else is
``unverified``. A headline that matches no catalyst rule is not emitted.
"""
from __future__ import annotations

from datetime import datetime

from pal.catalyst.classify import (
    classify_headline,
    is_company_release,
    speculation_reason,
)
from pal.catalyst.model import Catalyst, Rejection, SourceBatch, SourceReport
from pal.catalyst.timestamps import NEWS_EARLIEST, check_timestamp, iso_z

_SOURCE = "yfinance_news"


class YFinanceNewsSource:
    name = _SOURCE

    def __init__(self, yf=None):
        self._yf = yf

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        try:
            module = self._module()
        except RuntimeError as exc:
            return SourceBatch(
                [], [SourceReport(self.name, "error", str(exc), None, 0)], [], [])
        catalysts: list[Catalyst] = []
        reports: list[SourceReport] = []
        rejections: list[Rejection] = []
        for ticker in tickers:
            try:
                payload = module.Ticker(ticker).news
            except Exception as exc:
                reports.append(SourceReport(
                    self.name, "error", f"{type(exc).__name__}: {exc}", ticker, 0))
                continue
            if payload is None:
                payload = []
            if not isinstance(payload, list):
                reports.append(SourceReport(
                    self.name, "error",
                    "yfinance news payload was not a list; not interpreting it",
                    ticker, 0))
                continue
            emitted, rejs = self._items(
                ticker, payload, start=start, end=end, now=now)
            catalysts.extend(emitted)
            rejections.extend(rejs)
            if emitted:
                reports.append(SourceReport(
                    self.name, "ok",
                    f"{len(emitted)} catalyst headline(s) from {len(payload)} item(s)",
                    ticker, len(emitted)))
            elif payload:
                reports.append(SourceReport(
                    self.name, "empty",
                    f"{len(payload)} headline(s), none matched a catalyst rule",
                    ticker, 0))
            else:
                reports.append(SourceReport(
                    self.name, "empty", "no headlines returned", ticker, 0))
        return SourceBatch(catalysts, reports, rejections, [])

    def _module(self):
        if self._yf is not None:
            return self._yf
        try:
            import yfinance as yf
        except ImportError as exc:
            raise RuntimeError(
                "yfinance is not installed; headline source returned nothing"
            ) from exc
        self._yf = yf
        return yf

    def _items(self, ticker: str, payload: list, *, start: datetime,
               end: datetime, now: datetime):
        catalysts: list[Catalyst] = []
        rejections: list[Rejection] = []
        for item in payload:
            record = _extract(item)
            if record is None:
                rejections.append(Rejection(
                    self.name, ticker, "unreadable_item", "headline item was not an object"))
                continue
            missing = [name for name in ("title", "url", "published")
                       if record.get(name) in (None, "")]
            if missing:
                rejections.append(Rejection(
                    self.name, ticker, "missing_" + "_".join(missing),
                    f"title={record.get('title') or '-'} url={record.get('url') or '-'} "
                    f"published={record.get('published') or '-'}"))
                continue
            checked = check_timestamp(
                record["published"], raw=str(record["published"]), now=now,
                quality="published", earliest=NEWS_EARLIEST)
            if checked.rejected or checked.utc is None:
                rejections.append(Rejection(
                    self.name, ticker, checked.reason or "rejected",
                    f"title={record['title']} published={record['published']} "
                    f"url={record['url']}"))
                continue
            if checked.utc < start or checked.utc > end:
                continue
            detections = classify_headline(record["title"], record["summary"])
            if not detections:
                continue
            text = record["title"] if not record["summary"] else (
                f"{record['title']}\n{record['summary']}")
            hedge = speculation_reason(text)
            if hedge:
                status = "speculation"
            elif is_company_release(record["publisher"]):
                status = "confirmed"
            else:
                status = "unverified"
            evidence = text if len(text) <= 500 else text[:500] + " [truncated]"
            evidence = f"publisher={record['publisher'] or '-'}\n{evidence}"
            when = iso_z(checked.utc)
            for detection in detections:
                catalysts.append(Catalyst(
                    type=detection.type,
                    ticker=ticker,
                    status=status,
                    event_time=when,
                    event_time_raw=str(record["published"]),
                    timestamp_quality=checked.quality,
                    source=self.name,
                    source_url=record["url"],
                    evidence=evidence,
                    dedupe_key=(f"{ticker}|{detection.family}|{when[:10]}|"
                                f"{record['url']}|{detection.type}"),
                    family=detection.family,
                    title=record["title"],
                    rule=detection.rule,
                    observed_time=when,
                    observed_time_raw=str(record["published"]),
                    timestamp_flags=checked.flags,
                ))
        return catalysts, rejections


def _extract(item) -> dict | None:
    """Read the current yfinance ``content`` shape and the older flat shape."""
    if not isinstance(item, dict):
        return None
    content = item.get("content")
    if isinstance(content, dict):
        url = ""
        for key in ("canonicalUrl", "clickThroughUrl", "previewUrl"):
            slot = content.get(key)
            if isinstance(slot, dict) and slot.get("url"):
                url = str(slot["url"])
                break
            if isinstance(slot, str) and slot.strip():
                url = slot.strip()
                break
        provider = content.get("provider")
        publisher = provider.get("displayName") if isinstance(provider, dict) else ""
        published = content.get("pubDate") or content.get("displayTime") or ""
        return {
            "title": (content.get("title") or "").strip(),
            "summary": (content.get("summary") or content.get("description") or "").strip(),
            "published": published,
            "url": url.strip(),
            "publisher": (publisher or "").strip(),
        }
    published = item.get("providerPublishTime")
    if published is None:
        published = item.get("published") or ""
    return {
        "title": (item.get("title") or "").strip(),
        "summary": (item.get("summary") or "").strip(),
        "published": published,
        "url": (item.get("link") or item.get("url") or "").strip(),
        "publisher": (item.get("publisher") or "").strip(),
    }
