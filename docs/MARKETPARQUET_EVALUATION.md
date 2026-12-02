# MarketParquet candidate evaluation plan

**Status: pending sample validation. No purchase authorized or made.**

MarketParquet advertises a $79 one-time US stock/ETF OHLCV archive from 2000
onward, including delisted tickers and 1-minute through daily bars. It also
publishes a free daily sample and free intraday sample pack.

References:
- https://marketparquet.com/
- https://marketparquet.com/documentation
- https://marketparquet.com/faq

## What this candidate may solve

- Historical daily and intraday OHLCV.
- A broader historical ticker universe, including vendor-identified delisted
  securities.
- Split-adjusted historical bars.
- Intraday files that may include extended-hours activity.

## What it does not claim to solve

- Point-in-time public float.
- Historical NBBO bid/ask quotes or reliable spread history.
- Historical news archive.
- SEC insider filings (PAL should continue using EDGAR).
- A guaranteed consolidated real-time feed.

The provider's underlying data supplier is not identified in the public material
reviewed. All vendor coverage statements remain unverified until tested.

## Validation checklist

### Free sample / file integrity

- [ ] Download sample from a workstation with network access.
- [ ] Record URL, retrieval timestamp, byte size and SHA-256.
- [ ] Inspect Parquet schema and timestamp semantics.
- [ ] Confirm timezone and whether timestamps represent bar-open or bar-close.
- [ ] Check duplicate timestamps, nulls, impossible OHLC relationships,
      negative volume, split discontinuities and missing sessions.
- [ ] Confirm daily-file schema changes across historical dates are normalized.

### Coverage / survivorship

- [ ] Test at least 20 known delisted symbols across multiple years.
- [ ] Include bankruptcy, acquisition, ticker-change and reverse-split examples.
- [ ] Verify symbols that changed tickers are not conflated with later companies.
- [ ] Compare active and delisted coverage against an independent source.
- [ ] Measure missing days and intraday bars by symbol, not only aggregate rows.

### Corporate actions / price adjustment

- [ ] Identify whether prices are split-adjusted and whether volume is adjusted.
- [ ] Check split factors and effective dates against independent records.
- [ ] Confirm whether dividends are excluded from price adjustment.
- [ ] Ensure the same adjustment convention is used for all symbols and dates.
- [ ] Do not mix adjusted historical bars with unadjusted vendor quotes.

### Premarket and volume

- [ ] Verify premarket bars cover the intended 04:00–09:30 US/Eastern window.
- [ ] Separate premarket, regular-hours and after-hours volume.
- [ ] Compare sample low-float names with an independent consolidated source.
- [ ] Check daylight-saving transitions and half-days.

### License / cost

- [ ] Read terms for internal research, retention, derived data and redistribution.
- [ ] Confirm whether the $79 archive is a perpetual license or merely download
      access, and what happens if the product is discontinued.
- [ ] Confirm the $15/month update add-on is optional and can be cancelled.
- [ ] Do not buy until the owner explicitly approves after reviewing test results.

## Acceptance decision

**Pass only if all are true:**

1. The data has clear, consistent timestamps and schema.
2. Delisted coverage passes the named-symbol test set.
3. No unexplained material price/volume discrepancies remain.
4. Corporate-action handling is documented and independently reconciled.
5. The license is suitable for PAL's private research use.
6. PAL can preserve the raw-file hash and full source provenance.

If the free sample cannot demonstrate these properties, do not buy the archive.
A failed test must be recorded as a provider limitation, not worked around by
inventing missing values.

## PAL integration sequence after acceptance

1. Add a separate bulk-Parquet source adapter; do not overload the existing
   one-symbol HTTP adapters.
2. Normalize files into PAL's canonical `ts, open, high, low, close, volume`
   schema, preserving the original timestamp and adjustment metadata.
3. Store source-file hash, original filename, retrieval timestamp, vendor
   coverage statement, license and limitations.
4. Record every batch attempt in the existing append-only ingestion manifest.
5. Run data-quality checks before a dataset becomes eligible for research.
6. Keep float, quote/spread and news capabilities explicitly unavailable until
   separate dated sources are validated.

The integration must not add a broker connection, order router, live-trading
switch, paid provider key, or automatic subscription.
