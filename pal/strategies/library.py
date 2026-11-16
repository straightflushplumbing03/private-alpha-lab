"""Predefined strategy hypotheses.

These are stated as hypotheses about the research universe (small-cap momentum
and reversal, futures opening-range and VWAP behaviour, relative strength,
volatility regimes, liquidity sweeps). They are hypotheses, not validated
edges: the backtester and validation layers decide whether any of them survives
out of sample. Each carries a ``family`` so the full search history can be
grouped by research theme, and an ``asset_class`` so equities and futures are
researched and reported separately.

Every hypothesis here can fail. None of them is assumed to have an edge.
"""
from __future__ import annotations

from pal.data.sessions import MORNING_END, REGULAR_OPEN
from pal.strategies.spec import Condition, StrategySpec


def _small_cap_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_smallcap_relvol_momentum",
        direction=1,
        family="smallcap_momentum",
        asset_class="equity",
        entry=[
            Condition("rel_volume", ">=", 2.0),
            Condition("opening_range_breakout", "==", 1),
            Condition("vwap_deviation", ">", 0.0),
            # 09:30–12:00 America/New_York. The old bounds were 13:30–16:00 UTC,
            # which match this window only while the US is on daylight time.
            Condition("minute_of_day", "between", REGULAR_OPEN, MORNING_END),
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
        family="smallcap_reversal",
        asset_class="equity",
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
        family="volume_absorption",
        asset_class="equity",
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


def _vwap_reclaim_continuation() -> StrategySpec:
    return StrategySpec(
        key="eq_vwap_reclaim_continuation",
        direction=1,
        family="vwap_structure",
        asset_class="equity",
        entry=[
            Condition("vwap_reclaim", "==", 1),
            Condition("rel_volume", ">=", 1.5),
            Condition("regime_trend", "==", 1),
        ],
        exit=[Condition("vwap_rejection", "==", 1)],
        stop_loss_pct=0.03,
        take_profit_pct=0.06,
        max_hold_bars=60,
        description="Long continuation after price reclaims the session VWAP.",
        hypothesis="A reclaim of VWAP on above-average volume with trend support continues.",
    )


def _vwap_rejection_short() -> StrategySpec:
    return StrategySpec(
        key="eq_vwap_rejection_short",
        direction=-1,
        family="vwap_structure",
        asset_class="equity",
        entry=[
            Condition("vwap_rejection", "==", 1),
            Condition("rel_volume", ">=", 1.5),
            Condition("regime_trend", "==", 0),
        ],
        exit=[Condition("vwap_reclaim", "==", 1)],
        stop_loss_pct=0.03,
        take_profit_pct=0.06,
        max_hold_bars=60,
        description="Short continuation after price is rejected at the session VWAP.",
        hypothesis="A rejection at VWAP on above-average volume in a downtrend continues lower.",
    )


def _premarket_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_premarket_momentum",
        direction=1,
        family="premarket",
        asset_class="equity",
        entry=[
            Condition("premarket_volume", ">=", 1_000_000),
            Condition("rel_volume", ">=", 2.0),
            Condition("momentum_5", ">", 0.0),
        ],
        exit=[Condition("momentum_5", "<", 0.0)],
        stop_loss_pct=0.05,
        take_profit_pct=0.10,
        max_hold_bars=45,
        description="Long momentum after a high-premarket-volume open.",
        hypothesis="Names with >=1M premarket volume and >=2x relative volume trend intraday.",
    )


def _premarket_exhaustion_reversal() -> StrategySpec:
    return StrategySpec(
        key="eq_premarket_exhaustion_reversal",
        direction=-1,
        family="premarket",
        asset_class="equity",
        entry=[
            Condition("premarket_volume", ">=", 1_000_000),
            Condition("rel_volume", ">=", 2.0),
            Condition("volume_exhaustion", "==", 1),
        ],
        exit=[Condition("vwap_deviation", "<", 0.0)],
        stop_loss_pct=0.05,
        take_profit_pct=0.08,
        max_hold_bars=40,
        description="Fade premarket-gap exhaustion.",
        hypothesis="Premarket runners exhaust after the open and mean-revert to VWAP.",
    )


def _relative_strength_leader() -> StrategySpec:
    return StrategySpec(
        key="eq_relative_strength_leader",
        direction=1,
        family="relative_strength",
        asset_class="equity",
        entry=[
            Condition("relative_strength", ">", 0.0),
            Condition("momentum_20", ">", 0.0),
            Condition("regime_trend", "==", 1),
        ],
        exit=[Condition("relative_strength", "<", 0.0)],
        stop_loss_pct=0.04,
        take_profit_pct=0.08,
        max_hold_bars=120,
        description="Long names outperforming the benchmark.",
        hypothesis="Relative strength versus a benchmark persists over the following bars.",
    )


def _float_rotation_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_float_rotation_momentum",
        direction=1,
        family="float_rotation",
        asset_class="equity",
        entry=[
            Condition("float_rotation", ">=", 0.5),
            Condition("vwap_deviation", ">", 0.0),
            Condition("momentum_5", ">", 0.0),
        ],
        exit=[Condition("vwap_deviation", "<", 0.0)],
        stop_loss_pct=0.06,
        take_profit_pct=0.12,
        max_hold_bars=60,
        description="Long when a large share of the float has rotated above VWAP.",
        hypothesis="Heavy float rotation with price above VWAP precedes continuation.",
    )


def _volatility_squeeze_breakout() -> StrategySpec:
    return StrategySpec(
        key="eq_volatility_squeeze_breakout",
        direction=1,
        family="volatility_regime",
        asset_class="equity",
        entry=[
            Condition("volatility_contraction", "==", 1),
            Condition("opening_range_breakout", "==", 1),
        ],
        exit=[Condition("volatility_expansion", "==", 1)],
        stop_loss_pct=0.03,
        take_profit_pct=0.09,
        max_hold_bars=90,
        description="Breakout from a low-volatility squeeze.",
        hypothesis="Volatility compresses then expands; a breakout from the squeeze follows through.",
    )


def _large_cap_momentum() -> StrategySpec:
    return StrategySpec(
        key="eq_largecap_trend_momentum",
        direction=1,
        family="largecap_momentum",
        asset_class="equity",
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


# -- futures -------------------------------------------------------------
def _futures_opening_range() -> StrategySpec:
    return StrategySpec(
        key="fut_opening_range_breakout",
        direction=1,
        family="futures_opening_range",
        asset_class="futures",
        entry=[
            # The opening range is the first 15 minutes, so the break cannot
            # print during is_opening_15m. Enter on the cross after it closes.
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


def _futures_opening_range_failed() -> StrategySpec:
    return StrategySpec(
        key="fut_opening_range_failed",
        direction=-1,
        family="futures_opening_range",
        asset_class="futures",
        entry=[
            Condition("is_opening_15m", "==", 1),
            Condition("failed_breakout", "==", 1),
        ],
        exit=[Condition("is_closing_30m", "==", 1)],
        stop_loss_pct=0.004,
        take_profit_pct=0.008,
        max_hold_bars=180,
        description="Fade a failed futures opening-range breakout.",
        hypothesis="A failed opening-range breakout in futures reverts during the session.",
    )


def _futures_vwap_reversion() -> StrategySpec:
    return StrategySpec(
        key="fut_vwap_reversion",
        direction=-1,
        family="futures_vwap",
        asset_class="futures",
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


def _futures_liquidity_sweep() -> StrategySpec:
    return StrategySpec(
        key="fut_liquidity_sweep_reversal",
        direction=1,
        family="futures_liquidity",
        asset_class="futures",
        entry=[
            Condition("liquidity_sweep", "==", 1),
            Condition("regime_vol", "==", 1),
        ],
        exit=[Condition("vwap_deviation", ">", 0.0)],
        stop_loss_pct=0.003,
        take_profit_pct=0.006,
        max_hold_bars=90,
        description="Reversal after a liquidity sweep of a prior-session extreme.",
        hypothesis="Sweeps of prior-session extremes in futures reverse once liquidity is taken.",
    )


def library() -> dict[str, StrategySpec]:
    specs = [
        # equities — small cap
        _small_cap_momentum(),
        _small_cap_failed_breakout_reversal(),
        _absorption_continuation(),
        _vwap_reclaim_continuation(),
        _vwap_rejection_short(),
        _premarket_momentum(),
        _premarket_exhaustion_reversal(),
        _relative_strength_leader(),
        _float_rotation_momentum(),
        _volatility_squeeze_breakout(),
        # equities — large cap
        _large_cap_momentum(),
        # futures
        _futures_opening_range(),
        _futures_opening_range_failed(),
        _futures_vwap_reversion(),
        _futures_liquidity_sweep(),
        # LDMS — Liquidity-to-Displacement Master Strategy (three families)
        *_ldms_specs(),
    ]
    return {s.key: s for s in specs}


def _ldms_specs() -> list[StrategySpec]:
    """The LDMS families, registered for both equities and futures.

    Imported lazily so the LDMS package is optional and the base library never
    depends on it at import time.
    """
    from pal.ldms.strategies import ldms_library
    return list(ldms_library(asset_class="equity").values()) + \
        list(ldms_library(asset_class="futures").values())


def by_asset_class(asset_class: str) -> dict[str, StrategySpec]:
    return {k: v for k, v in library().items() if v.asset_class == asset_class}


def by_family_prefix(prefix: str) -> dict[str, StrategySpec]:
    """Strategies whose family starts with ``prefix`` (for LDMS families)."""
    return {k: v for k, v in library().items() if v.family.startswith(prefix)}


def resolve_strategy(key: str) -> StrategySpec | None:
    """Library strategy, or one of the pre-specified research hypotheses.

    Research hypotheses are not in the default campaign pool. Naming the key
    still resolves so a single experiment or a paper replay can run them.
    """
    found = library().get(key)
    if found is not None:
        return found
    from pal.strategies.original import original_library
    found = original_library().get(key)
    if found is not None:
        return found
    from pal.strategies.replication import trend_rs_ma200
    spec = trend_rs_ma200()
    return spec if spec.key == key else None
