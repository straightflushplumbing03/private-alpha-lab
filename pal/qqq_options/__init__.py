"""QQQ options momentum research engine.

Prepares a QQQ calls/puts scanner for a named session and studies three intraday
momentum strategies on 0DTE and 1-3 DTE contracts.

The governing constraint
------------------------
Real option fills are not available from the free sources this project uses. A
current chain snapshot exists, but its bid and ask are mostly zero and its open
interest is zero, so it cannot price a trade. **This package therefore never
produces an option P&L.** It produces:

* a *shadow* signal study measured on the underlying's real intraday bars, which
  is honest about being a proxy, and
* a *readiness* report that says exactly which option quotes are missing and
  what a real fill would require.

A shadow number is labelled ``SHADOW_UNDERLYING_PROXY`` everywhere it appears.
It is never presented as an option return, and ``claim_profitability()`` refuses
to return a positive verdict on shadow data.

Safety
------
There is no broker client, no order router and no live-trading switch of any
kind. Every entry point calls ``pal.config.assert_research_only()``, which aborts
if a broker SDK has appeared in the process. The repo invariant
(``tests/test_safety_invariants.py``) forbids the configuration-flag token
outright, so live trading is not merely disabled here: it is unrepresentable.

Module map
----------
``options_data``  chain snapshots, quote quality, staleness, data gaps.
``signals``       the three strategies, causal and session-bounded.
``fills``         ask/bid, realistic-limit and midpoint fill models.
``shadow``        shadow paper tracker and trade audit.
``validation``    chronological, walk-forward, FDR, DSR, regimes, holdout lock.
``readiness``     premarket readiness report for a named session.
``scanner``       the 06:30 PT paper scanner and CALL/PUT/NO TRADE decision.
"""

from __future__ import annotations

__all__ = [
    "options_data", "signals", "fills", "shadow", "validation",
    "readiness", "scanner",
]

UNDERLYING = "QQQ"
CONFIRMATION_SYMBOLS = ("SPY", "^NDX")

# Session the scanner is being prepared for.
TARGET_SESSION = "2026-12-01"

# Pacific-time gates. The opening range is the first 15 minutes of the regular
# session (06:30-06:45 PT during Pacific Standard Time); no entries are taken
# inside it, and the scanner evaluates from 06:45 PT.
MARKET_OPEN_PT = "06:30"
OPENING_RANGE_END_PT = "06:45"
SCANNER_EVAL_PT = "06:45"
SESSION_CLOSE_PT = "13:00"

# Paper account and risk caps from the directive.
PAPER_ACCOUNT = 5_000.0
MAX_DAILY_LOSS = 50.0
MAX_RISK_PER_TRADE = 25.0

# Option horizons studied.
HORIZONS = ("0dte", "1_3dte")

# Fill models, from conservative to optimistic.
FILL_MODELS = ("ask_entry_bid_exit", "realistic_limit", "midpoint")

SHADOW_LABEL = "SHADOW_UNDERLYING_PROXY"

STRATEGY_IDS = (
    "orb15_vwap_retest",
    "vwap_reclaim_rejection",
    "pullback5_trend15",
)

# A trade must clear this many bars of history before it can be scored, so a
# signal is never taken off a half-formed opening range.
MIN_BARS_FOR_SIGNAL = 3
