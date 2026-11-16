# US equities scanner

Research screen for the small-cap momentum universe. It ranks symbols and
records, for each one, which filters and signals passed or failed and why.
It does not place orders, and it does not turn on live trading.

```bash
python -m pal.cli scan --symbols ABCD
python -m pal.cli scan --universe-as-of 2024-06-04 --as-of 2024-06-04T14:00:00Z
python -m pal.cli scan --json
```

From Python, with bars you already have (no database, no network):

```python
from pal.scanner import ScannerConfig, ScannerEngine

engine = ScannerEngine(ScannerConfig())
result = engine.scan(frames={"ABCD": frame})
```

`frame` uses the platform bar columns: `ts`, `open`, `high`, `low`, `close`,
`volume`, plus optional `float`, `premarket_volume`, `bid`/`ask` (or
`spread`). Timestamps are UTC. A naive `as_of` is read as UTC.

Stored bars go through `MarketDataService.load_frame`. The service path is
also `ResearchService.scan_market(...)`, which is what the CLI calls. When
several datasets share a symbol, the one with the latest `coverage_end` is
used. Futures datasets are left out unless you name the symbol or the dataset
id. Pass `universe_as_of` to keep only point-in-time members; with no
membership loaded, that request scans nobody and the result says so.

`as_of` drops every later bar before any measurement.

## Sessions

Clock times are America/New_York, so EDT and EST both land on the right
session. Premarket is 04:00–09:30, the regular open is 09:30, and the regular
close is 16:00, or 13:00 on an early close. After-hours runs until 20:00, or
until 17:00 after an early close. Weekends and exchange holidays are closed.
`python -m pal.cli session` prints the phase of the current clock, including
premarket before the open. A bar timestamped exactly 00:00 UTC is a daily bar
for that UTC date (the way Yahoo and the CSV adapter store daily bars), not
midnight in New York.

## Score

Gate checks (the filters) that passed or failed form a 0–100 score, weighted
by `weight`. Skipped and pending checks are left out of that ratio. Bonus
signals add their weight when they pass and add nothing when they do not, so
a missing confirmation does not punish the name. Informational signals are
reported and do not move the score. A symbol is eligible when every enabled
required check passed or was explicitly skipped. Results are ordered by
eligibility, then score, then symbol.

If an enabled check cannot run because its input is absent, the symbol is
**degraded** and `missing_inputs` names those checks. The flag does not change
eligibility unless `strict_missing` is on (default off). Strict mode is how a
small-cap screen refuses a match that has no float or no premarket volume.
Freshness with no `as_of` does not count: that check does not apply.
`PAL_SCAN_STRICT_MISSING=true` turns strict mode on.

`--preset equity-smallcap` is that strict screen (float is required; quote and
structure checks are off). `--preset equity-liquid` keeps price above $5 and
relative volume, and turns the small-cap inputs off. There is no futures
preset; this scanner has no futures-only checks.

```bash
python -m pal.cli scan --save
python -m pal.cli scan --preset equity-smallcap --save
python -m pal.cli scan-history
```

`--save` appends the run and each symbol to `scans` / `scan_results`. Those
tables are append-only. A scan without `--save` is not stored.

## Defaults

| Check | Kind | Mode | Missing | Score | Rule |
|---|---|---|---|---|---|
| Price | filter | required | fail | gate | last close in **[$0.50, $5.00]** |
| Float | filter | preferred | skip | gate | shares float **under 25,000,000**. Missing float is not a zero and does not exclude |
| Premarket volume | filter | required | fail | gate | **> 1,000,000** shares. Sum of premarket-session volume, or a repeated daily column if there are no premarket bars |
| Relative volume | filter | required | fail | gate | **>= 2x**. See the baseline below |
| Momentum | filter | required | fail | gate | percent change from the prior regular close in **[10, 80]** |
| Spread | filter | preferred | skip | gate | spread **<= $0.05 and <= 2% of mid**. Skipped when the frame has no quote |
| Freshness | filter | required | skip | gate | last bar within **15 minutes** of `as_of`. Skipped when `as_of` is omitted |
| VWAP reclaim | signal | preferred | skip | bonus +5 | library `vwap_reclaim` on the scan date, still at or above VWAP |
| VWAP rejection | signal | preferred | skip | info | library `vwap_rejection`, reported only |
| Moving average | signal | preferred | skip | bonus +5 | close above the **9 and 20 EMA**, and 9 above 20 |
| Prior-day high | signal | preferred | skip | bonus +5 | last close **strictly above** the prior regular-session high |
| Opening range | signal | preferred | skip | bonus +5 | **15-minute** regular-session range; latest close above its high |

Every row can be turned off, switched between `required` and `preferred`,
reweighted, and given a different missing-data policy (`fail` or `skip`).

Pending signals (the opening range has not finished) do not change the score.
A required check that is still pending blocks eligibility.

## Relative volume

`prior_session_average` (the default): today's premarket-plus-regular volume
through the as-of bar, divided by the mean regular-session volume of up to 20
prior trade dates. The scan date is not part of the average. One prior
session is enough; fewer than requested is a warning, not a failure. This
ratio is **not** scaled by how much of the day has elapsed.

`trailing_bars`: last bar's volume divided by the trailing N-bar mean,
current bar included. N defaults to 20, which is `pal.features.rel_volume`.

## What is reused, and what is not

* VWAP deviation, reclaim and rejection come from `pal.features`. A flag that
  fires only because the UTC date rolled (the feature resets there) is
  ignored. The library feature itself is still reported on the snapshot.
* Float is `pal.features.float_proxy` (the `float` column, or missing).
* The library's `premarket_volume` feature echoes the column on each bar, so
  the last regular-session bar is often 0. The scanner instead sums bars
  whose New York clock is in the premarket, and falls back to the column when
  those bars are absent.
* `pal.features.opening_range_breakout` flags a new running high of the
  session. The scanner's opening range is the first 5, 15 or 30 minutes (any
  positive width) after 09:30 ET. A bar spacing wider than the window is
  reported as missing rather than guessed.
* Moving averages are computed on the supplied bars (EMA `adjust=False`, or
  SMA). They are not registered as features, because adding to the feature
  registry would change discovery's default feature set.

## Configuration

Environment variables override the defaults, using the same boolean tokens as
the rest of the platform (`1/true/yes/on`, `0/false/no/off`). A JSON object
with the same shape as `ScannerConfig.to_dict()` overrides those in turn:

```bash
PAL_SCAN_PRICE_MIN=1 PAL_SCAN_RVOL_MIN=3 python -m pal.cli scan --config scan.json
```

Common keys, per section: `PAL_SCAN_<SECTION>_{ENABLED,MODE,WEIGHT,MISSING,SCORE_MODE}`.
Section names include `PRICE`, `FLOAT`, `PREMARKET`, `RVOL`, `MOMENTUM`,
`SPREAD`, `FRESHNESS`, `VWAP_RECLAIM`, `VWAP_REJECTION`, `MA`, `PDH`, `ORB`.
Thresholds include `PAL_SCAN_PRICE_MIN`, `PAL_SCAN_PRICE_MAX`,
`PAL_SCAN_FLOAT_MAX`, `PAL_SCAN_PREMARKET_MIN`, `PAL_SCAN_RVOL_MIN`,
`PAL_SCAN_RVOL_BASELINE` (`prior_session_average` or `trailing_bars`),
`PAL_SCAN_RVOL_LOOKBACK`, `PAL_SCAN_MOMENTUM_MIN`, `PAL_SCAN_MOMENTUM_MAX`,
`PAL_SCAN_SPREAD_ABS`, `PAL_SCAN_SPREAD_PCT` (fraction of mid),
`PAL_SCAN_ORB_WINDOW`, `PAL_SCAN_MA_PERIODS` (`9,20`),
`PAL_SCAN_FRESHNESS_MINUTES`, `PAL_SCAN_STRICT_MISSING`.

In a mapping, the float section is `float_shares` (`float` is accepted as an
alias). Unknown keys raise.

## Data the scan cannot invent

* Point-in-time float. A missing column is skipped under the default policy
  and the symbol is marked degraded. Strict mode, or the equity-smallcap
  preset, refuses to call that a match.
* Quotes. Without `bid`/`ask` on the bars, the spread check uses an Alpaca
  IEX quote when both Alpaca keys are set, and skips when they are not.
* Float. Without a `float` column, the float check uses the Finnhub free
  profile when `FINNHUB_API_KEY` is set (free float if the payload has it,
  otherwise shares outstanding, labelled on the snapshot). It skips when
  the key is unset.
* Premarket volume, when the bars are regular-session only and carry no
  column. That required check then fails closed, with the reason on the row.
* Catalysts as a scan filter. `pal.catalyst` detects filings, recent headlines,
  and halts on its own; this scanner does not call it.
* A full intraday history. The opening range needs bars at least as fine as
  the window.

A scan is stored only when you pass `--save` (or `scan_market(..., save=True)`).
The saved rows cannot be updated or deleted.
