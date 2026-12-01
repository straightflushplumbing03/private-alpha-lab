# Premarket readiness: 2026-12-01

**shadow mode: signals can be produced, option fills cannot be priced**

| Input | Status | Detail |
|---|---|---|
| QQQ intraday 5m/15m bars | available | Yahoo serves 5m/15m bars for roughly the last 60 days; the session must fall inside that window or the scanner has no bars. |
| SPY confirmation bars | available | Directional filter only; a missing symbol downgrades the signal to QQQ-only rather than blocking it. |
| ^NDX confirmation bars | available | Directional filter only; a missing symbol downgrades the signal to QQQ-only rather than blocking it. |
| 0DTE option chain | available | expiries: ['2026-12-01'] |
| 1-3 DTE option chain | available | expiries: ['2026-12-02', '2026-12-03', '2026-12-04'] |
| Historical option quotes | missing | No free archive exists, so no historical option backtest is possible. |

Option contracts: 875 seen, 0 quoted, 0 tradable.

## Blockers

- no tradable option contract in the snapshot: bid/ask are zero, so an option P&L cannot be measured. The scanner runs in shadow mode on the underlying.

## Risk limits (simulated)

- Paper account: $5,000
- Max daily loss: $50
- Max risk per trade: $25
- Live trading: **False**, order routing: **False**
