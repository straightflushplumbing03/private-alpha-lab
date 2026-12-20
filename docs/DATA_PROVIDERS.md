# Historical data providers

**Review date: 2026-12-02.** This document separates verified live probes,
provider-published claims, and capabilities that remain unverified. Nothing in
this review was purchased. Prices are public list prices observed during
research and must be rechecked at checkout.

The platform must never treat a vendor's marketing statement as validation.
Every imported dataset must retain source, retrieval time, coverage, license,
adjustment method, and limitations.

## What is verified in PAL's existing free-source probes

| Endpoint | Result | Meaning |
|---|---|---|
| `sec.gov/files/company_tickers_exchange.json` | HTTP 200 in prior PAL probe | Current ticker→CIK→exchange map. |
| `data.sec.gov/submissions/CIK##########.json` | HTTP 200 in prior PAL probe | Identity + filing window + former names. Delisted filers may return no current tickers. |
| `sec.gov/Archives/edgar/full-index/YYYY/QTRn/company.idx` | HTTP 200 in prior PAL probe | Historical filer index includes companies that no longer exist. |
| Yahoo / yfinance for active tickers | Works in prior PAL probe | Daily and short-window intraday for currently listed securities. |
| Yahoo / yfinance for TWTR, LEHMQ, ENRNQ | Empty / unavailable in prior PAL probe | Does not provide the delisted price history needed to remove survivorship bias. |
| Stooq for delisted TWTR | No CSV in prior PAL probe | Not a delisted-price solution. |

These are historical PAL probes, not a claim that every endpoint was re-tested
from the current runtime on this review date.

## Free sources

| Source | Useful coverage | Important limitation |
|---|---|---|
| **SEC EDGAR** | Free company submissions, XBRL facts, Form 4 filings, filing timestamps and historical filing indexes | Not a stock-price feed; filings do not directly provide tradable public float. Follow SEC fair-access policy and identify the client with a descriptive User-Agent. |
| **Yahoo (yfinance)** | Free listed-equity daily and short-window intraday; current float metadata | Unofficial, no SLA, no dependable delisted-price history, and current float is not point-in-time. Private research only; do not redistribute. |
| **Stooq** | Free daily bars for some listed equities | Delisted coverage and terms are inadequate for this research requirement. |
| **Alpaca Basic / IEX** | Free real-time IEX trades/bars and limited history | IEX-only, not consolidated US volume; do not use as the sole source for low-float momentum volume or market-wide premarket ranking. |

## New low-cost historical candidate: MarketParquet

MarketParquet's public website and documentation currently advertise:

- A no-signup recent daily Parquet sample and a free intraday sample pack.
- A **$79 one-time** Complete Archive, advertised as US stocks and ETFs from
  2000 onward, with 1-minute through daily OHLCV and delisted tickers included.
- An optional **$15/month** "Keep Current" update add-on.
- Daily partitioned Parquet files with symbol, timestamp/date, OHLCV and
  asset-type columns; split-adjusted stock/ETF prices are advertised.
- The vendor's documentation describes extended-hours trades in its
  intraday history, but this still requires validation for our target symbols
  and time windows.

Official references:
- https://marketparquet.com/
- https://marketparquet.com/documentation
- https://marketparquet.com/faq

**Status: candidate only — not independently validated by PAL.** The vendor
does not publicly identify its underlying market-data supplier in the material
reviewed. Do not treat the archive as an audited or consolidated feed until
the sample has been checked. Its advertised OHLCV schema does not include
historical NBBO bid/ask quotes, point-in-time float, or timestamped news.
Split-adjusted OHLCV also needs to be reconciled against independently known
corporate actions before it is admitted for performance research.

The free sample is useful for testing the file format and recent data. It does
not establish that the paid archive's delisted coverage, historical completeness,
licensing rights, or adjusted prices are correct.

## Paid/live market-data candidates

| Provider | Public plan / price observed | Strength | Important limitation / test |
|---|---:|---|---|
| **Alpaca Algo Trader Plus** | $99/month | Consolidated US stock exchange coverage, real-time trades/quotes/bars; historical data from 2016 | Does not solve PIT float or the entire delisted universe. Basic free tier is IEX-only. |
| **Massive Stocks Starter** | $29/month | Five years of delayed data and extended-hours bars | 15-minute delay; not the real-time scanner feed. Check quote entitlements by tier. |
| **Massive Stocks Developer** | $79/month | Longer history and trades | Verify exact delisted, premarket, and quote entitlements before buying. |
| **Massive Stocks Advanced** | $199/month | Real-time trades and NBBO quotes | More expensive; consider only if consolidated quotes are required after testing. |
| **Financial Modeling Prep** | Plan-dependent | Fundamentals and current company/float fields | Current float is not historical float; verify a dated historical shares/float endpoint and its license. |
| **EODHD** | Plan-dependent | Broad daily history and inactive tickers | Verify intraday depth, premarket sessions, delisted completeness and float history against sample symbols. |
| **Databento** | Usage-based / dataset-dependent | High-quality exchange data, especially CME individual futures contracts | Not a cheap turnkey historical low-float-equity + PIT-float solution. |

Official pricing / documentation:
- https://alpaca.markets/data
- https://docs.alpaca.markets/us/docs/about-market-data-api
- https://massive.com/pricing
- https://massive.com/docs
- https://site.financialmodelingprep.com/developer/docs
- https://eodhd.com/
- https://databento.com/

## What PAL needs for The Badgwell STRAGETY

1. **Survivorship-honest universe:** active and delisted US common stocks with
   ticker/CIK/security identity history and effective dates.
2. **Historical OHLCV:** daily plus intraday bars, including premarket, with
   explicit timezone/session definitions and split/corporate-action treatment.
3. **Point-in-time float:** dated public-float or shares-outstanding history.
   Shares outstanding is not equivalent to public float; label estimates.
4. **Real liquidity:** consolidated trades and, where available, bid/ask quotes
   so spread and slippage can be measured rather than guessed.
5. **Insider transactions:** SEC Form 4 XML with filing acceptance time,
   transaction code, price, shares, direct/indirect ownership, owner identity
   and accession number.
6. **Catalyst timing:** historically timestamped news/filings, with first-seen
   time to prevent look-ahead leakage.

No single inexpensive source identified in this review demonstrably supplies
all six.

## Required validation before any purchase or production use

### MarketParquet archive gate

- Download the free daily sample and intraday sample pack locally.
- Confirm Parquet schema, timestamps, timezone, symbol normalization, row counts,
  duplicate bars, missing sessions, zero/negative prices and negative volume.
- Compare overlapping liquid tickers and low-float names against an independent
  source for the same exact timestamps.
- Specifically test at least 20 delisted symbols across different years,
  including symbols that underwent reverse splits, bankruptcies or acquisitions.
- Verify split-adjustment factors and corporate-action dates against SEC filings
  and a second market-data source.
- Verify premarket timestamps and volume separately from regular-session volume.
- Read the license and terms for private research, storage, and any redistribution
  or derived-data restrictions.
- Record all failures. Do not silently substitute current ticker symbols or
  forward-fill missing prices.

**Pass condition:** no unexplained material discrepancies, adequate delisted
coverage, reproducible corporate-action treatment, clear timestamp semantics,
and acceptable written licensing terms. A free sample passing only schema
checks is not sufficient to approve the $79 archive.

### Live feed gate

- Compare Alpaca SIP and Massive against consolidated trade/quote samples.
- Verify whether premarket bars are consolidated and include all relevant
  venues, not just IEX.
- Measure latency, stale quotes, missing symbols, and API rate limits.
- Confirm the plan's exact entitlement before enabling a paid adapter.

### Point-in-time float gate

- Select historical low-float case studies and compare vendor values with
  contemporaneous filings.
- Preserve the as-of date, source filing, calculation method and confidence.
- Never substitute current float into historical bars.

## Recommended spending sequence

1. **Spend $0 first:** SEC EDGAR + existing PAL free sources; inspect the free
   MarketParquet samples. SEC filings remain the source of record for insider
   filing details.
2. **Potential $79 one-time purchase:** only if the MarketParquet archive passes
   the gates above and its license is suitable. It is a historical OHLCV
   candidate, not a quote or float source.
3. **Only after historical validation:** consider a consolidated real-time feed.
   Alpaca's published Algo Trader Plus price is $99/month; keep it disabled
   until the live scanner actually needs SIP coverage.
4. **Do not buy multiple overlapping feeds yet.** First establish which exact
   capability remains missing after the historical archive is validated.
5. **No auto-renewal or purchase by code.** Owner approval is required, and PAL's
   paid-data budget remains disabled with a zero cap by default.

## Existing PAL safeguards

- Every dataset stores provenance and quality results.
- Every ingestion attempt, including failures, is recorded.
- Missing required scanner fields remain unknown/degraded, not a pass.
- Paid providers are refused unless the owner explicitly enables paid data and
  sets a positive budget cap.
- No broker, order routing, or live-trading functionality is part of this work.
