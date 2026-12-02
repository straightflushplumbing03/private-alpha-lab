"""SEC EDGAR filing catalyst source.

Uses :class:`pal.data.edgar_universe.EdgarUniverseSource` for transport so the
User-Agent and the 10-request/second throttle are the ones the rest of the
platform already applies. Tests inject submissions and filing text and never
construct that client.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from pal.catalyst.classify import (
    base_form,
    classify_filing,
    needs_text,
    parse_items,
    visible_text,
)
from pal.catalyst.model import Catalyst, Rejection, SourceBatch, SourceReport
from pal.catalyst.timestamps import SEC_EARLIEST, check_timestamp, iso_z
from pal.data.edgar_universe import EdgarError

_SOURCE = "sec_edgar"
_COLUMNS = (
    "accessionNumber", "filingDate", "acceptanceDateTime", "form", "items",
    "primaryDocument", "primaryDocDescription",
)
_DEFINITIVE_ITEMS = {"2.01", "2.02", "2.03", "3.01", "3.02", "5.02"}


class FilingRow:
    def __init__(self, form: str, accession: str, acceptance_raw: str,
                 filing_date: str, items: str, primary_document: str,
                 description: str):
        self.form = form
        self.accession = accession
        self.acceptance_raw = acceptance_raw
        self.filing_date = filing_date
        self.items = items
        self.primary_document = primary_document
        self.description = description


class EdgarFilingSource:
    """Filings for one or more tickers. Offline when submissions are injected."""

    name = _SOURCE

    def __init__(self, edgar=None, *, ticker_cik: dict[str, int] | None = None,
                 submissions_by_cik: dict[int, dict] | None = None,
                 archives: dict[str, dict | BaseException] | None = None,
                 texts: dict[str, str] | None = None,
                 fetch_text: bool = True, max_text_fetches: int = 40):
        if submissions_by_cik is None and edgar is None:
            raise ValueError(
                "EdgarFilingSource needs an EdgarUniverseSource or injected "
                "submissions; it will not open a connection on its own")
        self.edgar = edgar
        self.ticker_cik = ticker_cik
        self.submissions_by_cik = submissions_by_cik
        self.archives = archives
        self.texts = texts
        self.fetch_text = fetch_text
        self.max_text_fetches = max_text_fetches
        self._cached_map: dict[str, int] | None = None
        self._text_fetches = 0
        self._cap_warned = False
        if self.ticker_cik is None and self.submissions_by_cik is not None:
            built: dict[str, int] = {}
            for cik, doc in self.submissions_by_cik.items():
                for symbol in (doc or {}).get("tickers") or []:
                    built[str(symbol).upper()] = int(cik)
            self.ticker_cik = built

    def fetch(self, tickers: list[str], *, start: datetime, end: datetime,
              now: datetime) -> SourceBatch:
        catalysts: list[Catalyst] = []
        reports: list[SourceReport] = []
        rejections: list[Rejection] = []
        warnings: list[str] = []
        try:
            mapping = self._mapping()
        except EdgarError as exc:
            return SourceBatch(
                [], [SourceReport(self.name, "error", str(exc), None, 0)], [], [])
        for ticker in tickers:
            try:
                got, report, rejs, warns = self._one(
                    ticker, mapping, start=start, end=end, now=now)
            except Exception as exc:  # a source bug must not invent filings
                report = SourceReport(
                    self.name, "error", f"{type(exc).__name__}: {exc}", ticker, 0)
                got, rejs, warns = [], [], []
            catalysts.extend(got)
            reports.append(report)
            rejections.extend(rejs)
            warnings.extend(warns)
        return SourceBatch(catalysts, reports, rejections, warnings)

    def _one(self, ticker: str, mapping: dict[str, int], *, start: datetime,
             end: datetime, now: datetime):
        cik = mapping.get(ticker.upper())
        if cik is None:
            return [], SourceReport(
                self.name, "error",
                f"no CIK for {ticker} in the EDGAR company ticker map; not guessing",
                ticker, 0), [], []
        try:
            doc = self._submissions(cik)
        except EdgarError as exc:
            return [], SourceReport(self.name, "error", str(exc), ticker, 0), [], []

        warnings: list[str] = []
        rows = filing_rows(doc)
        if not _recent_covers(rows, start):
            for meta in archive_files(doc):
                if not _overlaps(meta, start, end):
                    continue
                name = str(meta.get("name"))
                try:
                    extra = self._archive(name)
                except EdgarError as exc:
                    warnings.append(
                        f"{ticker}: older submissions file {name} failed: {exc}")
                    continue
                rows.extend(filing_rows(extra))

        catalysts: list[Catalyst] = []
        rejections: list[Rejection] = []
        for row in rows:
            if not row.accession:
                rejections.append(Rejection(
                    self.name, ticker, "missing_accession",
                    f"form={row.form or '-'} filingDate={row.filing_date or '-'}"))
                continue
            checked = check_timestamp(
                row.acceptance_raw, raw=row.acceptance_raw, now=now,
                quality="acceptance", earliest=SEC_EARLIEST)
            if checked.rejected or checked.utc is None:
                rejections.append(Rejection(
                    self.name, ticker, checked.reason or "rejected",
                    f"accession={row.accession} form={row.form} "
                    f"acceptanceDateTime={row.acceptance_raw or '-'} "
                    f"filingDate={row.filing_date or '-'}"))
                continue
            if checked.utc < start or checked.utc > end:
                continue
            text = self._text_for(cik, ticker, row, warnings)
            detections = classify_filing(row.form, row.items, text)
            if not detections:
                if _base_is_8k(row.form) and not (
                        set(parse_items(row.items)) & _DEFINITIVE_ITEMS):
                    rejections.append(Rejection(
                        self.name, ticker, "insufficient_evidence",
                        f"accession={row.accession} form={row.form} "
                        f"items={row.items or '-'} "
                        "no form, item, or phrase supported a catalyst type"))
                continue
            for detection in detections:
                catalysts.append(self._catalyst(
                    ticker, cik, row, detection, checked))
        if catalysts:
            message = f"{len(catalysts)} catalyst(s) from CIK {cik}"
            status = "ok"
        else:
            message = f"no catalyst filings for CIK {cik} in the window"
            status = "empty"
        if warnings:
            message = message + "; " + "; ".join(warnings)
        return catalysts, SourceReport(
            self.name, status, message, ticker, len(catalysts)), rejections, warnings

    def _catalyst(self, ticker, cik, row: FilingRow, detection, checked) -> Catalyst:
        url = filing_url(cik, row.accession, row.primary_document)
        header = (
            f"accession={row.accession} form={row.form or '-'} "
            f"items={row.items or '-'} acceptanceDateTime={row.acceptance_raw}"
        )
        evidence = header if detection.evidence in header else (
            f"{header}\n{detection.evidence}")
        when = iso_z(checked.utc)
        title = row.description or f"{row.form} {detection.type}"
        return Catalyst(
            type=detection.type,
            ticker=ticker,
            status="confirmed",
            event_time=when,
            event_time_raw=row.acceptance_raw,
            timestamp_quality=checked.quality,
            source=self.name,
            source_url=url,
            evidence=evidence,
            dedupe_key=(f"{ticker}|{detection.family}|{when[:10]}|"
                        f"{row.accession}|{detection.type}"),
            family=detection.family,
            title=title,
            rule=detection.rule,
            timestamp_flags=checked.flags,
            accession=row.accession,
            cik=int(cik),
            form=row.form or None,
            items=parse_items(row.items),
            details=detection.details,
        )

    def _text_for(self, cik: int, ticker: str, row: FilingRow,
                  warnings: list[str]) -> str | None:
        if not needs_text(row.form):
            return None
        if self.texts is not None:
            raw = self.texts.get(row.accession)
            if raw is None:
                warnings.append(f"{ticker} {row.accession}: no filing text available")
                return None
            return raw if base_form(row.form) == "4" else visible_text(raw)
        if not self.fetch_text or self.edgar is None:
            if not self._cap_warned:
                warnings.append(
                    "filing text was not loaded; subtypes fall back to form and item codes")
                self._cap_warned = True
            return None
        if not row.primary_document:
            warnings.append(
                f"{ticker} {row.accession}: submissions row has no primary document")
            return None
        if self._text_fetches >= self.max_text_fetches:
            if not self._cap_warned:
                warnings.append(
                    f"stopped fetching filing text after {self.max_text_fetches} "
                    "documents; remaining filings are classified from form and items")
                self._cap_warned = True
            return None
        url = filing_url(cik, row.accession, row.primary_document)
        cache = re.sub(r"[^A-Za-z0-9._-]", "_",
                       f"{row.accession}_{row.primary_document}")
        self._text_fetches += 1
        try:
            blob = self.edgar.fetch_bytes(url, cache_name=cache)
        except EdgarError as exc:
            warnings.append(
                f"{ticker} {row.accession}: filing text unavailable: {exc}")
            return None
        decoded = blob.decode("utf-8", errors="replace")
        return decoded if base_form(row.form) == "4" else visible_text(decoded)

    def _mapping(self) -> dict[str, int]:
        if self.ticker_cik is not None:
            return {str(k).upper(): int(v) for k, v in self.ticker_cik.items()}
        if self._cached_map is not None:
            return self._cached_map
        if self.edgar is None:
            raise EdgarError("no EDGAR ticker map is available")
        rows = self.edgar.company_tickers()
        out: dict[str, int] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("ticker") or "").upper()
            cik = row.get("cik_str", row.get("cik"))
            if symbol and cik not in (None, ""):
                out[symbol] = int(cik)
        self._cached_map = out
        return out

    def _submissions(self, cik: int) -> dict:
        if self.submissions_by_cik is not None:
            doc = self.submissions_by_cik.get(int(cik))
            if doc is None:
                raise EdgarError(f"no submissions for CIK {cik}")
            return doc
        if self.edgar is None:
            raise EdgarError(f"no submissions for CIK {cik}")
        return self.edgar.submissions(int(cik))

    def _archive(self, name: str) -> dict:
        if self.archives is not None:
            if name not in self.archives:
                raise EdgarError(f"submissions file {name} was not available")
            payload = self.archives[name]
            if isinstance(payload, BaseException):
                raise payload
            return payload
        if self.edgar is None:
            raise EdgarError(f"submissions file {name} was not available")
        return self.edgar.fetch_json(
            f"https://data.sec.gov/submissions/{name}", cache_name=name)


def filing_url(cik: int, accession: str, primary_document: str) -> str:
    """Canonical EDGAR archive URL for the primary document, or the index."""
    folder = accession.replace("-", "")
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{folder}"
    if primary_document:
        return f"{base}/{primary_document}"
    return f"{base}/{accession}-index.html"


def recent_block(doc: dict) -> dict:
    if not isinstance(doc, dict):
        return {}
    filings = doc.get("filings")
    if isinstance(filings, dict) and isinstance(filings.get("recent"), dict):
        return filings["recent"]
    if isinstance(doc.get("accessionNumber"), list):
        return doc
    return {}


def filing_rows(doc: dict) -> list[FilingRow]:
    block = recent_block(doc)
    if not block:
        return []
    width = 0
    for name in _COLUMNS:
        values = block.get(name)
        if isinstance(values, list):
            width = max(width, len(values))
    rows: list[FilingRow] = []
    for index in range(width):
        def cell(name: str, index: int = index) -> str:
            values = block.get(name) or []
            if not isinstance(values, list) or index >= len(values) or values[index] is None:
                return ""
            return str(values[index]).strip()

        rows.append(FilingRow(
            form=cell("form"),
            accession=cell("accessionNumber"),
            acceptance_raw=cell("acceptanceDateTime"),
            filing_date=cell("filingDate"),
            items=cell("items"),
            primary_document=cell("primaryDocument"),
            description=cell("primaryDocDescription"),
        ))
    return rows


def archive_files(doc: dict) -> list[dict]:
    filings = doc.get("filings") if isinstance(doc, dict) else None
    if not isinstance(filings, dict):
        return []
    files = filings.get("files") or []
    return [row for row in files if isinstance(row, dict) and row.get("name")]


def _recent_covers(rows: list[FilingRow], start: datetime) -> bool:
    dates = []
    for row in rows:
        raw = (row.acceptance_raw or row.filing_date)[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            dates.append(raw)
    if not dates:
        return False
    return min(dates) <= start.astimezone(timezone.utc).date().isoformat()


def _overlaps(meta: dict, start: datetime, end: datetime) -> bool:
    frm = str(meta.get("filingFrom") or "0000-01-01")[:10]
    to = str(meta.get("filingTo") or "9999-12-31")[:10]
    start_d = start.astimezone(timezone.utc).date().isoformat()
    end_d = end.astimezone(timezone.utc).date().isoformat()
    return frm <= end_d and to >= start_d


def _base_is_8k(form: str) -> bool:
    text = " ".join((form or "").upper().split())
    if text.endswith("/A"):
        text = text[:-2].strip()
    return text == "8-K"
