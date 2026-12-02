"""Pre-breakout discovery engine for low-priced US small caps.

Studies the 1, 3, 5, 10 and 20 trading days *before* a major upside move in
stocks priced $0.50-$5.00, rather than chasing the move after it happens.

Design rules this package obeys
-------------------------------
* Research only. There is no broker client, no order router and no live-trading
  switch anywhere in this package, and ``pal.config.assert_research_only`` runs
  before any scan.
* Never fabricate history. Every number this package reports is measured from
  bars it actually downloaded, and every gap is recorded as a gap. Where the
  free data cannot support a conclusion, the report says so instead of
  manufacturing a result.
* Reuse, do not duplicate. Universe identity, point-in-time float handling,
  features, costs, metrics, validation, walk-forward, PBO, deflated Sharpe and
  regime classification already exist elsewhere in ``pal``; this package imports
  them rather than re-implementing them.
* A strategy that fails validation is rejected. ``pal.prebreakout.validation``
  writes the rejection, with its reason, to the research record.

Module map
----------
``coverage``    Phase 1: measured data availability and gaps.
``universe``    Phase 2: point-in-time $0.50-$5.00 small-cap universe.
``breakouts``   Phase 4: breakout outcome labels (MFE/MAE, time, failure).
``footprint``   Phase 3: pre-breakout features over 1/3/5/10/20-day windows.
``study``       Phase 3/5: winners vs matched failures, hypothesis tests.
``score``       Phase 5: the composite PRE_BREAKOUT_SCORE.
``tournament``  Phase 5/6: candidate strategies and validation outcomes.
``scanner``     Phase 7: daily paper scanner with explanations and tracking.
"""

from __future__ import annotations

__all__ = [
    "coverage",
    "universe",
    "breakouts",
    "footprint",
    "study",
    "score",
    "tournament",
    "scanner",
]

SCORE_NAME = "PRE_BREAKOUT_SCORE"
SCORE_VERSION = "pbs-1"

# The study window this package was built for.
STUDY_START = "2021-11-01"
STUDY_END = "2026-11-07"

# Universe band from the research directive.
PRICE_MIN = 0.50
PRICE_MAX = 5.00
FLOAT_PREFERRED_MAX = 25_000_000
FLOAT_ABSOLUTE_MAX = 50_000_000

# Breakout outcome definitions: (label, pct gain, trading-day horizon).
OUTCOMES = (
    ("up30_5d", 0.30, 5),
    ("up50_10d", 0.50, 10),
    ("up100_20d", 1.00, 20),
)
