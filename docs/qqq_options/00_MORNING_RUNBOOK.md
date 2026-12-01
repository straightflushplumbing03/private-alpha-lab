# QQQ options momentum: morning runbook

Prepared for the **2026-12-01** US session. All times are Pacific.

## What this does and does not do

It produces a **paper** signal (CALL, PUT or NO TRADE) for QQQ. It does not place
orders, does not connect to a broker, and cannot be configured to. There is no
order-routing code in this repository.

As of the last measured run, the free option snapshot returned **zero tradable
contracts** (bid and ask both zero on almost every strike). That means the
scanner runs in **shadow mode**: it reports the direction and the setup, and it
says plainly that an option P&L cannot be measured. It does not invent a premium.

## Before the open: 06:00 PT

```bash
cd /workspace/project
pip install -r requirements.txt          # only if the environment is fresh

# 1. Premarket readiness for the session
python -m pal.cli qqq-options readiness --session 2026-12-01 --text
```

Read the output. Three things decide the morning:

| Line | Meaning |
|---|---|
| `0DTE option chain` status | whether the session is a listed expiry |
| `no tradable option contract` blocker | shadow mode: no option fill is possible |
| `remaining loss budget` | the $50 daily cap, less anything already realised |

## 06:30 PT: the open

Do nothing. The first fifteen minutes build the opening range. The scanner is
built to refuse entries inside that window, and a test enforces it.

## 06:45 PT: evaluate

```bash
python -m pal.cli qqq-options scan --session 2026-12-01 \
  --record docs/qqq_options/2026-12-01_decisions.csv
```

Each line is a decision:

```
[2026-12-01 06:52 PT] CALL  orb15_vwap_retest: confirmation 2/2 agree; no tradable
    option contract (bid/ask zero or missing); signal recorded in shadow mode, no
    option price invented
    setup: opening-range breakout above 658.30 on 11.0x volume; VWAP retest held...
```

`NO TRADE` is a normal, expected outcome. Nothing is forced.

## Risk limits

| Limit | Value |
|---|---|
| Paper account | $5,000 |
| Maximum daily loss | $50 |
| Maximum risk per trade | $25 |

The per-trade cap is checked against the contract's real ask multiplied by 100.
If that exceeds $25, the trade is refused and the reason names the number. When
no premium exists, the cap is reported as **not applicable**, never as satisfied.

## Re-running the research

```bash
python -m pal.cli qqq-options study --out docs/qqq_options
```

Writes four files to `docs/qqq_options/`:

- `01_RESEARCH_REPORT.md` — signals, shadow outcomes, validation verdict
- `02_PREMARKET_READINESS.md` — inputs, blockers, risk limits
- `03_DATA_LIMITATIONS.md` — what is missing and why it matters
- `run_result.json`, `shadow_trades.csv` — the raw record

## Reading the research report honestly

The study is labelled `SHADOW_UNDERLYING_PROXY`. Every performance figure is an
**underlying percentage move**, not an option return. The last run found:

- 254 signals over 60 sessions,
- shadow expectancy **negative**,
- validation **rejected** (FDR, holdout, walk-forward and regime gates all failed),
- parameter stability **not stable**.

That is the honest result. It is not a reason to trade these setups, and it is
not a reason to tune them until a positive number appears on the same data. A
positive result would need real option quotes over a longer sample, held out
before the search began.
