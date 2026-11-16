# Mission

Private Alpha Lab is a private quantitative **research** platform for US
equities and futures. It discovers candidate strategies, backtests them with
realistic costs, validates them out of sample, ranks them, and paper-trades
the survivors. There is no broker connection and no order-routing code.
Nothing here is investment advice, and no historical result is guaranteed.

The screening criteria below are hypotheses to test, not proven edges.

## Research universe

From the README:

**Equities (small-cap momentum / reversal):** price $0.50–$5, float under
25M, relative volume ≥ 2x, premarket volume ≥ 1M, news catalysts, tight
spreads. Larger-cap stocks are also researched for alternative setups.

**Futures:** MNQ, MES, NQ, ES — intraday and swing opportunities studied
separately.

## Priority order

From `docs/NEXT_PHASE_ROADMAP.md` (audit date 2026-11-13).

The brief's order is: reliable historical and live market-data infrastructure
first, then strategy validation, then continuous paper trading. The roadmap's
phases, in the order that document lists them, are:

1. Immediate — close out Phase 2 and repair the audit's findings.
2. Phase A — historical data foundation (highest priority).
3. Phase B — live data and continuous paper trading.
4. Phase C — strategy validation and ranking hardening.
5. Phase D — small-cap and futures research programs (data-dependent).

The recommended next milestone in that document is Phase A, item 1: a real
point-in-time universe file.

## Out of scope

From `docs/STATUS.md`:

- Live order routing. It does not exist and must not be added.
- Paid data subscriptions or paid services without approval.

## Standing rules

From `docs/NEXT_PHASE_ROADMAP.md`:

- No profitability claim without independent, out-of-sample evidence. Report
  failures and keep every experiment.
- No secrets in the repo. Keys live in the environment.
- Branch and pull request only. The owner reviews and merges.
- No live order routing, and no paid data or service without explicit owner
  approval.
- This repository stays standalone. Do not import code, configuration, credentials, or infrastructure from any other project.

## Owner decisions (2026-11-15)

- A free Alpaca market-data key is approved.
- 8-K-only catalysts are OK for now.
- An A+ setup requires a verified catalyst.
- LDMS is the name used in PR #9: "Liquidity-to-Displacement Master Strategy".
  Pending owner confirmation.
