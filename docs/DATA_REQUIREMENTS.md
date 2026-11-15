# Private Alpha Lab — Data Requirements

**Audit date:** 2026-11-13
**Companion to:** `CURRENT_STATUS.md`, `REMAINING_WORK.md`,
`NEXT_PHASE_ROADMAP.md`. Detailed free-vs-paid provider research lives in
`DATA_PROVIDERS.md`; this document states, per research capability, exactly what
data is required, what is available today, and what it would cost.

**No paid service has been purchased or enabled.** Paid adapters are blocked in
code and the budget is $0. Any paid option below needs explicit owner approval.

---

## 1. Requirement matrix

| # | Capability | Required data | Have today (free) | Gap / blocker | Cheapest realistic source |
|---|-----------|---------------|-------------------|---------------|---------------------------|
| 1 | Small-cap momentum/reversal | Delisted **and** active low-float OHLCV + intraday | Active names via yfinance only | **Delisted prices unavailable free** | Polygon (delisted tickers), EODHD |
| 2 | Relative volume (2x+) | Intraday + daily volume with a real history | yfinance daily; intraday capped | Intraday history ~30–60 days | Polygon, Databento |
| 3 | Float < 25M | **Point-in-time** shares outstanding | Current float only (smeared) | **PIT float unavailable free** | FMP / Polygon fundamentals |
| 4 | Premarket volume ≥ 1M | Extended-hours intraday bars | yfinance premarket flag (short window) | Short intraday window | Polygon, Databento |
| 5 | VWAP, opening range | Intraday bars from 09:30 ET | yfinance 1m/5m (capped) | Cap; no true tick/VWAP | Polygon, Databento |
| 6 | News / catalysts | Timestamped headlines + first-seen time | EDGAR filings via `pal.catalyst`; recent yfinance headlines; current halt lists | **No historical headline archive** | Benzinga / Polygon news (paid) |
| 7 | Corporate actions (audited) | Splits/dividends with effective dates | yfinance (unverified) | Not audited | Polygon, EODHD |
| 8 | Futures MNQ/MES/NQ/ES | Per-contract OHLCV with expiries | Continuous front-month only | **Per-contract unavailable free** | Databento (CME), CME DataMine |
| 9 | Futures roll calendar | Licensed CME roll/expiry dates | Approximate (3rd-Friday rule) | Approximation | CME reference data |
| 10 | PIT index membership | Historical index constituents | **None** | **Licensed only** | S&P/Russell (expensive), or a curated CSV |
| 11 | Regime labels | Benchmarks (SPY/QQQ) for regime context | yfinance (works) | None | — |
| 12 | Licensed exchange calendar | Trading-holiday truth | Hardcoded bounded list | Not licensed | `exchange_calendars` (open-source, free) |

---

## 2. What works today, verified live (2026-11-13)

- **`yfinance`** reaches Yahoo from this egress. SPY daily 2019-01-01→2024-12-31
  → **1509 rows, completeness 1.0**. Also real AAPL, QQQ, MSFT, NVDA, AMD, and
  index futures (MNQ/MES/NQ/ES via the continuous `=F` symbols).
  Caveats: unofficial, no SLA, ambiguous terms, private-research use only, not
  for redistribution; intraday history short.
- **SEC EDGAR** (free, no key): ticker→CIK map → **10,405 securities** written
  live; delisted/bankrupt/acquired filers resolve with `former_names` and
  `last_filing`. Fair-access rules apply (descriptive User-Agent, ≤10 req/s).
- **`csv`** adapter: ingest any user-supplied OHLCV file — the escape hatch for
  any data the operator obtains elsewhere.
- **`synthetic`** adapter: deterministic demo data, labelled synthetic.

## 3. What free sources cannot provide (verified, not assumed)

| Capability | Live probe result |
|-----------|-------------------|
| Delisted equity OHLCV | `yfinance` TWTR → *"possibly delisted; no timezone found"*; LEHMQ → no data |
| Individual futures contract | `yfinance` MNQZ24.CME → no data |
| Point-in-time float | Only the current value is available; recorded as non-PIT |
| One-minute history > ~30 days | A 59-day 1m request → `satisfiable_free: false`, earliest date returned |
| Audited corporate actions | Unverified from free sources |
| Timestamped news / catalysts | Filings via `pal.catalyst`; no historical headline archive |

Failed ingests are recorded in the ingestion manifest, not silently dropped:
`pal ingest-history` shows `by_status: {failed: 3, success: 1}` after the probes
above, with the provider error on each row.

## 4. Data already in the platform (for reference)

- `datasets` table carries full provenance: `source`, `provider`,
  `adapter_version`, `retrieved_at`, `source_timestamp`, `coverage_start/end`,
  `completeness`, `raw_hash`, `normalized_hash`, `content_hash`, `license`,
  `limitations`, `warnings`, `corporate_action`, `provenance_json`.
- `dataset_versions` is append-only (no delete, no update) — history is kept.
- `ingestion_runs` records every attempt with status, rows, checksum, error.
- `universe_membership` holds PIT rows `(symbol, effective_from, effective_to)`
  and is the table a licensed membership file would populate.
- `provider_usage` tracks requests/rows/cost per provider (currently $0).

## 5. What the owner must decide / provide

1. **A point-in-time index-membership file** (any format). The platform already
   loads and validates it (`pal universe --load-csv`); it just needs real data.
   Without it, every universe is survivorship-biased.
2. **Approval for a paid feed** if delisted prices, per-contract futures, PIT
   float, long intraday history, or news are required. Recommended order by
   value-per-dollar for this platform's stated universe:
   - **Polygon.io** — delisted + active OHLCV, intraday, corporate actions, news.
     Best single-source coverage for the small-cap universe.
   - **Databento** — CME per-contract futures (MNQ/MES/NQ/ES) with expiries.
   - **FMP / EODHD** — cheaper PIT fundamentals (float/shares outstanding).
   No subscription should be started before the owner approves a budget cap; the
   platform's `ProviderBudget` will then meter usage.
3. **A licensed CME roll calendar** (or acceptance of the documented
   approximation) for futures roll honesty.
4. **Open-source exchange calendar**: adopt `exchange_calendars` (free) to
   replace the hardcoded holiday list — no purchase needed, just a dependency.

## 6. Licensing and redistribution rules already recorded

- `yfinance` data: **private research use only, not for redistribution** — stated
  in every dataset's `limitations`.
- EDGAR data: US-government public filings; fair-access rules apply.
- Any paid feed's terms must be recorded in the dataset `license` field when
  first ingested, so provenance stays honest.
