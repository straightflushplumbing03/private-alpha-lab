"""Labeled replications of prior local candidates. Not new discoveries.

`repl_trend_rs_ma200` repeats the rule that a 2026-11-15 local run called a
keeper on QQQ daily: positive relative strength, positive 20-bar momentum,
close above the 200-bar mean, and a quiet volatility regime. Exit when
relative strength turns negative. Stop 5%, target 10%, maximum hold 120 bars.

It is not in the default campaign and it is not eligible for promotion.
A replication that matches an old row is a check of the code and the data,
not a new edge.
"""
from __future__ import annotations

from pal.strategies.spec import Condition, StrategySpec


def trend_rs_ma200() -> StrategySpec:
    c = Condition
    return StrategySpec(
        key="repl_trend_rs_ma200",
        direction=1,
        family="replication_prior",
        asset_class="equity",
        entry=[
            c("relative_strength", ">", 0.0),
            c("momentum_20", ">", 0.0),
            c("regime_ma200", "==", 1),
            c("regime_vol", "==", 0),
        ],
        exit=[c("relative_strength", "<", 0.0)],
        stop_loss_pct=0.05,
        take_profit_pct=0.10,
        max_hold_bars=120,
        description="Replication of the prior local QQQ daily trend-plus-relative-strength rule.",
        hypothesis=(
            "Prior local runs reported this rule as a QQQ daily keeper. "
            "This replication checks that report. It is not a new hypothesis."
        ),
    )
