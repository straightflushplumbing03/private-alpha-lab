"""Point-in-time equity identity from SEC EDGAR (free, no key).

Why this exists
---------------
Survivorship bias is the most common way a backtest lies. The cheap market-data
sources available here (Yahoo via ``yfinance``) return **only currently listed
symbols** — a delisted ticker returns zero rows — so a universe built from them
is conditioned on survival and is not usable for honest historical research.

EDGAR is different. It is the US regulator's own filing system: it keeps the
record of companies that **later delisted, went bankrupt, were acquired or
renamed**, and it is free and public. This module turns EDGAR into a
point-in-time *identity and activity* universe:

* ``submissions`` per CIK gives the current name and tickers, every **former
  name with effective from/to dates**, the exchange, and the filing history.
* Filing dates bound a company's **active window**: a filer whose last filing is
  2023-04 stopped being an active filer then, regardless of whether the ticker
  still resolves on a price source today.

What this is NOT
----------------
This is a *filer identity* universe, not a licensed price-index membership list
(e.g. the historical Russell 3000 constituents). It is derived from SEC filing
records and is honestly labelled as such. It does not fabricate price coverage
for delisted names: EDGAR tells you the company existed and when, but it does not
give OHLCV, and this platform will not invent any.

SEC fair-access rules apply: send a descriptive ``User-Agent`` and stay at or
below 10 requests/second. Responses are cached on disk when a cache directory is
given, so a rebuild does not re-hit the API.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

_TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
_TICKER_EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
_FULL_INDEX_URL = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{q}/company.idx"

_LICENSE = (
    "SEC EDGAR — US government public filings. Free and public; no key. "
    "Fair-access rules apply (descriptive User-Agent, <=10 requests/second). "
    "This is filer identity/activity data, not licensed index membership and "
    "not price data."
)

# SEC fair-access requires a descriptive User-Agent with a contact email whose
# domain is well-formed. sec.gov returns HTTP 403 for a syntactically invalid
# address (e.g. one without a real TLD), so this must stay a valid address.
# Override it with your own contact when running at scale.
DEFAULT_USER_AGENT = "PrivateAlphaLab research contact@example.com"


class EdgarError(RuntimeError):
    """Raised when EDGAR cannot be read. Never swallowed into a fake result."""


@dataclass
class EdgarEntity:
    """One SEC filer: identity plus the window in which it was an active filer."""

    cik: int
    name: str
    ticker: str | None
    exchange: str | None
    former_names: list[dict] = field(default_factory=list)
    # first_filing/last_filing come from EDGAR's "recent" filing window, which is
    # capped (~1000 filings). For prolific filers the true first filing is
    # earlier than reported, so effective_from is a conservative lower bound and
    # effective_to is exact. The platform prefers understating coverage to
    # overstating it.
    first_filing: str | None = None
    last_filing: str | None = None
    filing_count: int = 0

    @property
    def is_current(self) -> bool:
        """A filer is treated as current when EDGAR still lists a live ticker."""
        return bool(self.ticker)

    @property
    def is_inactive(self) -> bool:
        """No current ticker: delisted, acquired, bankrupt or renamed away."""
        return not self.ticker

    def status_reason(self) -> str:
        if self.is_current:
            return "sec_filer_active"
        if self.last_filing:
            return "sec_filer_inactive"
        return "sec_filer_no_ticker"

    def to_universe_row(self) -> dict:
        """Convert to a ``universe_membership`` row (point-in-time).

        ``effective_to`` is the last filing date for an inactive filer, so the
        symbol drops out of ``as_of`` after the company stopped being an active
        filer. A current filer has no end date.
        """
        symbol = self.ticker or f"CIK{self.cik:010d}"
        return {
            "symbol": symbol,
            "effective_from": self.first_filing or "",
            "effective_to": None if self.is_current else self.last_filing,
            "reason": self.status_reason(),
            "source": "sec_edgar",
            "cik": self.cik,
            "exchange": self.exchange,
            "entity_name": self.name,
            "security_type": "equity",
        }


class EdgarUniverseSource:
    """Read SEC EDGAR company identity and filing activity."""

    name = "sec_edgar"

    def __init__(self, *, user_agent: str = DEFAULT_USER_AGENT,
                 cache_dir: str | Path | None = None,
                 min_interval: float = 0.12, timeout: float = 30.0):
        self.user_agent = user_agent
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.min_interval = min_interval
        self.timeout = timeout
        self._last_request = 0.0
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # -- transport -------------------------------------------------------
    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str, cache_name: str | None = None) -> bytes:
        if self.cache_dir and cache_name:
            cached = self.cache_dir / cache_name
            if cached.exists():
                return cached.read_bytes()
        self._throttle()
        req = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Host": url.split("/")[2],
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:  # pragma: no cover - network dependent
            raise EdgarError(f"EDGAR HTTP {exc.code} for {url}") from exc
        except Exception as exc:  # pragma: no cover - network dependent
            raise EdgarError(f"EDGAR request failed for {url}: {exc}") from exc
        if self.cache_dir and cache_name:
            (self.cache_dir / cache_name).write_bytes(raw)
        return raw

    def _get_json(self, url: str, cache_name: str | None = None) -> dict:
        raw = self._get(url, cache_name)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:  # pragma: no cover - network dependent
            raise EdgarError(f"EDGAR returned non-JSON for {url}") from exc

    def fetch_bytes(self, url: str, cache_name: str | None = None) -> bytes:
        """GET any EDGAR URL with this source's User-Agent and rate limit.

        Other readers (catalyst detection included) must use this instead of
        opening a second HTTP client, so the fair-access throttle stays in one
        place. Failures raise :class:`EdgarError` and never become empty data.
        """
        return self._get(url, cache_name)

    def fetch_json(self, url: str, cache_name: str | None = None) -> dict:
        """GET a JSON document. A non-JSON body is an error, not an empty dict."""
        raw = self.fetch_bytes(url, cache_name)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise EdgarError(f"EDGAR returned non-JSON for {url}") from exc
        if not isinstance(data, dict):
            raise EdgarError(f"EDGAR JSON for {url} was not an object")
        return data

    # -- public API ------------------------------------------------------
    def company_tickers(self, *, use_cache: bool = True) -> list[dict]:
        """Every ticker EDGAR currently maps to a CIK (currently listed names)."""
        data = self._get_json(_TICKER_MAP_URL,
                              "company_tickers.json" if use_cache else None)
        return list(data.values())

    def ticker_exchange_map(self, *, use_cache: bool = True) -> list[dict]:
        """Current ticker -> CIK -> exchange, as a list of dicts.

        EDGAR publishes this as a columnar ``{"fields": [...], "data": [[...]]}``
        document. This is a *current* snapshot only: it is a defensible source
        for "which company owns this ticker today", not for historical
        membership. The security master records the snapshot date so the
        limitation is explicit.
        """
        data = self._get_json(
            _TICKER_EXCHANGE_URL,
            "company_tickers_exchange.json" if use_cache else None)
        fields = data.get("fields") or ["cik", "name", "ticker", "exchange"]
        out = []
        for row in data.get("data") or []:
            rec = dict(zip(fields, row))
            if rec.get("ticker") and rec.get("cik"):
                out.append({"cik": int(rec["cik"]),
                            "name": rec.get("name"),
                            "ticker": str(rec["ticker"]).upper(),
                            "exchange": rec.get("exchange")})
        return out

    def submissions(self, cik: int, *, use_cache: bool = True) -> dict:
        return self._get_json(
            _SUBMISSIONS_URL.format(cik=cik),
            f"submissions_{cik:010d}.json" if use_cache else None)

    def entity(self, cik: int, *, use_cache: bool = True) -> EdgarEntity:
        """Build an :class:`EdgarEntity` from a CIK's submissions record."""
        d = self.submissions(cik, use_cache=use_cache)
        tickers = d.get("tickers") or []
        exchanges = d.get("exchanges") or []
        filings = d.get("filings", {}).get("recent", {}) or {}
        dates = sorted(x for x in (filings.get("filingDate") or []) if x)
        former = [
            {"name": f.get("name"), "from": f.get("from"), "to": f.get("to")}
            for f in (d.get("formerNames") or [])
        ]
        return EdgarEntity(
            cik=int(d.get("cik") or cik),
            name=d.get("name") or "",
            ticker=tickers[0] if tickers else None,
            exchange=exchanges[0] if exchanges else None,
            former_names=former,
            first_filing=dates[0] if dates else None,
            last_filing=dates[-1] if dates else None,
            filing_count=len(dates),
        )

    def entities(self, ciks: list[int], *, use_cache: bool = True,
                 progress: bool = False) -> list[EdgarEntity]:
        out: list[EdgarEntity] = []
        for i, cik in enumerate(ciks, 1):
            out.append(self.entity(cik, use_cache=use_cache))
            if progress and i % 25 == 0:
                print(f"  edgar: {i}/{len(ciks)} entities", flush=True)
        return out

    def membership_rows(self, entities: list[EdgarEntity]) -> list[dict]:
        rows = []
        for e in entities:
            row = e.to_universe_row()
            if not row["effective_from"]:
                # No filing date means no defensible start; skip rather than
                # invent one. Callers can supply the raw entity directly.
                continue
            rows.append(row)
        return rows

    def load_into(self, universe, ciks: list[int], *, use_cache: bool = True,
                  progress: bool = False) -> dict:
        """Fetch the given CIKs and write point-in-time membership rows.

        Returns a summary that separates current from inactive filers, so the
        delisted/renamed coverage is visible rather than implied.
        """
        ents = self.entities(ciks, use_cache=use_cache, progress=progress)
        rows = self.membership_rows(ents)
        inserted = universe.add_many(rows)
        inactive = [e for e in ents if e.is_inactive]
        return {
            "source": "sec_edgar",
            "entities": len(ents),
            "rows_inserted": inserted,
            "active_filers": len(ents) - len(inactive),
            "inactive_filers": len(inactive),
            "inactive_examples": [
                {"cik": e.cik, "name": e.name,
                 "last_filing": e.last_filing, "former_names": len(e.former_names)}
                for e in inactive[:10]
            ],
            "skipped_no_filing_date": len(ents) - len(rows),
            "license": _LICENSE,
            "note": (
                "EDGAR covers delisted, bankrupt, acquired and renamed companies. "
                "It provides identity and filing activity, NOT prices: this "
                "platform does not fabricate OHLCV for names without a price "
                "source."),
        }

    def load_ticker_map_into(self, master, *, as_of: str,
                             use_cache: bool = True) -> dict:
        """Populate the security master from EDGAR's current ticker/exchange map.

        Every CIK in the map is written as an active security with its ticker
        bound from ``as_of`` forward. This is a *current* snapshot: it is the
        honest way to establish identity for names listed today, and it makes
        the boundary explicit (nothing is back-dated before ``as_of``). The
        inactive/delisted population is added separately from the filing
        submissions, which carry the dates.
        """
        rows = self.ticker_exchange_map(use_cache=use_cache)
        written = 0
        for r in rows:
            master.record_entity(
                cik=r["cik"], entity_name=r.get("name"),
                exchange=r.get("exchange"), security_type="equity",
                ticker=r["ticker"], effective_from=as_of,
                effective_to=None, source="sec_edgar_ticker_map")
            written += 1
        return {
            "source": "sec_edgar_ticker_map",
            "as_of": as_of,
            "securities_written": written,
            "license": _LICENSE,
            "note": ("Current ticker->CIK->exchange snapshot. Establishes identity "
                     "for currently listed names only; delisted/inactive securities "
                     "come from filing submissions, which carry effective dates."),
        }

    def quarter_index(self, year: int, quarter: int, *,
                      use_cache: bool = True) -> list[dict]:
        """Parse EDGAR's quarterly full-index of filers (point-in-time).

        Every company that filed in that quarter is listed, including companies
        that no longer exist. This is the broadest free point-in-time filer
        universe EDGAR publishes. Returns ``[{name, form, cik, date, quarter}]``.
        """
        url = _FULL_INDEX_URL.format(year=year, q=quarter)
        cache = f"company_{year}_QTR{quarter}.idx" if use_cache else None
        raw = self._get(url, cache).decode("latin-1")
        return self.parse_index(raw, year=year, quarter=quarter)

    @staticmethod
    def parse_index(text: str, *, year: int, quarter: int) -> list[dict]:
        """Parse the body of an EDGAR ``company.idx`` file.

        The layout is ``Company Name  Form Type  CIK  Date Filed  File Name``
        padded to fixed-ish widths, but the real padding drifts from the
        documented widths, so this anchors on the CIK (digits) and the
        ``YYYY-MM-DD`` date rather than trusting exact column offsets. Split out
        from :meth:`quarter_index` so parsing is testable without the network.
        """
        import re

        row_re = re.compile(
            r"^(?P<name>.+?)\s{2,}(?P<form>[A-Z0-9][A-Z0-9 /\-]{0,13}?)\s{2,}"
            r"(?P<cik>\d+)\s+(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<file>\S+)\s*$")
        rows: list[dict] = []
        started = False
        for line in text.splitlines():
            if not started:
                if line.startswith("-----"):
                    started = True
                continue
            if not line.strip():
                continue
            m = row_re.match(line)
            if not m:
                continue
            rows.append({"name": m.group("name").strip(),
                         "form": m.group("form").strip(),
                         "cik": int(m.group("cik")),
                         "date": m.group("date"),
                         "quarter": f"{year}Q{quarter}"})
        return rows
