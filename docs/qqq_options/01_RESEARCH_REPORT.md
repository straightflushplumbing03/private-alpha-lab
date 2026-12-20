# QQQ options momentum: research report

Generated 2026-12-01T05:45:49.958464+00:00 for the 2026-12-01 session.

**Study label: `SHADOW_UNDERLYING_PROXY`.** Every performance number below is an
underlying percentage move. It is **not** an option return. Option quotes
were unavailable, so no option P&L is reported anywhere in this document.

## Data actually used

- QQQ 5-minute bars: **4644**, covering 2026-09-04 to 2026-11-30
- QQQ 15-minute bars: **1548**
- Sessions studied: **60**

Yahoo caps 5-minute history at roughly 60 days, so this window is the honest limit of free intraday data. It is not the multi-year sample a durable conclusion would need.

## Signals found

Total: **254**

| Strategy | Signals |
|---|---|
| pullback5_trend15 | 94 |
| orb15_vwap_retest | 97 |
| vwap_reclaim_rejection | 63 |

## Shadow outcomes (underlying proxy)

- Trades: **254**
- Win rate: **0.3636**
- Expectancy: **-0.049%** per trade
- Average winner: +0.237%, average loser: -0.213%

| Strategy | Trades | Expectancy | Win rate |
|---|---|---|---|
| orb15_vwap_retest | 97 | -0.085% | 0.2917 |
| pullback5_trend15 | 94 | -0.037% | 0.3936 |
| vwap_reclaim_rejection | 63 | -0.010% | 0.4286 |

## Validation

**Verdict: rejected**
- no strategy cleared FDR on the training slice
- holdout expectancy is not positive
- walk-forward positive in only 2/8 folds
- positive in only 0/3 months

| Strategy | n | mean | t | p | q (FDR) | PF | DSR |
|---|---|---|---|---|---|---|---|
| orb15_vwap_retest | 53 | -0.070% | -2.492 | 0.013139170234178543 | 0.0394 | 0.3917 | 0.0 |
| vwap_reclaim_rejection | 30 | -0.037% | -0.7948 | 0.43073181235281965 | 0.6461 | 0.6785 | 0.0 |
| pullback5_trend15 | 43 | +0.002% | 0.0666 | 0.9472225982270512 | 0.9472 | 1.0308 | 0.0 |

Holdout (scored once): n=64, mean=-0.107%, positive=False

Walk-forward folds positive: 2/8

## Parameter stability

Positive across 0/4 parameter sets. Stable: **False**

| Parameter set | Trades | Mean |
|---|---|---|
| rvol>=1.2 | 133 | -0.060% |
| rvol>=1.5 | 96 | -0.085% |
| rvol>=1.8 | 77 | -0.090% |
| rvol>=2.2 | 58 | -0.096% |

## Profitability

**cannot_claim** — study is in shadow mode on underlying prices only; option profitability requires real option fills
