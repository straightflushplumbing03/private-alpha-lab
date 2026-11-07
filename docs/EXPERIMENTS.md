# Experiment methodology

An experiment is one strategy (at one version) tested against one dataset. The
platform records every experiment it runs, including the ones that never
produced a trade.

## What every experiment records

| Field | Meaning |
|---|---|
| `run_id` | unique identifier, e.g. `exp_1a2b3c4d` |
| `strategy_key`, `strategy_version` | exact configuration tested |
| `dataset_id` | the dataset, whose provenance is stored separately |
| `params` | entry/exit rules, stops, hold limits |
| `split` | train / validation / test index ranges |
| `costs` | commission, spread, slippage assumptions |
| `metrics` | in-sample metrics (see below) |
| `oos_metrics` | out-of-sample metrics on the untouched test period |
| `deflated` | multiple-testing adjustment and OOS consistency |
| `status` | `completed` or `no_trades` |

### Metrics computed

- Win rate
- Average winner and average loser
- Gross profit, gross loss, profit factor
- Expectancy (net of costs) and expectancy as a percentage of price
- Maximum drawdown (absolute and as a fraction of equity)
- Trade count
- Bootstrap confidence interval on expectancy
- t-statistic and p-value for the mean return

### Out-of-sample and multiple testing

- **Chronological split.** Data is split into train / validation / test by
  position in time. The test period is never used to choose a strategy.
- **Walk-forward folds.** Rolling train/test windows confirm the result is not
  an artefact of one split.
- **Bonferroni correction.** The p-value is multiplied by the number of trials.
- **Deflated Sharpe ratio.** The observed Sharpe is compared against the Sharpe
  you would expect from the best of N random trials, given the number of trials
  and the sample length.
- **OOS consistency.** The fraction of walk-forward folds that stayed positive.

## Pattern discovery

`pal/discovery/patterns.py` searches for feature combinations that predict
forward returns:

- **Single features**: for each registered feature, a high-quantile threshold
  is chosen, the forward-return lift above the base rate is measured, and a
  p-value is computed and corrected for the number of features tested.
- **Combinations**: pairs of features are combined (both conditions must hold)
  and the same lift/p-value machinery is applied, corrected for the number of
  pairs tested.
- **Comparison**: the engine reports whether combinations beat the best single
  feature, so an obvious one-feature effect is not dressed up as a discovery.

Results are ranked by absolute lift, and the corrected p-value makes the cost
of multiple testing explicit. A large lift with a corrected p-value near 1 is
not evidence.

## Honesty rules

1. Failed and no-trade experiments are stored, never deleted.
2. In-sample and out-of-sample results are reported separately and labelled.
3. Every dataset states its provenance and limitations; synthetic data is
   labelled synthetic.
4. A strategy is only called "validated" when it passes the out-of-sample bar
   in `pal/ranking`. That set is frequently empty, and the dashboard says so
   plainly rather than showing a misleading winner.

## Reproducibility

- The synthetic adapter is deterministic, so the demo pipeline reproduces
  exactly.
- Strategy configurations are versioned in `strategy_versions`; an experiment
  references the exact version it ran.
- Datasets store their source, coverage and content hash (for CSV uploads).
