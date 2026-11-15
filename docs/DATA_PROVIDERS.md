# Historical data providers

This document compares free and paid sources for genuine historical equity and
futures research, records what was **verified against the live endpoints** on
2026-11-07, and states plainly which capabilities the free sources cannot meet.

Nothing here was purchased. Prices are order-of-magnitude list figures as of
2026 and must be re-checked before any purchase. The platform never pretends a
missing capability exists: see `pal/data/coverage.py`, which prints the same gaps
at runtime.

## What was verified, live

| Endpoint | Result | Meaning |
|---|---|---|
| `sec.gov/files/company_tickers_exchange.json` | HTTP 200 | Current ticker→CIK→exchange map (10,419 symbols, 8,009 CIKs). |
| `data.sec.gov/submissions/CIK##########.json` | HTTP 200 | Identity + filing window + former names. Delisted filers return `tickers: []`. |
| `sec.gov/Archives/edgar/full-index/YYYY/QTRn/company.idx` | HTTP 200 | Point-in-time filer index. 2019Q1 = 297,070 rows, 72,808 distinct CIKs, including companies that no longer exist. |
| `stooq.com/q/d/l/?s=aapl.us&i=d` | HTTP 200 | Free daily equities. |
| `stooq.com/q/d/l/?s=twtr.us&i=d` | HTML page, not data | **Delisted symbol returns no CSV.** |
| `query1.finance.yahoo.com/v8/finance/chart/AAPL` | HTTP 200 | Free daily + intraday equities. |
| `…/chart/TWTR` | HTTP 404 | **Delisted symbol returns nothing.** |
| Yahoo `MNQ=F` (via yfinance) | 22 rows | Continuous front-month only. |
| Yahoo `MNQZ24.CME`, `ESZ24.CME`, `NQZ24.CME`, `MESZ24.CME` | 404 / "No data found" | **Individual futures contracts are not served.** |
| Yahoo `LEHMQ`, `ENRNQ` (delisted/bankrupt) | "No data found" | **Delisted equity prices are not served.** |

Conclusion from the live probes: the free, no-key sources are usable for
*currently listed* equities and *continuous* index futures, daily and short
intraday. They are **not** usable, at any price of zero, for delisted equity
prices, individual futures contracts, point-in-time float, long intraday
history, or a historical news archive. EDGAR filing timestamps are available
through `pal.catalyst`; that is filing activity, not a news archive.

## Free sources

| Source | Coverage | 1-min intraday | Delisted | PIT float | Corp actions | Futures contracts | License |
|---|---|---|---|---|---|---|---|
| **SEC EDGAR** | Filer identity + activity, all history | n/a | **Yes (identity only, no prices)** | No (share counts on filings) | No | No | US public domain; fair-access (≤10 req/s, descriptive UA) |
| **Yahoo (yfinance)** | Listed equities + continuous index futures | ~7–30 days | **No** | Current only (not PIT) | Adjusted, unaudited | Continuous only | Unofficial; ambiguous; not for redistribution |
| **Stooq** | Listed equities, daily | No | **No** | No | Unknown | No | Free, unclear terms |
| **Alpaca IEX (free tier)** | Listed US equities | Recent window | No | No | Splits/dividends | No | Free tier; account required. Adapter is `alpaca` (`feed=iex` only; no trading host). |

## Paid sources (not purchased — for planning only)

| Provider | Strength | Approx. entry price (2026) | Notes |
|---|---|---|---|
| **Polygon.io** | Delisted equities, 1-min history, splits/dividends, news | ~$29–$199/mo | Best value for the small-cap universe here; check delisted coverage tier. |
| **Databento** | CME individual contracts, full-depth history | Usage-based (~$0.01–$0.10/GB) | The honest path to roll-aware futures; MDP 3.0 historical. |
| **Nasdaq Data Link (Quandl)** | Delisted ("SHARADAR/SEP"), fundamentals | ~$30–$100/mo per table | Sharadar SF1 = point-in-time fundamentals incl. float. |
| **EODHD** | Delisted tickers, 30+ yr history | ~$20–$80/mo | Broad; verify intraday depth. |
| **Tiingo** | Daily + IEX intraday, delisted | ~$10–$40/mo | Cheap; IEX-only intraday. |
| **FirstRate Data** | 1-min history, delisted | ~$50–$500 one-off | Bulk downloads; no API. |
| **CRSP** | Academic gold standard, survivorship-bias-free | Institutional | The reference dataset for academic PIT work. |

Cost guidance: the single highest-value purchase for *this* platform's stated
mission (small-cap momentum/reversal on $0.50–$5, sub-25M-float names) is a
delisted-inclusive equity feed with 1-minute history and splits/dividends —
Polygon.io or EODHD. For the futures mission (MNQ/MES/NQ/ES, intraday and swing,
with honest rolls), it is Databento. Neither is required for the platform to
run; both are required to close the gaps below.

## Capability gaps the free sources cannot meet

The same list is emitted by `python -m pal.cli coverage`:

1. **Delisted / inactive stock OHLCV** — unavailable. EDGAR proves the company
   existed and when; it serves no prices.
2. **Individual futures contract history** — unavailable. Yahoo serves only a
   pre-spliced continuous series. Build honest rolls by importing per-contract
   bars (CSV) into `pal continuous`, or buy Databento.
3. **Point-in-time float / shares outstanding** — unavailable. Only current
   float is free, and it is wrong for historical bars.
4. **One-minute intraday beyond ~30–60 days** — capped. Reported by
   `python -m pal.cli intraday-plan`, which returns the earliest free date.
5. **Audited corporate-action adjustments** — unverified. Yahoo's adjustment
   method is undocumented; recorded as "not verified".
6. **Historical news / catalyst timestamps** — partial. `pal.catalyst` uses
   EDGAR acceptance timestamps, recent yfinance headlines, and the current
   Nasdaq/NYSE halt lists. It is not a historical news archive.

## How the platform records these limits

- `datasets.limitations` and `datasets.license` carry the caveat per dataset.
- `ingestion_runs` records every attempt, including failures, so a gap is
  visible as a failed run rather than as an empty result.
- `python -m pal.cli coverage` prints the loaded coverage and the gap list.
- `Universe.coverage_note()` flags a survivorship-biased universe explicitly.
- The security master records a symbol's binding window, so a historical date
  with no known binding is reported as outside the window, never guessed.
