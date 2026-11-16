# PAL Quantum and the Edge Discovery engine

Research and paper only. The process has no live order path. Level 2 depth
was not purchased. Microstructure names in the feature library are OHLCV
proxies (range, volume, close location, VWAP), and the discovery report says so.

## What the machine does

1. **Data foundation.** Timestamps are parsed as UTC. Duplicate or backward
   timestamps fail the search. A QQQ bar is joined to NQ only with a backward
   as-of match. Gaps longer than three median bars are counted and left in
   place. Yahoo's free limits are part of the stored report: about 7 days of
   1-minute bars, 60 days of 2/5/15/30-minute bars, 730 days of 1-hour bars.
   Daily bars are multi-year. NQ from Yahoo is a continuous front month; rolls
   are not stitched.
2. **Edge Discovery.** A frozen catalogue builds atoms (feature × threshold)
   and pairs atoms from different families. Each definition is tested long and
   short at 5, 15, and 30 minutes and at a one-session horizon. A horizon the
   bar size cannot resolve is stored as a skip and is not given a p-value.
   Every tested trial is written to `quantum_trials`. Benjamini-Hochberg uses
   that tested count. Deflated Sharpe uses the same count. A shuffled-label
   rerun records how many trials would pass FDR under a null. Significance
   uses a non-overlapping grid of forward returns so a multi-bar label is not
   counted once per bar.
3. **Quantum.** The fusion step reads only trials with `selected` true: FDR
   q-value at or below 5%, positive training and validation expectancy after
   costs, at least 30 training trades, at least 10 validation trades,
   walk-forward positive in at least half the folds, and deflated Sharpe at
   least 0.5. Hand-written rules are not added because they were typed in.
4. **Out-of-sample.** The chronological test window is the OOS column. The
   locked holdout is scored after the pass flag is set and cannot change it.
5. **Forward paper.** A trial that passes the screen can enter a 60-session
   mark and a 90-session window. Finishing the window is a milestone. It does
   not validate the trial and it does not promote it. A forward expectancy
   that is non-positive after 8 trades, or that falls below half a positive
   backtest expectancy, retires the book. The hypothesis row stays.

Costs on the recorded search: 2 bp spread and 3 bp slippage per side, and
$0.005 commission per share per side. One share. Entry is the next bar's open.
Exit is the horizon close. Positions do not overlap.

## Schedule

No prompt, no order, free Yahoo only when `--fetch` is set.

```bash
python -m pal.quantum.schedule --dry-run
python -m pal.cli quantum discover --dataset 3
python -m pal.quantum.schedule --fetch --symbol QQQ --interval 5m \
  --start 2026-09-16 --end 2026-11-17
```

A weekday cron entry, after the cash close, is the same command with the
dataset or `--fetch` the operator wants. Paid adapters are refused.

The dashboard is `/quantum` (also linked as `/qqq`). The top-10 table is the
stored search when the database has one, otherwise the published file from
this run.

## Recorded search, 2026-11-16

Symbol QQQ, 5-minute bars, Yahoo Finance. Coverage
`2026-08-21 13:30:00+00:00` through `2026-11-13 20:55:00+00:00`. 4,680 bars,
60 cash sessions. NQ 5-minute bars matched backward on 81.67% of QQQ bars.
Lookahead violations: 0. Prior-day QQQ/SPY trend columns were attached from
daily Yahoo history beginning 2014-01-02. The catalogue was not truncated.

| Item | Value |
|---|---:|
| Definitions | 2,487 |
| Trials tested | 19,896 |
| Trials skipped | 0 |
| Passed the screen | 0 |
| FDR alpha | 0.05 |
| Shuffled-label FDR passes (mean of 2) | 0 |
| Search id | `disc_7ff8a7a909e0` |

**No trial passed.** Quantum has nothing to combine. The forward book was not
opened. A statistically defensible edge was not found. Sixty sessions is not
a multi-year sample, and the deflated Sharpe values below are about zero
because the search tested 19,896 trials.

The ten rows are the strongest in-sample t-statistics. They are not sorted by
out-of-sample profit. Failures stay in the list. Expectancy is dollars per
share after the costs above. Drawdown is the dollar peak-to-trough of that
one-share path.

| # | Condition | Side | Horizon | OOS trades | OOS expectancy | Profit factor | Win rate | Max DD | DSR | FDR q | Why it failed |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `vwap_deviation>=0.001 AND returns_1<=-0.001` | long | 30m | 11 | 0.2427 | 1.504 | 0.5455 | 3.07 | ~0 | 1 | Training p-value did not survive Benjamini-Hochberg. Validation expectancy was -0.196. Holdout expectancy was -1.092 on 19 trades. The positive test-window number was not a pass. |
| 2 | same condition | short | 30m | 11 | -1.693 | 0.0814 | 0.0909 | 16.86 | ~0 | 1 | Same condition, other side. Training p-value did not survive FDR. Test expectancy is negative. |
| 3 | `vwap_deviation>=0.0005 AND returns_1<=-0.001` | long | 30m | 15 | -0.0867 | 0.8598 | 0.4000 | 5.80 | ~0 | 1 | Training p-value did not survive FDR. Test expectancy is negative. Holdout expectancy -1.179 on 22 trades. |
| 4 | same condition | short | 30m | 15 | -1.363 | 0.1109 | 0.1333 | 19.59 | ~0 | 1 | Training p-value did not survive FDR. Test expectancy is negative. |
| 5 | `vwap_deviation>=0 AND returns_1<=-0.001` | long | 30m | 20 | -0.1870 | 0.7536 | 0.3500 | 10.10 | ~0 | 1 | Training p-value did not survive FDR. Validation expectancy -0.272 on 11 trades. Holdout expectancy -1.107 on 23 trades. |
| 6 | same condition | short | 30m | 20 | -1.260 | 0.1083 | 0.2000 | 24.70 | ~0 | 1 | Training p-value did not survive FDR. Test expectancy is negative. |
| 7 | `momentum_5<=-0.001 AND close_location>=0.7` | long | 30m | 35 | -0.4823 | 0.4385 | 0.3429 | 17.70 | ~0 | 1 | Training p-value did not survive FDR. Validation expectancy -0.904 on 31 trades. Holdout expectancy -1.416 on 32 trades. |
| 8 | same condition | short | 30m | 35 | -0.9531 | 0.1689 | 0.3143 | 35.29 | ~0 | 1 | Training p-value did not survive FDR. Test expectancy is negative. Holdout expectancy was +0.045 on 32 trades, which is not a pass. |
| 9 | `momentum_5>=0 AND returns_1<=-0.001` | long | 15m | 23 | -0.7170 | 0.1776 | 0.2174 | 17.41 | ~0 | 1 | Training p-value did not survive FDR. Validation expectancy -1.059 on 14 trades. |
| 10 | same condition | short | 15m | 23 | -0.7165 | 0.2107 | 0.1739 | 15.94 | ~0 | 1 | Training p-value did not survive FDR. Test and holdout expectancy are negative. |

Exact figures are in `pal/quantum/published_top10.json`. DSR for these ten
rows is between `2.3e-79` and `6.8e-186`.

## Options

No historical options chain was available. No options profit is claimed.

## What remains

A longer intraday history than Yahoo's free 60-day window, if the operator
later approves a paid consolidated feed. The screen itself does not need to
be loosened to use it. The forward window cannot start until a trial passes.
