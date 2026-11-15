# Free point-in-time universe dataset

**Build date:** 2026-11-14
**Code:** `pal/data/pit_sources.py` · **CLI:** `python -m pal.cli pit`
**Tests:** `tests/test_pit_sources.py` (19) · **Dataset:** `data/pit/universe_pit.csv`

This document records the free historical US-equities universe sources that were
investigated, which are legally usable, what was actually recovered, and — in
plain terms — what remains missing. Nothing here is estimated or filled in. Where
a number is not available, it says so.

---

## 1. What this pipeline does

It fetches the selected free sources, parses each into **membership windows**
(`symbol`, `effective_from`, `effective_to`) and loads them into the platform's
existing `universe_membership` table. From there the platform can already answer
"who was in the universe on date *d*" (`Universe.as_of(d)`), and delisted symbols
correctly drop out.

```
python -m pal.cli pit --list                 # sources, licences, coverage
python -m pal.cli pit --cache-dir .cache      # fetch + load (idempotent)
python -m pal.cli pit --enrich-cik            # attach SEC CIK where known
python -m pal.cli pit --export-csv data/pit/universe_pit.csv
```

It reuses, and does not duplicate: `Universe`/`universe_membership` (storage,
validation, point-in-time query), `SecurityMaster` (CIK identity, ticker-reuse
resolution), `EdgarUniverseSource` (SEC transport, throttle, cache, `company.idx`
parser) and `IngestionManifest` (the audit trail — every fetch is recorded in
`ingestion_runs`, success or failure).

## 2. Sources investigated

| Source | Licence | Usable? | Kind | What it actually gives |
|---|---|---|---|---|
| [`fja05680/sp500`](https://github.com/fja05680/sp500) `sp500_ticker_start_end.csv` | **MIT** | Yes | Ticker windows | Every S&P 500 constituent since 1996-01-02, one row per membership window with an explicit start and (for removed names) end date. |
| [`chinobing/historical_sp500_constituents`](https://github.com/chinobing/historical_sp500_constituents) `sp_500_historical_components.csv` | **MIT** | Yes | Daily snapshots | The index's ticker list for each trading day, 1996-01-02 → present. Reconstructed here into contiguous windows. |
| SEC EDGAR `company_tickers_exchange.json` | Public domain (US gov) | Yes | Ticker→CIK | Current ticker → CIK → exchange. Used to attach permanent identifiers. |
| SEC EDGAR `company.idx` (quarterly) | Public domain | Yes (already wired) | Filer index | Every filer that filed in a quarter — a broad, point-in-time *filer* universe (not a price universe). Already used by `pal/data/edgar_universe.py`. |
| [`JANalytics/us-stock-universe`](https://github.com/JANalytics/us-stock-universe) | **None (404)** | **No** | Current only | ~5,360 currently listed companies with SEC-derived fundamentals and current float. |
| [`Johnbrick123/sp500-data`](https://github.com/Johnbrick123/sp500-data) | **None** | **No** | Prices | S&P 500 daily prices claimed back to 1995. |

**Licensing is the gate, not the data quality.** `JANalytics` and `Johnbrick123`
state **no licence** (GitHub reports `license: null`; there is no `LICENSE` file).
Data with no licence grants no right to redistribute, so this repository must not
commit it. Both are listed in the registry for transparency and are **refused by
default**; `--allow-unlicensed` exists for a user who accepts the risk for local,
non-redistributed research, but the default build never touches them. The two MIT
sources may be committed, and their derived membership is what ships in
`data/pit/universe_pit.csv`.

## 3. Actual coverage recovered (verified 2026-11-14)

Built from the two MIT sources plus SEC CIK enrichment:

| Metric | Value |
|---|---|
| Source windows parsed | **2,483** (1,262 + 1,221) |
| Membership rows after merging duplicates | **1,352** |
| Duplicate windows collapsed across sources | **1,131** |
| Cross-source end-date conflicts (resolved by precedence, recorded) | **680** |
| Distinct symbols | **1,218** |
| Closed (delisted / removed) windows | **789** |
| Rows with a SEC CIK attached | **830** |
| Symbols spanning more than one window (reuse / leave-rejoin) | **43** |
| Earliest membership date | **1996-01-02** |
| Latest source data | 2026-11 (daily snapshots) |

Per source (parsed windows; merging then collapses duplicates):

| Source | Parsed rows | Licence |
|---|---|---|
| `fja05680_sp500_windows` | 1,262 | MIT |
| `chinobing_sp500_daily` | 1,221 | MIT |

**Sanity check — the universe is the right size.** `as_of` returns 492 symbols on
2000-01-03, 500 on 2010-01-04 and 506 on 2020-01-02 — the S&P 500's actual
approximate size, not a single current snapshot projected backwards.

**De-duplication and conflicts.** The two sources describe overlapping
membership, so the build merges windows keyed by `(symbol, effective_from)`:
1,131 duplicate windows collapse to one row carrying both source names. Where the
two sources disagree on an end date (680 cases — the start/end table is coarser
than the daily snapshots), one is chosen by documented precedence (the daily
snapshot source, which observes the exact exit day) and **every disagreement is
recorded in the build report**, not hidden. Storing both would make `as_of`
ambiguous, so resolution to one row is required, not merely tidy.

**Delisted securities recovered:** 789 membership windows have an end date, i.e.
they represent names that were **removed** from the index (delisted, acquired, or
replaced) and are therefore present with a real, source-stated exit date rather
than surviving forever. Example: `AABA` (1999-12-08 → 2017-06-19), `AAL`
(1996-01-02 → 1997-01-15, then re-added 2015-03-23 → 2024-09-23).

**Ticker reuse recovered:** 43 symbols bind to more than one window within a
source — e.g. `AAL`, `AMD`, `AMP` left and re-entered the index. This is exactly
the case that makes a naive symbol-keyed backtest wrong; `SecurityMaster.resolve`
and `Universe.as_of` already handle it.

## 4. Point-in-time behaviour (tested)

`Universe.as_of(d)` returns a symbol only while `effective_from <= d <=
effective_to`. So a delisted name is present historically and absent afterwards:

```
>>> u.as_of("2010-01-01")  → includes "AABA"
>>> u.as_of("2020-01-01")  → excludes "AABA"   # delisted 2017-06-19
```

No look-ahead: a symbol cannot appear before its stated start. The loader also
rejects reversed ranges, duplicate `(symbol, effective_from)` rows and non-date
values via the existing `Universe.validate_rows`, and the build fails loudly if a
source violates them rather than loading bad rows.

## 5. Historical float and OHLCV coverage — the honest answer

**Point-in-time float: not available free. Zero coverage.** No free source
provides historical shares-outstanding or float. `JANalytics` carries a *current*
public float for a minority of *currently listed* names (and is unlicensed), and
`yfinance` float is current-only and wrong for historical bars. This pipeline
therefore records **no** float and does not fabricate any. The initial research
universe's "float below 25 million" screen cannot be satisfied from free data —
the scanner reports such screens as `degraded`, not matched.

**Delisted OHLCV: not available free. Zero coverage.** These sources provide
*membership*, not prices. There is no free source of price history for delisted
symbols; `yfinance`/`stooq` return nothing for a delisted ticker. So the platform
can name the historical universe correctly but cannot yet price all of it.

This is the single biggest remaining gap: **the universe is now
survivorship-bias-free, but the price panel is not**, because delisted names have
no free prices. Any backtest over this universe must state that limitation.

## 6. Remaining data gaps

1. **No free PIT float / shares outstanding / market cap.**
2. **No free delisted-stock OHLCV** (membership only, not prices).
3. **S&P 500 only** — these sources are large-cap index membership, not the full
   US listing universe. Broad small/micro-cap membership is not free; a
   point-in-time small-cap universe is a paid product.
4. **CIK coverage is partial (830 / 1,352).** SEC maps *current* tickers only,
   so delisted and renamed symbols get no CIK from the free path. 522 rows remain
   without a permanent identifier.
5. **Identity is symbol-based for the delisted tail.** Without a CIK, a reused
   ticker's windows are distinguished only by date, not by a permanent id.

## 7. Reproducibility and provenance

- Every fetch writes an `ingestion_runs` row (`source`, `operation=pit_universe`,
  `rows_written`, `status`, `notes`) — see `python -m pal.cli ingest-history`.
- The build is **idempotent**: re-running skips rows already present for a source,
  so it can be repeated without duplicating membership (tested).
- Each membership row carries its `source`, so a row's provenance is always
  visible; `data/pit/universe_pit.csv` ships with a `source` column.
- The source registry (`PIT_SOURCES`) is the single place licences and coverage
  are declared, and a test asserts every entry states its licence and limits.

## 8. Reproduce the shipped dataset

```bash
python -m pal.cli init
python -m pal.cli pit --cache-dir .cache/pit --enrich-cik \
  --export-csv data/pit/universe_pit.csv
python -m pal.cli universe --as-of 2000-01-03 --coverage
```

Expected: 1,352 rows, 1,218 symbols, 789 delisted windows, 830 with CIK.

## 9. What would close the gap (paid, owner decision required)

| Need | Cheapest realistic source |
|---|---|
| Delisted OHLCV | Polygon (delisted tickers), EODHD, Databento |
| Point-in-time float / shares | FMP, Polygon fundamentals |
| Broad PIT small/micro-cap universe | CRSP (via WRDS), Polygon reference |
| Per-contract futures + roll dates | Databento (CME), CME DataMine |

No paid service has been purchased or enabled. The platform's budget is $0 and
paid adapters are blocked in code.
