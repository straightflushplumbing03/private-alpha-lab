# Market data

Every dataset carries a provenance record. The platform is explicit about what
it has and what it does not.

## Adapters

| Source | Key | Asset classes | Intervals | Float | Premarket | News | Notes |
|---|---|---|---|---|---|---|---|
| `synthetic` | none | equities, futures | any | no | no | no | Offline; deterministic. Default. |
| `yfinance` | none | equities, index futures | 1m–1wk | yes | yes | yes | Free, unofficial Yahoo data. Not for redistribution. |
| `csv` | none | any | any | yes (column) | yes (column) | yes (column) | You supply the file. |
| `stooq` | none | equities | 1d | no | no | no | Free; daily only. |
| `alpaca` | optional | US equities | 1m–1d, plus latest quote, trade, and snapshot | no | no | headlines via catalyst | Free IEX only. Off until both keys are set. Market data only. |

Paid bar adapters (`polygon`, `alpha_vantage`, `finnhub`, `databento`,
`massive`) are **not implemented** and are refused by `get_adapter`. `finnhub`
in that list is the paid OHLCV adapter. Free Finnhub news and share counts
are a separate client, off until `FINNHUB_API_KEY` is set. The `alpaca` row
above is the free IEX feed, not the paid SIP tape.

### yfinance (free, no key)

```bash
pip install yfinance
python -m pal.cli fetch --adapter yfinance --symbol MNQ --interval 5m \
  --start 2026-11-01 --end 2026-11-07
python -m pal.cli fetch --adapter yfinance --symbol ABCD --interval 5m \
  --start 2026-11-03 --end 2026-11-07 --float --premarket --benchmark SPY
```

- Futures roots (`MNQ`, `MES`, `NQ`, `ES`, `YM`, `RTY`, ...) map to Yahoo's `=F`
  form automatically and are classified `futures` with the CME session.
- `--float` attaches the **current** float to every bar. It is **not
  point-in-time** and is wrong for bars after a share-count change. The
  provenance says so.
- `--premarket` includes extended-hours bars; completeness is then reported
  without a regular-session grid, because those bars legitimately sit outside it.
- `--benchmark SYM` attaches a `benchmark_close` column for relative-strength
  features. It is a proxy, not a sector-matched index.
- Intraday history is short (1m ≈ 7 days, 5m ≈ 60 days). Daily history is long.

Add an adapter by subclassing `pal.data.base.Adapter` and registering it in
`pal.data.service.get_adapter`.

## Provenance fields

Every stored dataset records:

- `source` — which adapter produced it
- `symbol`, `asset_class`, `interval`
- `coverage_start`, `coverage_end` — the requested window
- `row_count`, `missing_bars`, `completeness` — how much of the window is present
- `license` — the licensing situation for the source
- `limitations` — plain-language caveats
- `version` — adapter version
- `content_hash` — for CSV uploads, so a dataset can be identified exactly

## Data quality checks

`pal/data/quality.py` validates each frame:

- required columns present and non-empty
- `high >= max(open, close)` and `low <= min(open, close)` for every bar
- no duplicate timestamps
- no non-positive prices
- a completeness estimate against the expected bar count for the interval

The report is stored with the dataset and shown on the dashboard. A dataset
that fails quality checks is stored but flagged.

## What is not available here

The following are **not** wired up in this build, and the platform does not
pretend otherwise:

- **Point-in-time float.** `yfinance` provides float, but only the *current*
  value; the adapter warns that it is not point-in-time. The `float_proxy`
  feature returns null unless a `float` column exists.
- **Historical news archives.** `pal/catalyst` detects catalysts from SEC
  filings at the EDGAR acceptance timestamp, from recent `yfinance` headlines,
  and from the current Nasdaq and NYSE halt lists. It does not provide a
  historical headline archive, and headline times are publish times unless a
  filing corroborates them. See `pal/catalyst/README.md`.
- **Long intraday history.** Yahoo caps 1m bars at ~7 days and 5m bars at ~60
  days. Years of 1-minute data need a licensed provider.

`MarketDataService.connection_status()` reports each source's availability and
whether it needs credentials, and the dashboard renders that honestly. A
missing source is shown as missing, never as zero coverage.

**Egress note (observed 2026-11-07):** from the original build box, `stooq.com`
serves a JavaScript proof-of-work challenge instead of CSV, and Yahoo's REST
endpoint returns `HTTP 429`. The `yfinance` package nonetheless works from that
box (it uses a different, session-based path), so genuine equities and index
futures data was fetched and stored successfully. Stooq may work from another
egress; it is left in place for that reason.

## Paid providers

Paid bar adapters (`polygon`, `alpha_vantage`, `finnhub`, `databento`,
`massive`) are **not implemented** and are refused by `get_adapter`. Even if
implemented, `pal/data/budget.py` blocks any paid call unless the operator sets
`PAL_ALLOW_PAID_DATA=true` **and** a positive cap. Defaults: disabled, cap 0.
Every paid call would be recorded in `provider_usage`.

## Point-in-time universe

`pal/data/universe.py` records membership by date so delisted or renamed symbols
drop out of a historical universe. With no membership loaded, the platform states
plainly that the universe is the set of symbols with data and is therefore
survivorship-biased.

## Security master (identity)

`pal/data/security_master.py` stores a stable identity per security, anchored on
the SEC **CIK**, with a dated ticker history and legal-name history. This fixes a
silent correctness bug in ticker-keyed research: a ticker is a label, not an
identity, and it can be renamed (`FB`→`META`) or reused by an unrelated company.

- `identity --build-ticker-map --as-of D` seeds the master from EDGAR's current
  ticker→CIK→exchange map (verified live: 10,419 symbols / 8,009 CIKs).
- `identity --edgar-ciks A,B` imports identity + filing activity for specific
  CIKs, including **delisted** filers (verified: Bed Bath & Beyond, Twitter),
  and mirrors them into both the universe and the master.
- `identity --resolve SYM --as-of D` returns the company that held the symbol on
  that date. If the date falls outside every known binding window the result is
  flagged `in_window: false` rather than guessed.

**Honest limitation:** EDGAR's submissions record keeps only a filer's *current*
tickers. A delisted company therefore yields its identity and name history but no
historical ticker symbol, so `resolve` cannot bind a delisted symbol. Closing that
needs a paid feed (see `docs/DATA_PROVIDERS.md`).

## Ingestion manifest and coverage

Every write of external data goes through `pal/data/ingest.py`, which records an
append-only row in `ingestion_runs` for **every attempt** — success or failure.
A failed fetch is stored with its error and re-raised, so "the source had
nothing" is never mistaken for real data, and a gap is visible as a failed run.

```bash
python -m pal.cli coverage --text      # loaded coverage + unmet capabilities
python -m pal.cli ingest-history       # every attempt, successes and failures
python -m pal.cli intraday-plan --symbol AAPL --interval 1m --start 2020-01-01 --end 2024-01-01
```

`intraday-plan` builds the real session grid (equities regular/extended, CME for
futures) and reports the free source's rolling cap, returning the **earliest
satisfiable date** rather than silently truncating a request.

## Corporate actions

`pal/data/continuous.py` records roll adjustments for spliced futures series, and
the `corporate_actions` table stores split/dividend events when a source
supplies them. Free sources do **not** supply an audited corporate-action
history, so adjusted prices from `yfinance` are recorded as *not verified*; the
platform does not claim an adjustment it cannot reconcile.

## Licensing

- `synthetic` — no market-data license applies; it is generated.
- `yfinance` — unofficial Yahoo data. Free, no key, no SLA. Private research
  use only; **not** licensed for redistribution or commercial use.
- `stooq` — free service; check its terms before any redistribution.
- `csv` — the user is responsible for having the right to use the data.

Do not redistribute vendor data through this platform without checking the
vendor's terms.
