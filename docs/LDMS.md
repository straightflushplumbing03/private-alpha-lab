# LDMS — Liquidity-to-Displacement Master Strategy

LDMS is a research module that combines the components a discretionary trader
would weigh into one rules-based, testable framework. It is not a single
strategy: it is three strategy families plus a scoring engine, a risk module and
an adaptive selection layer, all built on the existing discovery, backtest and
paper-trading machinery.

> Research only. LDMS produces signals, journal entries and simulated paper
> trades. There is no broker connection and no order-routing code.

## Concepts (`pal/ldms/concepts.py`)

Every detector is strictly causal: a value at bar `i` uses only bars up to `i`.

| Concept | Meaning |
|---|---|
| Confirmed swing | A pivot confirmed `right` bars later; usable only at confirmation, never at the pivot bar. |
| Liquidity sweep | Price trades beyond a known swing/level then closes back inside — a stop run. |
| Order block (OB) | The last opposite candle before a displacement leg, used as a supply/demand zone. |
| Fair value gap (FVG) | A three-candle imbalance; the untraded range can act as support/resistance. |
| Displacement | A candle whose body exceeds `k × ATR`, showing aggressive intent. |
| Break of structure (BOS) | A close beyond the last confirmed swing, continuing the current direction. |

Detectors are memoised on a content fingerprint so feature computation and the
look-ahead auditor stay fast without ever sharing results between different
frames.

## Strategy families (`pal/ldms/strategies.py`)

| Family | Setup |
|---|---|
| `ldms_sweep_reversal` | Sweep of liquidity, then reversal into the opposing FVG/VWAP. |
| `ldms_continuation` | Sweep/displacement in the trend direction, higher-timeframe aligned. |
| `ldms_compression_expansion` | Volatility compression, then expansion with displacement. |

Each family ships a long and a short variant (6 variants total). Ablation
variants (`ablation_variants()`) drop one component at a time (VWAP, RVOL, OB,
HTF, displacement) so the contribution of each part can be measured rather than
assumed.

## Entry, stop, target and reward/risk

Entries are rule-based feature masks. Stops and targets are **structural**: a
stop is anchored to the swept level or the far side of the order block, and a
target is anchored to the next opposing liquidity pool (the nearest confirmed
swing above/below). `StrategySpec` gained `stop_feature`, `target_feature` and
`min_reward_risk`; the backtest engine and the paper simulator both resolve
these levels and skip a trade when the level is missing, on the wrong side, or
below the minimum reward/risk.

## Scoring (`pal/ldms/scoring.py`)

A 100-point engine scores a setup and explains every award:

| Component | Points |
|---|---|
| HTF alignment | 15 |
| Liquidity sweep quality | 15 |
| Displacement + structure | 15 |
| FVG / OB confluence | 15 |
| VWAP confirmation | 10 |
| Relative volume | 15 |
| Relative strength | 5 |
| Verified catalyst | 10 |

A component that cannot be measured is reported as **missing** and scores zero —
never as a pass. Classifications: `A+` (>= 90), `A` (>= 80), `watchlist`
(>= 75), `reject` (< 75). `unweighted_rule_set()` provides an equal-weight
comparison so the weighting scheme itself can be challenged.

These weights and cutoffs are the constants in `pal/ldms/scoring.py`
(`DEFAULT_WEIGHTS`, `A_PLUS`, `A_CLASS`, `WATCHLIST`). That module is the
single source of truth for `pal/ranking/setups.py`. The code on Main had
drifted (A+ at 85, no A class, weights 15/15/20/15/10/10/10/5). PR #9 names
the 100-point score and does not state these numbers, so the table above was
kept and the code was brought back to it.

`A+` also requires the verified-catalyst award. A total that still reaches 90
without that award (the other weights sum to 90) is classified `A`. The same
rule is applied by the per-symbol ranker. `relative_volume` and
`relative_strength` are both listed by `score_setup` so an ablation can see
each one. The ranker counts only the higher award when both are positive.

The VWAP weight key is `vwap_confirmation`. `score_setup` records that
component as `vwap_confirmed`. The setup ranker treats the two names as the
same component.

## Risk (`pal/ldms/risk.py`)

`position_size` sizes by a fixed fractional risk and enforces a notional cap.
`check_trade` blocks a trade on low reward/risk, after consecutive losses, or
after the daily loss limit. Safe defaults: no averaging down, no widening
stops, no live routing.

## Selection (`pal/ldms/selection.py`)

`classify_environment` labels the regime (trend, sideways, volatility) and
`select_strategy` maps it to a family, or returns `NO_TRADE` when the
environment is unclear or the setup score is below the activation threshold.

## Signal journal (`pal/ldms/journal.py`)

Every LDMS setup is written to the append-only `ldms_signals` table — taken and
**skipped**. A skipped row records the reason (no structural stop, no target,
reward/risk below threshold). This is deliberate: it makes the "no trade" and
"rejected setup" decisions auditable research evidence instead of silent drops.

## Using it

```bash
# Variant list, glossary, live liquidity map, environment, setup score
python -m pal.cli ldms --variants
python -m pal.cli ldms --glossary
python -m pal.cli ldms --dataset 1 --map
python -m pal.cli ldms --dataset 1 --environment
python -m pal.cli ldms --dataset 1 --score

# Run the families through the existing discovery engine (chronological
# split, walk-forward, robustness, immutable persistence)
python -m pal.cli ldms --dataset 1 --run
python -m pal.cli ldms --dataset 1 --run --ablations

# Journal every setup, then paper-trade one variant (simulation only)
python -m pal.cli ldms --dataset 1 --journal
```

HTTP API (all authenticated): `GET /api/ldms`,
`GET /api/ldms/glossary`, `POST /api/ldms/run`, `POST /api/ldms/journal`,
`GET /api/ldms/journal`, `POST /api/ldms/paper`. The dashboard renders an LDMS
section with KPIs, variants, the score breakdown, the liquidity map and the
journal.

## What is honest about the numbers

- LDMS results on synthetic random-walk data are negative expectancy. That is
  the expected, honest outcome and is not hidden.
- The strict reward/risk gate rejects most setups; the journal keeps those
  rejections rather than deleting them.
- No historical result is fabricated, and in-sample figures are never presented
  as out-of-sample.
- When no `CatalystEvent` list is supplied, `verified_catalyst` is missing
  and scores zero. A verified, non-promotional event that is usable at the
  bar time satisfies it. An unverified event, a promotional event, or an
  event first seen after the bar does not.
