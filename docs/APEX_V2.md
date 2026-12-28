# APEX V2 — PAL early-breakout engine

APEX V2 is a research-only ranking layer over `pal.scanner`. It does not
replace the scanner or the pre-breakout discovery/tournament research. It
accepts caller-supplied OHLCV frames, uses the existing scanner's causal
snapshot for float, premarket volume, relative volume, VWAP, momentum and
moving averages, then adds short-term consolidation and resistance context.

## Use

```python
from pal.apex import ApexV2Engine

engine = ApexV2Engine()
result = engine.scan(
    frames={"ABCD": bars},
    metadata={
        "ABCD": {
            "catalyst": True,       # caller must verify and timestamp the source
            "insider_buying": False # caller must verify the filing/source
        }
    },
    as_of="2026-12-28T14:30:00Z",
)
print(result.to_dict())
```

Frames require the PAL OHLCV schema (`ts, open, high, low, close, volume`).
Timestamps are interpreted as UTC. The as-of cutoff is applied before both
scanner measurements and APEX's consolidation/resistance calculations.

## Score (100 points)

| Input | Points | Full-credit rule |
|---|---:|---|
| Price | 5 | $0.50–$5.00 |
| Float | 15 | Under 25M shares |
| Relative volume | 20 | At least 2x |
| Premarket volume | 15 | At least 1M shares |
| Momentum | 10 | +10% to +80% vs prior regular close |
| VWAP | 10 | Last price above VWAP |
| Trend | 10 | Price > EMA 9 > EMA 20 |
| Consolidation | 5 | Last 10-bar range <= 5% |
| Resistance | 5 | Within 3% of, or above, prior 20-bar high |
| Catalyst | 3 | Caller-supplied verified flag |
| Insider buying | 2 | Caller-supplied verified flag |

Unknown inputs are marked `missing`, excluded from confidence coverage, and
never treated as a measured zero. Scores remain raw points out of 100; the
confidence field reports the percentage of score weight supported by measured
inputs. Catalyst and insider flags are not fetched or independently verified
by APEX.

Grades: ELITE >=90, A+ >=80, WATCH >=70. A row is a surfaced candidate only
when the underlying scanner says it is eligible, the APEX score is at least
70, and measured-input coverage is at least 70%.

## Data and safety limits

- APEX V2 does not fetch market data. Feed it bars already loaded by PAL or
  another approved provider.
- Float may be a current value rather than point-in-time. Check the snapshot's
  float source and limitations before relying on it.
- Premarket volume, relative volume and VWAP quality depend on the source and
  interval of the supplied bars.
- No live trading, broker SDK, order routing, or automated execution exists.
- A score is a screening/ranking heuristic, not a probability of profit or a
  claim that a breakout will occur.
