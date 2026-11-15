"""Finnhub free-tier company news as a catalyst source.

Off unless ``FINNHUB_API_KEY`` is set. Tests inject headlines.
"""
from __future__ import annotations

from datetime import datetime

from pal.catalyst.alpaca_news import _headlines, _report
from pal.catalyst.model import Catalyst, Rejection, SourceBatch, SourceReport


class FinnhubNewsSource:
    name = "finnhub_news"

    def __init__(self, items_by_symbol: dict[str, list[dict]] | None = None):
        self._items = items_by_symbol

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        from pal.data.finnhub_free import configured
        if self._items is None and not configured():
            return SourceBatch([], [SourceReport(
                self.name, "empty",
                "Finnhub news is off (FINNHUB_API_KEY unset)", None, 0)], [], [])
        catalysts: list[Catalyst] = []
        reports: list[SourceReport] = []
        rejections: list[Rejection] = []
        for ticker in tickers:
            try:
                items = self._load(ticker, start=start, end=end)
            except Exception as exc:
                reports.append(SourceReport(
                    self.name, "error", f"{type(exc).__name__}: {exc}", ticker, 0))
                continue
            emitted, rejs = _headlines(
                self.name, ticker, items, start=start, end=end, now=now,
                published_key="datetime")
            catalysts.extend(emitted)
            rejections.extend(rejs)
            reports.append(_report(self.name, ticker, items, emitted))
        return SourceBatch(catalysts, reports, rejections, [])

    def _load(self, ticker: str, *, start: datetime, end: datetime) -> list[dict]:
        if self._items is not None:
            return list(self._items.get(ticker, []))
        from pal.data.finnhub_free import company_news
        return company_news(
            ticker, start=start.strftime("%Y-%m-%d"), end=end.strftime("%Y-%m-%d"))
