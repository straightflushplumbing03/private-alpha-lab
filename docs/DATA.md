# Market data

Every dataset carries a provenance record. The platform is explicit about what
it has and what it does not.

## Adapters

| Adapter | Asset classes | Granularity | Needs network | Notes |
|---|---|---|---|---|
| `synthetic` | any | any | no | Deterministic generated series. Always available. |
| `stooq` | US equities | daily only | yes | Free daily OHLCV. Refuses intraday requests. |
| `csv` | any | any | no | User-supplied file. Content hashed. |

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

- **Float and shares-outstanding data** need a fundamentals provider. The
  `float_proxy` feature returns null until a `float` column is supplied.
- **Premarket volume** needs an intraday provider with premarket bars.
- **News and catalysts** need a news provider.
- **Intraday equities** need a paid or keyed provider; `stooq` is daily only.

`MarketDataService.connection_status()` reports each source's availability and
whether it needs credentials, and the dashboard renders that honestly. A
missing source is shown as missing, never as zero coverage.

**Egress blocker (observed 2026-11-07):** from this build environment the free
sources are unreachable — `stooq.com` serves a JavaScript proof-of-work
challenge instead of CSV, and Yahoo Finance returns `HTTP 429`. The adapters are
implemented and unit-tested against their parsing logic, but genuine data could
not be fetched here. Fetch from an allowed egress or supply a licensed CSV.

## Paid providers

Paid providers (`polygon`, `alpha_vantage`, `finnhub`, `alpaca`, `databento`,
`massive`) are **not implemented** and are refused by `get_adapter`. Even if
implemented, `pal/data/budget.py` blocks any paid call unless the operator sets
`PAL_ALLOW_PAID_DATA=true` **and** a positive cap. Defaults: disabled, cap 0.
Every paid call would be recorded in `provider_usage`.

## Point-in-time universe

`pal/data/universe.py` records membership by date so delisted or renamed symbols
drop out of a historical universe. With no membership loaded, the platform states
plainly that the universe is the set of symbols with data and is therefore
survivorship-biased.

## Licensing

- `synthetic` — no market-data license applies; it is generated.
- `stooq` — free service; check its terms before any redistribution.
- `csv` — the user is responsible for having the right to use the data.

Do not redistribute vendor data through this platform without checking the
vendor's terms.
