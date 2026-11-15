"""Query entry point.

``get_catalysts`` fans out to the injected sources, drops anything a source
failed to timestamp, dedupes what remains, and returns the source errors
alongside the catalysts. A source that raises or returns nothing contributes
no catalysts.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from pal.catalyst.dedupe import dedupe
from pal.catalyst.edgar_source import EdgarFilingSource
from pal.catalyst.halts import NasdaqHaltSource, NyseHaltSource
from pal.catalyst.model import CatalystResult, SourceReport
from pal.catalyst.news_source import YFinanceNewsSource
from pal.catalyst.timestamps import parse_iso_z

_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def get_catalysts(tickers, *, start=None, end=None, sources=None, now=None,
                  freshness: timedelta | None = None,
                  dedupe_window: timedelta | None = None,
                  lookback_days: int = 30, user_agent: str | None = None,
                  cache_dir=None) -> CatalystResult:
    """Catalysts for ``tickers`` in ``[start, end]``.

    ``sources`` defaults to EDGAR + yfinance headlines + Nasdaq and NYSE halt
    feeds. Pass an explicit list in tests; an empty list is an error, not a
    silent empty result. Omitted ``start`` is ``now - lookback_days``. Omitted
    ``end`` is ``now``. Date-only bounds are UTC days, and the end date is
    inclusive.
    """
    symbols = normalize_tickers(tickers)
    now_utc = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    if start is None:
        start_dt = now_utc - timedelta(days=int(lookback_days))
    else:
        start_dt = parse_bound(start, is_end=False)
    end_dt = now_utc if end is None else parse_bound(end, is_end=True)
    if start_dt > end_dt:
        raise ValueError("start is after end")
    if freshness is None:
        freshness = timedelta(hours=72)
    if dedupe_window is None:
        dedupe_window = timedelta(days=5)
    if sources is None:
        from pal.config import load_settings
        sources = build_default_sources(
            load_settings(), user_agent=user_agent, cache_dir=cache_dir)
    if not sources:
        raise ValueError("at least one catalyst source is required")

    catalysts = []
    reports: list[SourceReport] = []
    rejections = []
    warnings: list[str] = []
    for source in sources:
        name = getattr(source, "name", "unknown")
        try:
            batch = source.fetch(symbols, start=start_dt, end=end_dt, now=now_utc)
        except Exception as exc:
            reports.append(SourceReport(
                name, "error", f"{type(exc).__name__}: {exc}", None, 0))
            continue
        catalysts.extend(batch.catalysts)
        if batch.reports:
            reports.extend(batch.reports)
        else:
            reports.append(SourceReport(
                name, "empty" if not batch.catalysts else "ok",
                "source returned no report", None, len(batch.catalysts)))
        rejections.extend(batch.rejections)
        warnings.extend(batch.warnings)

    kept = []
    for catalyst in catalysts:
        when = parse_iso_z(catalyst.event_time)
        if start_dt <= when <= end_dt:
            kept.append(catalyst)
    merged = dedupe(kept, now=now_utc, freshness=freshness,
                    dedupe_window=dedupe_window)
    return CatalystResult(
        tuple(merged), tuple(reports), tuple(rejections), tuple(warnings))


def build_default_sources(settings, *, user_agent: str | None = None,
                          cache_dir=None) -> list:
    """Live sources. EDGAR reuses the platform client, including its throttle."""
    from pal.data.edgar_universe import DEFAULT_USER_AGENT, EdgarUniverseSource

    ua = (user_agent or getattr(settings, "sec_user_agent", "") or "").strip()
    ua = ua or DEFAULT_USER_AGENT
    cache = cache_dir
    if cache is None:
        cache = settings.data_dir / "cache" / "edgar"
    edgar = EdgarUniverseSource(user_agent=ua, cache_dir=cache, min_interval=0.12)
    sources = [
        EdgarFilingSource(edgar=edgar),
        YFinanceNewsSource(),
        NasdaqHaltSource(user_agent=ua),
        NyseHaltSource(user_agent=ua),
    ]
    from pal.data.alpaca_adapter import configured as alpaca_on
    from pal.data.finnhub_free import configured as finnhub_on
    if alpaca_on():
        from pal.catalyst.alpaca_news import AlpacaNewsSource
        sources.append(AlpacaNewsSource())
    if finnhub_on():
        from pal.catalyst.finnhub_source import FinnhubNewsSource
        sources.append(FinnhubNewsSource())
    return sources


def normalize_tickers(tickers) -> list[str]:
    if isinstance(tickers, str):
        parts = re.split(r"[\s,]+", tickers.strip())
    else:
        parts = []
        for item in tickers:
            parts.extend(re.split(r"[\s,]+", str(item).strip()))
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        symbol = part.upper()
        if not _TICKER.match(symbol):
            raise ValueError(f"invalid ticker: {part}")
        if symbol not in seen:
            seen.add(symbol)
            out.append(symbol)
    if not out:
        raise ValueError("at least one ticker is required")
    return out


def parse_bound(value, *, is_end: bool) -> datetime:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        dt = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        if is_end:
            return dt + timedelta(days=1) - timedelta(milliseconds=1)
        return dt
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        which = "end" if is_end else "start"
        raise ValueError(f"could not parse {which} {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return value.astimezone(timezone.utc)
