# Original research run — 2026-11-16

Research and paper only. No orders were placed. No live-trading switch exists in this repository, and none was added. Validation thresholds were not lowered. `validated()` still treats `fails_out_of_sample`, `unprofitable_after_costs`, `insufficient_sample`, `thin_oos`, and `robustness_disqualified` as disqualifying.

A **keeper** requires `validated()`, locked-holdout expectancy strictly above 0, and robustness `robust` or `moderate`. **Promotion** additionally requires that keeper result on at least two symbols, deflated Sharpe at least 0.5 on each, an in-sample expectancy bootstrap interval whose low end is above 0, search PBO at most 0.20, and a Monte Carlo profit probability of at least 0.95. Those rules were written in `pal/backtest/selection.py` before this run.

**Promotion result: None. No strategy passed the promotion rule.**

Code constant `PROMOTED_STRATEGY_KEY` is `None`.

## Counts

| Item | Value |
|---|---:|
| Hypotheses in `original_library()` | 26 |
| Experiments in the promotion search | 859 |
| Replication experiments stored afterward | 8 |
| Experiments in the database after the replication | 867 |
| Datasets fetched | 54 succeeded, 0 failed |
| Rows passing `validated()` | 40 |
| Keepers | 11 |
| Promotable strategies | 0 |
| Global trial count used for the second DSR | 859 |

## Data

Source: Yahoo Finance via the repo's yfinance adapter. No paid subscription. No Alpaca IEX key was present, so premarket volume is Yahoo extended-hours volume only, which is not the consolidated tape.

Universe is the names whose last Yahoo daily close on the screen download was inside $0.50–$5 and whose 21-session average volume cleared the stated floor. Listings that died before the screen date are absent. This is not point-in-time membership. Volume floor applied: 1,000,000. Names kept: 16 of 63 that passed.

Second screen: US listings on NMS, NYQ, ASE, NGM, or NCM, last price $0.50–$5, total shares outstanding under 50 million, average volume over 300,000. This is current shares outstanding, not historical float, and it is not a point-in-time universe. Names kept: 12 of 80 returned.

Low-float screen:

- VEEA: price=4.49, avg_vol=8258966, shares_outstanding=4071515, exchange=NCM
- TCRT: price=1.63, avg_vol=7552035, shares_outstanding=4208359, exchange=NCM
- XHLD: price=0.7638, avg_vol=7356232, shares_outstanding=15456679, exchange=NCM
- WETO: price=0.6087, avg_vol=7308356, shares_outstanding=14897999, exchange=NCM
- TNON: price=1.41, avg_vol=6440210, shares_outstanding=2688735, exchange=NCM
- YMAT: price=1.06, avg_vol=6138781, shares_outstanding=3301474, exchange=NCM
- STAK: price=1.54, avg_vol=4471053, shares_outstanding=10010349, exchange=NCM
- VCIG: price=3.76, avg_vol=4377603, shares_outstanding=535619, exchange=NCM
- WORX: price=1.23, avg_vol=3832340, shares_outstanding=1387099, exchange=NCM
- TENX: price=1.62, avg_vol=3726462, shares_outstanding=45536448, exchange=NCM
- SAIQ: price=3.08, avg_vol=3414129, shares_outstanding=16818772, exchange=NCM
- WBUY: price=0.5299, avg_vol=3031962, shares_outstanding=5202808, exchange=NCM

Daily window requested: 2015-01-01 to 2026-11-17. Hourly window requested: 2024-11-16 to 2026-11-17. 5-minute premarket probe requested: 2026-09-16 to 2026-11-17. Yahoo can return a different span than requested; the stored provenance is authoritative and is summarised below.

Small-cap screen (current snapshot):

- PLUG: last=1.1100000143051147, vol21=53652676, asof=2026-11-13
- OPEN: last=1.190000057220459, vol21=35982714, asof=2026-11-13
- NIO: last=2.9000000953674316, vol21=33478443, asof=2026-11-13
- BTBT: last=0.6620000004768372, vol21=26948529, asof=2026-11-13
- INO: last=1.4299999475479126, vol21=26218624, asof=2026-11-13
- AUR: last=4.210000038146973, vol21=25843019, asof=2026-11-13
- ABEV: last=2.759999990463257, vol21=25694129, asof=2026-11-13
- EOSE: last=1.909999966621399, vol21=25368200, asof=2026-11-13
- AMC: last=3.25, vol21=22863019, asof=2026-11-13
- MPT: last=1.6699999570846558, vol21=22096290, asof=2026-11-13
- BTE: last=4.349999904632568, vol21=19537824, asof=2026-11-13
- GGB: last=4.400000095367432, vol21=19189062, asof=2026-11-13
- SOUN: last=3.490000009536743, vol21=17472586, asof=2026-11-13
- QS: last=3.680000066757202, vol21=16154543, asof=2026-11-13
- SBS: last=4.920000076293945, vol21=15129943, asof=2026-11-13
- ARRY: last=4.840000152587891, vol21=12466167, asof=2026-11-13

Fetch failures:

- none

Coverage samples (first and last stored bar, row count) are in `docs/original-research-2026-11-16.json` under `fetches`.

Known limits, unchanged by this run:

- Equity float, when requested, is the current Yahoo value stamped on every bar. It is not point-in-time. Experiments that read `float_below_25m` or `float_below_50m` record `float not point-in-time`.
- Futures prices are Yahoo's continuous front-month series. Rolls are not stitched.
- 5-minute history is short (Yahoo's free cap is about 60 days).
- No delisted-price feed and no point-in-time membership file. Survivorship bias remains.
- Position size is one share or one contract. Expectancy is per unit after the stored cost model (spread, slippage, and commission). Sub-$5 names use the wider floor in `equity_cost_model`. Large caps at or above $5 use 2 bp spread and 3 bp slippage per side.

## A. The original strategy discovered

None. No strategy passed the promotion rule. The research set contains 26 pre-specified hypotheses. They stay in the library as runnable research hypotheses. None was copied forward into the default campaign as a promoted edge.

## B. Why a strategy might have an edge

Each hypothesis states a mechanism in `pal/strategies/original.py` (`hypothesis_cards`). Mechanisms are not evidence. The runs below are the evidence. Where a row is positive in sample and fails the holdout, the robustness battery, or the deflated Sharpe, the mechanism did not survive.

## C. Exact entry and exit rules

The rules are the `StrategySpec` entries in `pal/strategies/original.py`. They are versioned by config hash when an experiment is stored. No threshold was changed after seeing results.

## D. Preferred market and stock conditions

The owner's scanner was tested as five nested rules on the same daily histories: ungated momentum, the 10–80% band, the band plus 2x relative volume, that rule plus a $0.50–$5 price and a 25M float cap, and the same with a 50M float cap. Daily relative volume is volume versus the prior 20 sessions, not an opening print. The float cap uses current float.

Threshold summary (a symbol is "comparable" when both the ungated rule and the gated rule have at least 10 out-of-sample trades):

```
{
  "orig_momo_band_10_80": {
    "symbols_with_any_is_trades": 38,
    "symbols_comparable": 19,
    "symbols_oos_better_than_ungated": 9,
    "validated": 2,
    "keepers": 0
  },
  "orig_momo_band_rvol": {
    "symbols_with_any_is_trades": 34,
    "symbols_comparable": 1,
    "symbols_oos_better_than_ungated": 0,
    "validated": 0,
    "keepers": 0
  },
  "orig_momo_sub5_float25": {
    "symbols_with_any_is_trades": 2,
    "symbols_comparable": 0,
    "symbols_oos_better_than_ungated": 0,
    "validated": 0,
    "keepers": 0
  },
  "orig_momo_sub5_float50": {
    "symbols_with_any_is_trades": 2,
    "symbols_comparable": 0,
    "symbols_oos_better_than_ungated": 0,
    "validated": 0,
    "keepers": 0
  }
}
```

The 10–80% band beat the ungated rule out of sample on 9 of 19 comparable symbols and produced 0 keepers. Adding 2x daily relative volume left one symbol with enough out-of-sample trades to compare, and that symbol was not better. The float caps produced in-sample trades on 2 symbols (one trade each, both negative on the holdout) and 0 keepers.

The liquid $0.50–$5 screen does not intersect the float cap. Current Yahoo float on those 16 names runs from 140,129,036 (ARRY) to 4,042,511,221 (ABEV). A second screen of listed names with current shares outstanding under 50 million did find current floats under 25 million (for example VEEA 1,582,044, TCRT 1,203,629, WORX 73,369). Even there, the full conjunction of a 10–80% momentum band, 2x relative volume, a $0.50–$5 print, and the float cap almost never lined up. The thresholds were not shown to improve results. They mostly removed trades. Float on every one of these rows is the current value, not a point-in-time share count.

## E. Backtest period and dataset sources

Yahoo Finance, windows above. 54 datasets stored, 0 fetch failures. Costs and the train/validation/test/holdout split (50/20/15/15, purge 5) are the platform defaults. Walk-forward, parameter perturbation, the adversarial robustness battery, regime attribution, bootstrap intervals, and deflated Sharpe are the discovery engine's, on every candidate. PBO is CSCV on the pre-holdout bar-return matrix of each campaign. Monte Carlo is a 1,000-path reshuffle of the stored trades, which exclude the locked holdout.

## F. Number of trades tested

See the per-strategy rollup. In-sample, out-of-sample, and holdout trade counts are stored separately. A blank or zero means the rule did not trade that segment.

## G–I. Win rate, expectancy, profit factor, Sharpe, drawdown

Reported per stored experiment in the JSON. Keepers, if any, are listed here with IS / OOS / holdout as trades, win rate, profit factor, expectancy. Sharpe in the platform metric is the per-trade Sharpe used by the deflated Sharpe, not an annualized asset Sharpe. Sortino below is the mean stored-trade percentage return divided by downside deviation, on the non-holdout trades.

Keepers (11):

- AMD 1d `orig_momo_ungated` evidence=robust_out_of_sample robustness=robust IS 116/0.422414/1.135678/0.100776 OOS 26/0.384615/1.243060/1.104615 holdout 43/0.465116/6.368837 maxDD_IS 19.900000 DSR 0.000000 globalDSR 0.000000 PBO 0.323800 sortino 0.177394 flags=overfit_risk
- MSFT 1d `orig_momo_ungated` evidence=out_of_sample robustness=moderate IS 63/0.380952/1.138156/0.245873 OOS 19/0.473684/1.268018/1.677368 holdout 16/0.500000/5.856250 maxDD_IS 34.110000 DSR 0.000000 globalDSR 0.000000 PBO 0.479200 sortino 0.192831 flags=overfit_risk
- AAPL 1d `eq_largecap_trend_momentum` evidence=robust_out_of_sample robustness=robust IS 59/0.423729/1.398804/0.440847 OOS 18/0.444444/1.486268/1.839444 holdout 15/0.466667/1.098000 maxDD_IS 26.220000 DSR 0.003840 globalDSR 0.000000 PBO 0.158600 sortino 0.395629 flags=overfit_risk
- AAPL 1d `orig_momo_ungated` evidence=robust_out_of_sample robustness=robust IS 59/0.508475/1.604425/0.791695 OOS 17/0.529412/1.673655/2.532941 holdout 20/0.450000/0.677000 maxDD_IS 30.780000 DSR 0.525499 globalDSR 0.000000 PBO 0.158600 sortino 0.552102 flags=no_major_flags
- AAPL 1d `orig_rs_acceleration` evidence=out_of_sample robustness=moderate IS 56/0.589286/2.093878/0.335000 OOS 24/0.541667/1.048116/0.094167 holdout 16/0.500000/0.178750 maxDD_IS 6.070000 DSR 0.685292 globalDSR 0.000000 PBO 0.158600 sortino 0.509249 flags=no_major_flags
- QQQ 1d `eq_relative_strength_leader` evidence=robust_out_of_sample robustness=robust IS 83/0.493976/1.444872/0.710241 OOS 29/0.413793/1.369069/1.539655 holdout 24/0.416667/5.960000 maxDD_IS 27.190000 DSR 0.000000 globalDSR 0.000000 PBO 0.130600 sortino 0.318380 flags=overfit_risk
- QQQ 1d `eq_largecap_trend_momentum` evidence=robust_out_of_sample robustness=robust IS 54/0.462963/1.549113/1.180185 OOS 20/0.450000/1.774998/4.910000 holdout 19/0.421053/3.609474 maxDD_IS 59.590000 DSR 0.005717 globalDSR 0.000000 PBO 0.130600 sortino 0.481471 flags=overfit_risk
- QQQ 1d `orig_momo_ungated` evidence=out_of_sample robustness=moderate IS 50/0.580000/2.450503/2.277000 OOS 18/0.611111/1.861325/3.547222 holdout 18/0.444444/3.645556 maxDD_IS 19.060000 DSR 0.927184 globalDSR 0.000596 PBO 0.130600 sortino 0.526862 flags=no_major_flags
- QQQ 1d `orig_rs_acceleration` evidence=robust_out_of_sample robustness=robust IS 67/0.492537/1.364139/0.334030 OOS 21/0.571429/1.199050/0.538571 holdout 23/0.695652/2.602174 maxDD_IS 12.340000 DSR 0.000000 globalDSR 0.000000 PBO 0.130600 sortino 0.270445 flags=overfit_risk
- SPY 1d `orig_momo_ungated` evidence=robust_out_of_sample robustness=robust IS 47/0.574468/1.537981/1.264255 OOS 19/0.578947/2.226092/4.224211 holdout 16/0.375000/3.137500 maxDD_IS 18.990000 DSR 0.000331 globalDSR 0.000000 PBO 0.489800 sortino 0.338469 flags=overfit_risk
- SPY 1d `eq_largecap_trend_momentum` evidence=robust_out_of_sample robustness=robust IS 48/0.375000/1.246720/0.724792 OOS 13/0.461538/4.327322/9.367692 holdout 23/0.434783/2.323043 maxDD_IS 31.310000 DSR 0.000000 globalDSR 0.000000 PBO 0.489800 sortino 0.302763 flags=overfit_risk

`validated()` rows that are not keepers: 29.

## J. Results after commissions and slippage

Every experiment uses `cost_for`, which selects the equity tier from the training-sample median price and dollar volume, or the futures default for MNQ and MES. The robustness battery re-runs at 1.5x, 2x, and 3x spread and slippage. A strategy whose sign flips there is not robust. Net expectancy and profit factor above are after those base costs. Commission is the per-unit commission in the stored cost model, charged on entry and exit.

## K. Out-of-sample results

The test segment is the platform's out-of-sample window. Holdout is a further locked slice and is not used to choose, tune, or build the PBO matrix. Positive OOS expectancy with a non-positive holdout is not a keeper.

## L. Walk-forward results

`oos_consistency.fraction_positive_oos` on each experiment is the fraction of walk-forward test folds with positive expectancy. It is stored on every completed row and included in the JSON.

## M. Monte Carlo and robustness

PBO across campaigns with a numeric result: n=48, min=0.025400, median=0.412200, max=0.962800.

Premarket probe, maximum causal session-cumulative premarket volume observed on the free Yahoo extended-hours feed: 0. On this pull the extended-hours bars exist, and their volume is zero, while regular-session volume on the same files is not. The 1,000,000-share gate was not lowered. Alpaca IEX was not available in this environment, so the earlier local observation that IEX premarket volume stayed under 1,000,000 was not re-measured here. Detail:

```
[
  {
    "symbol": "PLUG",
    "rows": 10787,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 3656,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 2890757484.0
  },
  {
    "symbol": "OPEN",
    "rows": 10259,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 3140,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 1817036601.0
  },
  {
    "symbol": "NIO",
    "rows": 10471,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 3383,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 1917414383.0
  },
  {
    "symbol": "BTBT",
    "rows": 9003,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 2358,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 1514766916.0
  },
  {
    "symbol": "INO",
    "rows": 7720,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 1775,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 577513456.0
  },
  {
    "symbol": "AUR",
    "rows": 8602,
    "coverage_start": "2026-08-21T08:00:00Z",
    "coverage_end": "2026-11-14T00:55:00Z",
    "max_cumulative_premarket": 0.0,
    "bars_with_premarket_volume": 0,
    "premarket_bars": 2155,
    "max_raw_volume_on_premarket_bars": 0.0,
    "regular_session_volume": 1461984988.0
  }
]
```

Monte Carlo profit probabilities for keeper rows are in the keeper lines (`monte_carlo` in JSON). The reshuffle assumes independent trades. The block-bootstrap interval on expectancy is the platform's `expectancy_ci_low` / `expectancy_ci_high`.

## N. Known weaknesses and failure conditions

- No point-in-time float, no delisted tape, no membership history.
- Yahoo adjusted prices are unverified. Futures rolls are unstitched.
- Premarket volume on this feed is not consolidated volume. Prior local work with Alpaca IEX, which is also not the consolidated tape, saw a maximum of about 512,000 premarket shares over 60 days. This run's Yahoo figure is the one in the probe above.
- One-share sizing ignores capacity. A dollar edge on a $1 stock is not the same economic bet as a dollar edge on a $400 stock; `avg_return_pct` is the comparable field.
- The global deflated Sharpe uses the full stored trial count and will call almost any single winner a selection artifact. That is intentional.
- Daily relative volume is not the scanner's intraday relative volume.

## O. Comparison against benchmark strategies

`eq_largecap_trend_momentum` and `eq_relative_strength_leader` ran inside every equity-daily campaign, so they share that campaign's trial count. `fut_vwap_reversion` ran inside every futures-intraday campaign. Their rows are in the JSON under those keys. They are benchmarks, not new discoveries.

On this run the large-cap trend benchmark was a keeper on AAPL, QQQ, and SPY daily, and relative strength was a keeper on QQQ daily only. Every one of those rows has deflated Sharpe at or near 0 and an in-sample expectancy interval that crosses below 0. They fail the promotion rule. The same QQQ and AAPL trend rows match the trade counts and holdout expectancies stored in the 2026-11-15 longer backtest (QQQ holdout expectancy 3.609473684210527 on 19 trades; AAPL 1.0980000000000003 on 15 trades; SPY 2.3230434782608684 on 23 trades). Matching an old row is a data check, not a new edge.

### Prior local round 3, checked here

A local round on 2026-11-15 (1,152 experiments, Alpaca IEX available on that machine) reported two keepers, both QQQ daily variants of trend plus relative strength with a 200-bar filter (`eq_trend_rs_ma200` and the same rule plus a quiet SPY regime). Walk-forward was 10 of 15 folds positive. Deflated Sharpe was about 0.002 to 0.004 at 12 trials. The rule did not generalize to IWM or DIA, and it failed on 1-hour bars. Lowering the premarket gate to 100k, 250k, or 500k IEX shares produced trades and 0 validated rows. A relative-volume plus 3% gap rule validated on CDE and IREN 1-hour bars and then lost on the locked holdout.

This environment has no Alpaca key, so the IEX gate result was not re-measured. Yahoo extended-hours 5-minute bars were re-measured: thousands of premarket bars per name, maximum raw volume on those bars 0, while regular-session volume on the same files is in the billions of shares. The 1,000,000-share gate had nothing to fire on. It was not lowered.

The QQQ rule itself was re-run here as `repl_trend_rs_ma200` (same entry, exit, 5% stop, 10% target, 120-bar hold). It is labeled a replication and was not part of the 26-hypothesis promotion search. Eight experiments were stored after the 859-row table, for 867 total.

| Symbol | Interval | IS trades / expectancy | OOS trades / expectancy | Holdout trades / expectancy | Robustness | Walk-forward fraction | DSR | Trials |
|---|---|---|---|---|---|---|---|---:|
| QQQ | 1d | 53 / 0.8839622641509435 | 18 / 4.378333333333333 | 19 / 3.9494736842105267 | robust | 0.6667 | 0.000003 | 22 |
| IWM | 1d | 44 / -0.33000000000000007 | 11 / 1.5445454545454544 | 14 / -0.6592857142857144 | disqualified | 0.5333 | 0.0 | 22 |
| DIA | 1d | 47 / 0.3644680851063829 | 17 / -1.6570588235294117 | 12 / 2.9916666666666667 | disqualified | 0.4 | 0.000001 at 22 trials | 1 stored, 22 used for the comparable DSR |
| SPY | 1d | 45 / -0.5388888888888889 | 18 / -0.8800000000000001 | 21 / -0.54 | disqualified | 0.5333 | 0.0 | 22 |
| QQQ | 1h | 44 / 0.7729545454545456 | 11 / 4.550000000000001 | 10 / -1.832 | fragile | 0.4667 | 0.014658 | 5 |
| SPY | 1h | 46 / -0.3880434782608694 | 13 / -2.436923076923077 | 8 / -2.31875 | disqualified | 0.4 | 0.0 | 5 |
| IWM | 1h | 38 / -0.39973684210526317 | 14 / -0.5549999999999999 | 7 / -1.2785714285714285 | disqualified | 0.2667 | 0.0 | 5 |
| DIA | 1h | 42 / -0.8757142857142856 | 20 / -1.6310000000000002 | 6 / -2.0233333333333334 | disqualified | 0.2 | 0.0 | 1 |

QQQ daily matches the prior row exactly, including the 10/15 walk-forward fraction. Deflated Sharpe at the 22 trials already stored on that dataset is 0.000003. IWM daily and DIA daily match the prior in-sample, out-of-sample, and holdout expectancies. DIA's stored deflated Sharpe is 1.0 only because that dataset had no earlier trials; recomputed at 22 trials it is 0.000001, and at the 859-experiment grid it is 0.0. SPY daily was run against a QQQ benchmark, so relative strength can be positive; it still lost in sample, out of sample, and on the holdout. The 1-hour files here are the regular session from 2024-11-18 through 2026-11-13 (about 3,463 bars), shorter than the prior 1-hour pull. On that shorter window QQQ 1-hour is positive in sample and out of sample and negative on the holdout, with a fragile robustness verdict. It is not a keeper.

The replication agrees with the prior report: one QQQ daily point estimate, no generalization, deflated Sharpe indistinguishable from selection. It was not promoted.

## P. Implementation status in Private Alpha Lab

The hypotheses are registered, versioned when an experiment stores them, and runnable:

- `python -m pal.cli campaign --dataset N --research-set equity_daily` (also `equity_intraday`, `premarket`, `futures_intraday`)
- `python -m pal.cli experiment --dataset N --strategy orig_panic_gap_reclaim`
- `python -m pal.cli paper --dataset N --strategy <key>` replays any hypothesis. The paper dropdown labels research hypotheses as not validated.

No strategy was promoted into the default campaign pool. `PROMOTED_STRATEGY_KEY` remains `None`. Live trading was not added. The dashboard paper path is still a simulation.

## Q. Tests

`python3 -m pytest tests/ -q` on 2026-11-16: 436 collected, 435 passed, 1 skipped, exit code 0. The skip is the existing live-catalyst test. New tests cover the 26 hypothesis cards, look-ahead on the new features, the float-gate label, CSCV on a known signal and on noise, the promotion rule, and the labeled replication. The default library was not enlarged, so existing campaign tests still run the previous strategy pool.

## R. Remaining limitations and next research priorities

A consolidated premarket tape, a point-in-time float series, and a survivorship-safe membership file are the data gaps that block the small-cap scanner hypotheses. Until those exist, a passing backtest on current float or on Yahoo extended hours would not be evidence. The next useful test of any daily hypothesis that looked less weak is a forward paper session on new bars, with the same costs, without refitting. Refitting on the holdout would spend the only untouched sample.

## Per-strategy rollup

```
[
  {
    "strategy_key": "eq_largecap_trend_momentum",
    "runs": 39,
    "with_is_trades": 39,
    "validated": 10,
    "keepers": 3,
    "evidence": {
      "failed_out_of_sample": 25,
      "in_sample_only": 1,
      "out_of_sample": 9,
      "robust_out_of_sample": 4
    },
    "robustness": {
      "disqualified": 25,
      "moderate": 3,
      "fragile": 7,
      "robust": 4
    }
  },
  {
    "strategy_key": "eq_relative_strength_leader",
    "runs": 39,
    "with_is_trades": 39,
    "validated": 5,
    "keepers": 1,
    "evidence": {
      "failed_out_of_sample": 30,
      "in_sample_only": 2,
      "out_of_sample": 5,
      "robust_out_of_sample": 2
    },
    "robustness": {
      "fragile": 7,
      "disqualified": 29,
      "robust": 2,
      "moderate": 1
    }
  },
  {
    "strategy_key": "fut_vwap_reversion",
    "runs": 2,
    "with_is_trades": 2,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 2
    },
    "robustness": {
      "disqualified": 2
    }
  },
  {
    "strategy_key": "orig_capitulation_dryup",
    "runs": 39,
    "with_is_trades": 27,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 12,
      "failed_out_of_sample": 8,
      "in_sample_only": 10,
      "out_of_sample": 9
    },
    "robustness": {
      "disqualified": 25,
      "fragile": 14
    }
  },
  {
    "strategy_key": "orig_clv_persistence",
    "runs": 39,
    "with_is_trades": 33,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "in_sample_only": 3,
      "none": 6,
      "out_of_sample": 9,
      "failed_out_of_sample": 21
    },
    "robustness": {
      "moderate": 3,
      "disqualified": 28,
      "fragile": 8
    }
  },
  {
    "strategy_key": "orig_compression_breakout",
    "runs": 39,
    "with_is_trades": 32,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "in_sample_only": 17,
      "out_of_sample": 5,
      "failed_out_of_sample": 10,
      "none": 7
    },
    "robustness": {
      "disqualified": 25,
      "fragile": 14
    }
  },
  {
    "strategy_key": "orig_drawdown_pullback",
    "runs": 39,
    "with_is_trades": 30,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 9,
      "in_sample_only": 9,
      "failed_out_of_sample": 12,
      "out_of_sample": 7,
      "robust_out_of_sample": 2
    },
    "robustness": {
      "disqualified": 31,
      "fragile": 4,
      "robust": 2,
      "moderate": 2
    }
  },
  {
    "strategy_key": "orig_failed_gap_fade",
    "runs": 39,
    "with_is_trades": 36,
    "validated": 3,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 21,
      "none": 3,
      "out_of_sample": 10,
      "in_sample_only": 5
    },
    "robustness": {
      "disqualified": 26,
      "moderate": 1,
      "fragile": 12
    }
  },
  {
    "strategy_key": "orig_failed_high_reversal",
    "runs": 39,
    "with_is_trades": 35,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "in_sample_only": 12,
      "failed_out_of_sample": 18,
      "none": 4,
      "out_of_sample": 5
    },
    "robustness": {
      "fragile": 11,
      "disqualified": 28
    }
  },
  {
    "strategy_key": "orig_friday_down_monday",
    "runs": 39,
    "with_is_trades": 32,
    "validated": 3,
    "keepers": 0,
    "evidence": {
      "none": 7,
      "out_of_sample": 7,
      "failed_out_of_sample": 22,
      "in_sample_only": 3
    },
    "robustness": {
      "disqualified": 32,
      "fragile": 7
    }
  },
  {
    "strategy_key": "orig_fut_sweep_displacement",
    "runs": 2,
    "with_is_trades": 2,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 2
    },
    "robustness": {
      "disqualified": 2
    }
  },
  {
    "strategy_key": "orig_fut_vwap_lowvol_fade",
    "runs": 2,
    "with_is_trades": 2,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "out_of_sample": 1,
      "failed_out_of_sample": 1
    },
    "robustness": {
      "disqualified": 2
    }
  },
  {
    "strategy_key": "orig_higher_low_demand",
    "runs": 39,
    "with_is_trades": 39,
    "validated": 1,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 29,
      "out_of_sample": 10
    },
    "robustness": {
      "disqualified": 31,
      "fragile": 8
    }
  },
  {
    "strategy_key": "orig_laggard_catchup",
    "runs": 39,
    "with_is_trades": 30,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 9,
      "failed_out_of_sample": 18,
      "in_sample_only": 2,
      "out_of_sample": 10
    },
    "robustness": {
      "disqualified": 27,
      "fragile": 11,
      "moderate": 1
    }
  },
  {
    "strategy_key": "orig_last_hour_reversal",
    "runs": 7,
    "with_is_trades": 7,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 6,
      "in_sample_only": 1
    },
    "robustness": {
      "disqualified": 6,
      "fragile": 1
    }
  },
  {
    "strategy_key": "orig_momo_band_10_80",
    "runs": 39,
    "with_is_trades": 38,
    "validated": 2,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 21,
      "none": 1,
      "in_sample_only": 1,
      "out_of_sample": 15,
      "robust_out_of_sample": 1
    },
    "robustness": {
      "disqualified": 28,
      "fragile": 8,
      "robust": 1,
      "moderate": 2
    }
  },
  {
    "strategy_key": "orig_momo_band_rvol",
    "runs": 39,
    "with_is_trades": 34,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 18,
      "none": 5,
      "in_sample_only": 4,
      "out_of_sample": 11,
      "robust_out_of_sample": 1
    },
    "robustness": {
      "disqualified": 21,
      "fragile": 16,
      "robust": 1,
      "moderate": 1
    }
  },
  {
    "strategy_key": "orig_momo_sub5_float25",
    "runs": 39,
    "with_is_trades": 2,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 37,
      "in_sample_only": 2
    },
    "robustness": {
      "disqualified": 38,
      "fragile": 1
    }
  },
  {
    "strategy_key": "orig_momo_sub5_float50",
    "runs": 39,
    "with_is_trades": 2,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 37,
      "in_sample_only": 2
    },
    "robustness": {
      "disqualified": 37,
      "fragile": 2
    }
  },
  {
    "strategy_key": "orig_momo_ungated",
    "runs": 39,
    "with_is_trades": 38,
    "validated": 9,
    "keepers": 5,
    "evidence": {
      "failed_out_of_sample": 24,
      "none": 1,
      "in_sample_only": 1,
      "out_of_sample": 8,
      "robust_out_of_sample": 5
    },
    "robustness": {
      "disqualified": 26,
      "fragile": 6,
      "robust": 5,
      "moderate": 2
    }
  },
  {
    "strategy_key": "orig_nr7_expansion",
    "runs": 39,
    "with_is_trades": 35,
    "validated": 1,
    "keepers": 0,
    "evidence": {
      "none": 4,
      "in_sample_only": 4,
      "failed_out_of_sample": 22,
      "out_of_sample": 9
    },
    "robustness": {
      "fragile": 8,
      "disqualified": 28,
      "moderate": 3
    }
  },
  {
    "strategy_key": "orig_or_fail_holds_vwap",
    "runs": 7,
    "with_is_trades": 7,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 7
    },
    "robustness": {
      "disqualified": 6,
      "fragile": 1
    }
  },
  {
    "strategy_key": "orig_panic_gap_reclaim",
    "runs": 39,
    "with_is_trades": 30,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 9,
      "failed_out_of_sample": 14,
      "in_sample_only": 11,
      "out_of_sample": 5
    },
    "robustness": {
      "disqualified": 25,
      "fragile": 14
    }
  },
  {
    "strategy_key": "orig_premarket_rvol_momo",
    "runs": 6,
    "with_is_trades": 0,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 6
    },
    "robustness": {
      "disqualified": 6
    }
  },
  {
    "strategy_key": "orig_rs_acceleration",
    "runs": 39,
    "with_is_trades": 39,
    "validated": 4,
    "keepers": 2,
    "evidence": {
      "out_of_sample": 11,
      "failed_out_of_sample": 24,
      "in_sample_only": 2,
      "robust_out_of_sample": 2
    },
    "robustness": {
      "disqualified": 25,
      "fragile": 11,
      "robust": 2,
      "moderate": 1
    }
  },
  {
    "strategy_key": "orig_sweep_displacement",
    "runs": 7,
    "with_is_trades": 7,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "out_of_sample": 3,
      "failed_out_of_sample": 4
    },
    "robustness": {
      "disqualified": 5,
      "fragile": 2
    }
  },
  {
    "strategy_key": "orig_tom_in_trend",
    "runs": 39,
    "with_is_trades": 30,
    "validated": 2,
    "keepers": 0,
    "evidence": {
      "none": 9,
      "out_of_sample": 6,
      "failed_out_of_sample": 20,
      "in_sample_only": 4
    },
    "robustness": {
      "disqualified": 31,
      "fragile": 7,
      "moderate": 1
    }
  },
  {
    "strategy_key": "orig_vol_spike_fade",
    "runs": 39,
    "with_is_trades": 20,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "none": 19,
      "failed_out_of_sample": 3,
      "in_sample_only": 15,
      "out_of_sample": 2
    },
    "robustness": {
      "disqualified": 28,
      "fragile": 8,
      "moderate": 3
    }
  },
  {
    "strategy_key": "orig_vwap_lowvol_fade",
    "runs": 7,
    "with_is_trades": 6,
    "validated": 0,
    "keepers": 0,
    "evidence": {
      "failed_out_of_sample": 4,
      "in_sample_only": 2,
      "none": 1
    },
    "robustness": {
      "disqualified": 5,
      "fragile": 2
    }
  }
]
```

## Highest platform scores (not a promotion)

- AMZN 1d `eq_largecap_trend_momentum` evidence=robust_out_of_sample robustness=robust IS 69/0.550725/1.819145/0.918986 OOS 26/0.538462/2.119833/2.271538 holdout 19/0.315789/-1.652632 maxDD_IS 29.790000 DSR 0.999463 globalDSR 0.064189 PBO 0.106000 sortino 0.532094 flags=no_major_flags
- QQQ 1d `orig_momo_ungated` evidence=out_of_sample robustness=moderate IS 50/0.580000/2.450503/2.277000 OOS 18/0.611111/1.861325/3.547222 holdout 18/0.444444/3.645556 maxDD_IS 19.060000 DSR 0.927184 globalDSR 0.000596 PBO 0.130600 sortino 0.526862 flags=no_major_flags
- AAPL 1d `orig_momo_band_rvol` evidence=out_of_sample robustness=moderate IS 5/0.800000/25.079545/4.238000 OOS 2/0.500000/1.889397/5.830000 holdout 0/0.000000/0.000000 maxDD_IS 0.880000 DSR 0.760894 globalDSR 0.310787 PBO 0.158600 sortino 2.846213 flags=insufficient_sample,thin_oos
- AAPL 1d `orig_momo_band_10_80` evidence=robust_out_of_sample robustness=robust IS 27/0.555556/2.006390/1.400000 OOS 4/0.750000/7.373609/10.022500 holdout 7/0.428571/-2.334286 maxDD_IS 14.820000 DSR 0.250580 globalDSR 0.000001 PBO 0.158600 sortino 0.634913 flags=insufficient_sample,thin_oos,regime_concentrated
- QS 1d `orig_failed_high_reversal` evidence=out_of_sample robustness=fragile IS 2/1.000000/inf/0.750000 OOS 2/0.500000/8.333333/0.110000 holdout 1/1.000000/0.090000 maxDD_IS 0.000000 DSR 0.674517 globalDSR 0.000000 PBO 0.325000 sortino 3.425798 flags=insufficient_sample,thin_oos,robustness_fragile
- QQQ 1d `orig_laggard_catchup` evidence=out_of_sample robustness=fragile IS 4/1.000000/inf/2.132500 OOS 1/1.000000/inf/10.920000 holdout 2/0.500000/7.605000 maxDD_IS 0.000000 DSR 0.918996 globalDSR 0.776785 PBO 0.130600 sortino 4.144835 flags=insufficient_sample,thin_oos,robustness_fragile
- AAPL 1d `orig_momo_ungated` evidence=robust_out_of_sample robustness=robust IS 59/0.508475/1.604425/0.791695 OOS 17/0.529412/1.673655/2.532941 holdout 20/0.450000/0.677000 maxDD_IS 30.780000 DSR 0.525499 globalDSR 0.000000 PBO 0.158600 sortino 0.552102 flags=no_major_flags
- AMZN 1d `orig_momo_ungated` evidence=robust_out_of_sample robustness=robust IS 74/0.540541/1.342497/0.521892 OOS 24/0.583333/1.743385/1.744167 holdout 24/0.375000/-3.541250 maxDD_IS 29.660000 DSR 0.741766 globalDSR 0.000000 PBO 0.106000 sortino 0.360032 flags=no_major_flags

## Promotion checks

```
[
  {
    "strategy_key": "eq_largecap_trend_momentum",
    "promotable": false,
    "keeper_symbols": 3,
    "min_dsr": 0.0,
    "min_ci_low": -2.070197916666667,
    "max_pbo": 0.4898,
    "min_mc_prob": 0.893,
    "symbols": [
      "AAPL",
      "QQQ",
      "SPY"
    ]
  },
  {
    "strategy_key": "eq_relative_strength_leader",
    "promotable": false,
    "keeper_symbols": 1
  },
  {
    "strategy_key": "fut_vwap_reversion",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_capitulation_dryup",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_clv_persistence",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_compression_breakout",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_drawdown_pullback",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_failed_gap_fade",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_failed_high_reversal",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_friday_down_monday",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_fut_sweep_displacement",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_fut_vwap_lowvol_fade",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_higher_low_demand",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_laggard_catchup",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_last_hour_reversal",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_momo_band_10_80",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_momo_band_rvol",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_momo_sub5_float25",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_momo_sub5_float50",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_momo_ungated",
    "promotable": false,
    "keeper_symbols": 5,
    "min_dsr": 0.0,
    "min_ci_low": -1.0614444444444446,
    "max_pbo": 0.4898,
    "min_mc_prob": 0.728,
    "symbols": [
      "AMD",
      "MSFT",
      "AAPL",
      "QQQ",
      "SPY"
    ]
  },
  {
    "strategy_key": "orig_nr7_expansion",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_or_fail_holds_vwap",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_panic_gap_reclaim",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_premarket_rvol_momo",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_rs_acceleration",
    "promotable": false,
    "keeper_symbols": 2,
    "min_dsr": 0.0,
    "min_ci_low": -0.38926492537313434,
    "max_pbo": 0.1586,
    "min_mc_prob": 0.932,
    "symbols": [
      "AAPL",
      "QQQ"
    ]
  },
  {
    "strategy_key": "orig_sweep_displacement",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_tom_in_trend",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_vol_spike_fade",
    "promotable": false,
    "keeper_symbols": 0
  },
  {
    "strategy_key": "orig_vwap_lowvol_fade",
    "promotable": false,
    "keeper_symbols": 0
  }
]
```
