"""Alpaca news (Benzinga headlines) as a catalyst source.

Included by ``build_default_sources`` only when the Alpaca market-data keys
are set. Tests inject items and do not call the network.
"""
from __future__ import annotations

from datetime import datetime

from pal.catalyst.classify import classify_headline, is_company_release, speculation_reason
from pal.catalyst.model import Catalyst, Rejection, SourceBatch, SourceReport
from pal.catalyst.timestamps import NEWS_EARLIEST, check_timestamp, iso_z

_SOURCE = "alpaca_news"


class AlpacaNewsSource:
    name = _SOURCE

    def __init__(self, items_by_symbol: dict[str, list[dict]] | None = None,
                 client=None):
        self._items = items_by_symbol
        self._client = client

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        from pal.data.alpaca_adapter import configured
        if self._items is None and self._client is None and not configured():
            return SourceBatch([], [SourceReport(
                self.name, "empty",
                "Alpaca news is off (ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY unset)",
                None, 0)], [], [])
        catalysts: list[Catalyst] = []
        reports: list[SourceReport] = []
        rejections: list[Rejection] = []
        try:
            payload = self._load(tickers, start=start, end=end)
        except Exception as exc:
            return SourceBatch([], [SourceReport(
                self.name, "error", f"{type(exc).__name__}: {exc}", None, 0)], [], [])
        for ticker in tickers:
            items = payload.get(ticker, [])
            emitted, rejs = _headlines(
                self.name, ticker, items, start=start, end=end, now=now)
            catalysts.extend(emitted)
            rejections.extend(rejs)
            reports.append(_report(self.name, ticker, items, emitted))
        return SourceBatch(catalysts, reports, rejections, [])

    def _load(self, tickers, *, start, end) -> dict[str, list[dict]]:
        if self._items is not None:
            return {k.upper(): v for k, v in self._items.items()}
        client = self._client
        if client is None:
            from pal.data.alpaca_adapter import AlpacaIexAdapter
            client = AlpacaIexAdapter()
        rows = client.news(
            tickers, start=start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            end=end.strftime("%Y-%m-%dT%H:%M:%SZ"))
        grouped: dict[str, list[dict]] = {t: [] for t in tickers}
        for row in rows:
            symbols = [str(s).upper() for s in (row.get("symbols") or [])]
            for symbol in symbols:
                if symbol in grouped:
                    grouped[symbol].append(row)
        return grouped


def _report(name: str, ticker: str, items: list, emitted: list) -> SourceReport:
    if emitted:
        return SourceReport(name, "ok", f"{len(emitted)} catalyst headline(s)",
                            ticker, len(emitted))
    if items:
        return SourceReport(name, "empty",
                            f"{len(items)} headline(s), none matched a catalyst rule",
                            ticker, 0)
    return SourceReport(name, "empty", "no headlines returned", ticker, 0)


def _headlines(source: str, ticker: str, items: list, *, start, end, now,
               published_key: str = "created_at"):
    catalysts: list[Catalyst] = []
    rejections: list[Rejection] = []
    for item in items:
        if not isinstance(item, dict):
            rejections.append(Rejection(source, ticker, "unreadable_item", "not an object"))
            continue
        title = (item.get("headline") or item.get("title") or "").strip()
        summary = (item.get("summary") or "").strip()
        url = (item.get("url") or "").strip()
        published = item.get(published_key)
        if published is None:
            published = item.get("created_at") or item.get("datetime") or ""
        publisher = (item.get("source") or item.get("author") or "").strip()
        if not title or not url or published in ("", None):
            rejections.append(Rejection(
                source, ticker, "missing_fields",
                f"title={title or '-'} url={url or '-'} published={published or '-'}"))
            continue
        checked = check_timestamp(
            published, raw=str(published), now=now, quality="published",
            earliest=NEWS_EARLIEST)
        if checked.rejected or checked.utc is None:
            rejections.append(Rejection(
                source, ticker, checked.reason or "rejected",
                f"title={title} published={published}"))
            continue
        if checked.utc < start or checked.utc > end:
            continue
        detections = classify_headline(title, summary)
        if not detections:
            continue
        text = title if not summary else f"{title}\n{summary}"
        hedge = speculation_reason(text)
        if hedge:
            status = "speculation"
        elif is_company_release(publisher):
            status = "confirmed"
        else:
            status = "unverified"
        evidence = text if len(text) <= 500 else text[:500] + " [truncated]"
        evidence = f"publisher={publisher or '-'}\n{evidence}"
        when = iso_z(checked.utc)
        for detection in detections:
            catalysts.append(Catalyst(
                type=detection.type, ticker=ticker, status=status,
                event_time=when, event_time_raw=str(published),
                timestamp_quality=checked.quality, source=source, source_url=url,
                evidence=evidence,
                dedupe_key=f"{ticker}|{detection.family}|{when[:10]}|{url}|{detection.type}",
                family=detection.family, title=title, rule=detection.rule,
                observed_time=when, observed_time_raw=str(published),
                timestamp_flags=checked.flags,
            ))
    return catalysts, rejections
