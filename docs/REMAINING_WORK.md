# Private Alpha Lab — Remaining Work

**Audit date:** 2026-11-13
**Companion to:** `CURRENT_STATUS.md` (what exists), `DATA_REQUIREMENTS.md` (what
data is missing), `NEXT_PHASE_ROADMAP.md` (what to build next).

Every item is classified by the five states the audit brief requests. Evidence is
a file/test/command, not an intention.

Legend: **[CV]** completed & verified · **[IU]** implemented but unverified ·
**[PI]** partially implemented · **[NI]** not implemented · **[BL]** blocked by
missing data or credentials.

**Update 2026-11-15:** session clocks, prior-session features, campaign
thresholds, vacuous binary conditions, cumulative premarket volume, the sub-$5
cost tier, and the non-point-in-time float warning landed in
`tests/test_session_correctness.py`. Sections 3, 4, 7 and 10 below describe the
state after that pass. The historical audit text elsewhere in this file is the
2026-11-13 snapshot.

---

## 1. Point-in-time stock universes

- **[PI]** `pal/data/universe.py` — membership rows are `(symbol, effective_from,
  effective_to)`; `as_of()` filters correctly. CSV import + validation real.
- **[PI]** `pal/data/edgar_universe.py` — EDGAR-derived identity/activity
  universe (delisted/bankrupt/acquired). Verified live: 10,405 securities; a
  delisted filer resolves.
- **[BL]** No **licensed index membership** (S&P/Russell). The platform returns
  "every symbol it has data for" when nothing is loaded and labels it
  survivorship-biased. Closing this needs a paid PIT membership file.
- Evidence: `tests/test_universe_pit.py` (15 tests).
- **Missing test:** `tests/test_universe_pit.py` references a `test_edgar_live.py`
  integration test that does not exist. Add it (marked `live`) or remove the
  reference.

## 2. Delisted stock and ticker-change handling

- **[CV]** Identity: CIK-anchored `SecurityMaster.resolve(sym, as_of)` returns
  the binding whose window contains the date; reused tickers resolve correctly;
  `in_window: false` when none matches (no silent guess).
- **[CV]** Inactive filers captured with `former_names` and `last_filing`.
- **[BL]** No **delisted price history**. Yahoo/Stooq return zero rows for
  delisted tickers (verified live: TWTR, LEHMQ). EDGAR gives identity, not OHLCV.
- Evidence: `tests/test_data_foundation.py` (17 tests); live probes above.

## 3. Historical float data

- **[PI]** `yfinance_adapter._fetch_float()` fetches the **current** float and
  applies it to **every** bar; the adapter records an explicit limitation string
  saying so (verified in the `datasets.limitations` column).
- **[PI]** Any backtest or paper run that reads `float_proxy` or `float_rotation`
  from a column that is not marked `float_point_in_time` records
  `float not point-in-time` on the result (`pal/data/float_pit.py`). The run is
  not refused, because synthetic and Yahoo frames still need to execute.
- **[NI]** Point-in-time float / shares-outstanding history. `coverage.py` lists
  it as unavailable from free sources. Storing a dated series needs a bar-schema
  change, which this pass left alone.
- Evidence: `tests/test_yfinance.py::test_float_flag_attaches_current_float_and_warns_it_is_not_pit`;
  `tests/test_features.py::test_float_proxy_is_nan_without_float_column`;
  `tests/test_session_correctness.py::test_backtest_marks_a_float_that_is_not_point_in_time`.

## 4. Premarket and intraday data

- **[PI]** `pal/data/intraday.py` is a **planner** (session grid + free-source
  cap), not a fetcher. Session windows now come from `pal/data/sessions.py`
  on the America/New_York clock (DST and 13:00 early closes). Holidays prefer
  `exchange_calendars` (XNYS / CMES) and fall back to the bounded list when
  that package is absent. It is still not a licensed exchange calendar.
- **[PI]** `yfinance` keeps per-bar `premarket_volume` (0 outside 04:00–09:30
  New York) and adds `premarket_volume_cum`, the running premarket total for
  the session as of that bar. The `premarket_volume` feature recomputes that
  cumulative from the per-bar column after a round trip through SQLite, because
  the cumulative column is not a stored bar field.
- **[BL]** Long intraday history: 1m ≈ 30 days, coarser ≈ 60 days, hourly ≈ 730
  days. Verified: a 59-day 1m request returns `satisfiable_free: false` and the
  earliest free date.
- Evidence: `tests/test_intraday.py` (8 tests);
  `tests/test_yfinance.py::test_premarket_flag_tags_extended_hours_volume`;
  `tests/test_session_correctness.py` (DST windows, early close, cumulative premarket).

## 5. Historical catalysts and news

- **[PI]** `pal/catalyst` detects filings (EDGAR acceptance time), recent
  yfinance headlines, and current Nasdaq/NYSE halts. See `pal/catalyst/README.md`.
  Tests: `tests/test_catalyst.py` (offline; the live probe is skipped unless
  `PAL_CATALYST_LIVE=1`).
- **[BL]** Still no historical headline archive. yfinance is recent and
  unofficial. Halt feeds are current lists, not a history. Phrase rules miss
  paraphrases. A paid news archive is still required for historical headlines.

## 6. Futures contract roll handling

- **[CV]** Roll mechanics: three splice methods (`unadjusted`, `back_ratio`,
  `back_difference`), overlap rejection, roll-artifact quantification.
- **[PI]** `roll_schedule()` is explicitly an approximation (fixed days before
  the third Friday), not a licensed CME roll calendar.
- **[BL]** No free **per-contract** data source. The free path returns only a
  pre-spliced continuous front-month series; honest continuous construction needs
  user-supplied per-contract CSVs.
- Evidence: `tests/test_continuous.py` (12), `tests/test_futures_regimes.py` (10).

## 7. Realistic execution costs and slippage

- **[CV]** `pal/backtest/costs.py` — per-side spread+slippage fraction, tick
  rounding, commission; wired into the backtest engine and the paper simulator.
- **[PI]** Large-cap equities stay on `EQUITY_DEFAULT` (2 bps spread + 3 bps
  slippage). Names under $5 use `equity_cost_model`: a floor of 10 bps spread
  and 25 bps slippage per side, wider under $2 and under $1, and wider again
  when median dollar volume is under $500k. `ResearchService` picks the tier
  from the training-sample median price. Futures stay on `FUTURES_DEFAULT`.
- **[PI]** Costs are still a parametric tier, not an order-book or participation
  model. No borrow or financing cost.
- Evidence: `tests/test_backtest.py::test_apply_fill_buy_pays_up_sell_receives_less`;
  `tests/test_robustness.py::test_higher_costs_never_improve_expectancy`;
  `tests/test_session_correctness.py::test_sub_five_dollar_costs_scale_and_large_caps_stay_put`.

## 8. Walk-forward and out-of-sample validation

- **[CV]** Strictly chronological train/validation/test/**locked holdout** with
  purge; walk-forward folds with embargo; Bonferroni-adjusted p-values; Deflated
  Sharpe Ratio; parameter-sensitivity report.
- **[CV]** Holdout evaluated once, never used for selection. (This audit *fixed*
  a leak where the robustness probe read the holdout — see `CURRENT_STATUS.md` §7.)
- **[PI]** Walk-forward folds re-run the **same** spec; they are stability checks,
  not per-fold parameter re-fitting.
- Evidence: `tests/test_backtest.py` (split/purge/WF/DSR tests, 19 total).

## 9. Continuous paper trading

- **[CV]** **Historical replay** (`PaperTrader`): next-bar-open fills,
  stops/targets, persisted to `paper_runs`/`paper_orders`.
- **[CV]** **Forward observation** (`ForwardObserver`): consumes a bar feed,
  records *hypothetical* signals/fills, MAE/MFE, missed fills, in
  `forward_observations`.
- **[NI]** No **live market-data feed** and no **scheduler/daemon**: `observe()`
  runs when invoked and returns. "Continuous" is not yet continuous.
- **[NI]** `ForwardObserver` has no stop-loss/take-profit/max-hold handling
  (only signal exit or end-of-series), unlike the replay simulator.
- **[BL]** No broker/order path — by design; must stay that way.
- Evidence: `tests/test_paper_ranking.py` (14), `tests/test_hardening.py`
  (forward tests), `tests/test_safety_invariants.py` (no-network / no-broker).

## 10. Strategy discovery engine

- **[CV]** Candidate generation from data-derived feature quantiles. Campaign
  quantiles are fit on `training_frame` only, so editing holdout rows does not
  move a threshold. Each experiment runs the full validation stack and persists
  **all** candidates (failures included, never deleted).
- **[CV]** Sparse 0/1 flags no longer become `>= 0` (true on every bar) or an
  exit of `<= 1` (also true on every bar). Binary entries are `== 1` and exits
  are `== 0`. A condition that matches every finite value is dropped.
- **[CV]** `run_single_experiment` deflates with the number of distinct strategy
  keys already stored for that dataset, including the run itself. The first
  pre-specified run on a fresh dataset stays at one trial.
- **[CV]** Pattern discovery compares single features vs pairs with Bonferroni
  adjustment, and it skips the same vacuous binary masks.
- **[PI]** Combination search is bounded to **pairs** in practice
  (`discover_combinations` builds only `itertools.combinations(..., 2)` despite a
  `max_features` argument mentioning triples). Feature search covers the built-in
  registry only; no arbitrary expression synthesis. `discover_patterns` still
  measures the frame it is given; it does not apply the campaign split.
- Evidence: `tests/test_discovery.py` (10), `tests/test_robustness.py`,
  `tests/test_session_correctness.py` (holdout thresholds, vacuous flags, trial count).

## 11. Stock scanner / screener

- **[NI]** **Does not exist.** No module, no CLI command, no reference beyond one
  unrelated comment. If a live scanner (the brief's Module list §2) is wanted, it
  is net-new work.

## 12. Repository and process hygiene

- **[CV]** **PR #5 merged** on 2026-11-13 (`Main` → `2fe92be4`). Phase 2
  data-foundation work (security master, ingestion manifest, coverage report,
  intraday planner, `fetch --path`, dashboard surfacing) is now on `Main`.
- **[NI]** Two audit-doc reference gaps: no `test_edgar_live.py` (see §1).
- **[CV]** No secrets committed; `.gitignore` correct; working tree clean.

---

## Priority view

**Fix before anything else (cheap, high value):**

1. **~~Merge PR #5~~ DONE** — merged 2026-11-13. The next land-the-work item is
   **merge PR #6** (this audit: four docs + two fixes + two regression tests).
2. **Add the missing `test_edgar_live.py`** or delete the dangling reference.

**Highest-value build work (see `NEXT_PHASE_ROADMAP.md`):**

3. **Real point-in-time universe data** — the single biggest research-quality
   gap; without it every small-cap result is survivorship-biased.
4. **Delisted / historical price data** — needed for both small-cap research and
   honest backtests over long horizons.
5. **A live market-data feed + scheduler** to make paper trading actually
   continuous.
6. **News/catalyst ingestion** — currently entirely absent.
