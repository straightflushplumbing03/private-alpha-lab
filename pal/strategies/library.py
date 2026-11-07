"""Predefined strategy hypotheses.

These are stated as hypotheses about the research universe (small-cap momentum
and reversal, futures opening-range and VWAP behaviour). They are hypotheses,
not validated edges: the backtester and validation layers decide whether any
of them survives out of sample.
"""
from __future__ import annotations

from pal.strategies.spec import Condition, StrategySpec


def _small_cap_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_smallcap_relvol_momentum",
        direction=1,
        entry=[
            Condition("rel_volume", ">=", 2.0),
            Condition("opening_range_breakout", "==", 1),
            Condition("vwap_deviation", ">", 0.0),
            Condition("minute_of_day", "between", 13 * 60 + 30, 16 * 60),
        ],
        exit=[Condition("vwap_deviation", "<", 0.0)],
        stop_loss_pct=0.06,
        take_profit_pct=0.15,
        max_hold_bars=45,
        description="Small-cap relative-volume opening-range breakout above VWAP.",
        hypothesis=(
            "Low-float small caps with >=2x relative volume and a premarket "
            "catalyst tend to continue after an opening-range breakout while "
            "holding above VWAP."
        ),
    )


def _small_cap_failed_breakout_reversal() -> StrategySpec:
    return StrategySpec(
        key="eq_smallcap_failed_breakout_reversal",
        direction=-1,
        entry=[
            Condition("failed_breakout", "==", 1),
            Condition("rel_volume", ">=", 2.0),
            Condition("volume_exhaustion", "==", 1),
        ],
        exit=[Condition("vwap_deviation", "<", -0.01)],
        stop_loss_pct=0.05,
        take_profit_pct=0.10,
        max_hold_bars=40,
        description="Failed breakout fade after a volume-exhaustion spike.",
        hypothesis=(
            "When a high-relative-volume name fails its opening-range breakout "
            "and volume fades, the move was likely a trap and mean-reverts."
        ),
    )


def _absorption_continuation() -> StrategySpec:
    return StrategySpec(
        key="eq_absorption_continuation",
        direction=1,
        entry=[
            Condition("volume_absorption", "==", 1),
            Condition("momentum_5", ">", 0.0),
            Condition("liquidity_20", ">", 0.0),
        ],
        exit=[Condition("momentum_5", "<", 0.0)],
        stop_loss_pct=0.04,
        take_profit_pct=0.08,
        max_hold_bars=30,
        description="Continue in the direction of momentum after volume absorption.",
        hypothesis="Absorption at a level with positive momentum precedes continuation.",
    )


def _futures_opening_range() -> StrategySpec:
    return StrategySpec(
        key="fut_opening_range_breakout",
        direction=1,
        entry=[
            Condition("is_opening_15m", "==", 1),
            Condition("opening_range_breakout", "==", 1),
            Condition("rel_volume", ">=", 1.5),
        ],
        exit=[Condition("is_closing_30m", "==", 1)],
        stop_loss_pct=0.004,
        take_profit_pct=0.01,
        max_hold_bars=240,
        description="Futures opening-range breakout held into the close.",
        hypothesis="Index futures tend to trend after an opening-range breakout with volume.",
    )


def _futures_vwap_reversion() -> StrategySpec:
    return StrategySpec(
        key="fut_vwap_reversion",
        direction=-1,
        entry=[
            Condition("vwap_deviation", ">", 0.006),
            Condition("rsi_14", ">", 72),
            Condition("regime_vol", "==", 1),
        ],
        exit=[Condition("vwap_deviation", "<", 0.0)],
        stop_loss_pct=0.004,
        take_profit_pct=0.008,
        max_hold_bars=120,
        description="Fade stretched moves away from VWAP in a volatile regime.",
        hypothesis="In high-volatility regimes, over-extensions from VWAP revert.",
    )


def _large_cap_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_largecap_trend_momentum",
        direction=1,
        entry=[
            Condition("momentum_20", ">", 0.0),
            Condition("regime_trend", "==", 1),
            Condition("rsi_14", "between", 45, 68),
        ],
        exit=[Condition("momentum_20", "<", 0.0)],
        stop_loss_pct=0.05,
        take_profit_pct=0.10,
        max_hold_bars=120,
        description="Large-cap trend-following with a neutral RSI filter.",
        hypothesis="Large caps in a confirmed uptrend continue, avoiding overbought entries.",
    )


def library() -> dict[str, StrategySpec]:
    specs = [
        _small_cap_momentum(),
        _small_cap_failed_breakout_reversal(),
        _absorption_continuation(),
        _futures_opening_range(),
        _futures_vwap_reversion(),
        _large_cap_momentum(),
    ]
    return {s.key: s for s in specs}
