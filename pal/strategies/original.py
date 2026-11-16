"""Pre-specified research hypotheses. Not validated edges.

These specs were written down before the 2026-11-16 free-data run. Thresholds
are fixed. Nothing here is selected because a backtest looked good, and nothing
here is assumed to have an edge. The campaign, the ranker, and
:func:`pal.backtest.selection.promotion_decision` decide what, if anything,
survives.

They are not part of the default campaign pool. Pass ``research_set`` to
``ResearchService.run_campaign`` or name a key in ``pal experiment``.
"""
from __future__ import annotations

from pal.strategies.spec import Condition, StrategySpec

# Locked before the run. A single-symbol point estimate is not a strategy.
PROMOTION_RULE = {
    "keeper_requires": [
        "validated() under unchanged disqualifying flags",
        "locked holdout expectancy > 0",
        "robustness verdict robust or moderate",
    ],
    "promote_requires": [
        "keeper on at least 2 symbols",
        "deflated Sharpe >= 0.5 on each of those symbols (no overfit_risk)",
        "in-sample expectancy bootstrap CI low > 0 on each",
        "symbol search PBO <= 0.20",
        "Monte Carlo P(sum of non-holdout trades > 0) >= 0.95 on each",
    ],
}

# None until a run passes PROMOTION_RULE. Do not set this from an in-sample plot.
PROMOTED_STRATEGY_KEY: str | None = None

_CARD_FIELDS = (
    "behavior", "why", "advantage", "entry", "exit", "stop",
    "sizing", "holding", "works_when", "reject_when",
)

_UNIT = (
    "One share (equities) or one contract (futures). The engine does not scale "
    "size with equity. Expectancy is per unit after spread, slippage, and commission."
)


def _spec(key, direction, family, asset_class, entry, exit, stop, target, hold,
          description, hypothesis) -> StrategySpec:
    return StrategySpec(
        key=key, direction=direction, family=family, asset_class=asset_class,
        entry=entry, exit=exit, stop_loss_pct=stop, take_profit_pct=target,
        max_hold_bars=hold, description=description, hypothesis=hypothesis,
    )


def _cards() -> dict[str, dict]:
    """Human-readable statement of each hypothesis. Keys match the specs."""
    unit = _UNIT
    return {
        "orig_panic_gap_reclaim": dict(
            behavior="A down gap of at least 1.5% that is bought back above the prior close in a 200-bar uptrend.",
            why="Forced selling can gap a name through fair value; same-session absorption says longer-horizon buyers were waiting.",
            advantage="The next few bars continue higher more often than a raw down gap, after costs.",
            entry="gap_reclaimed == 1 and regime_ma200 == 1. Signal on the completed gap bar; fill next bar open.",
            exit="momentum_5 < 0, or the stop, target, or 5-bar hold.",
            stop="4% from the fill. Target 6%.",
            sizing=unit, holding="Up to 5 bars.",
            works_when="The primary trend is up and the gap is rejected the same session.",
            reject_when="The gap is not reclaimed, or price is below the 200-bar mean.",
        ),
        "orig_failed_gap_fade": dict(
            behavior="An up gap of at least 1.5% that closes back below the prior close while the 50-bar trend is down.",
            why="An unclosed gap in a downtrend is often exhaustion rather than new information.",
            advantage="The fade has positive expectancy after costs.",
            entry="gap_failed == 1 and regime_trend == 0.",
            exit="close_location > 0.70, or stop, target, or 4-bar hold.",
            stop="4% from the fill. Target 6%.",
            sizing=unit, holding="Up to 4 bars.",
            works_when="The gap fails and the medium trend is already down.",
            reject_when="The gap holds above the prior close, or the 50-bar trend is up.",
        ),
        "orig_nr7_expansion": dict(
            behavior="The prior bar was the narrowest range of 7, then range expands at least 1.5x and closes in the top of the bar, with the 20-bar trend up.",
            why="Compression stores a move; expansion in the trend direction is participation, not noise.",
            advantage="Follow-through after a qualified expansion exceeds the unconditional base rate.",
            entry="prior_nr7 == 1, range_expansion == 1, momentum_20 > 0, regime_trend == 1.",
            exit="momentum_5 < 0, or stop, target, or 8-bar hold.",
            stop="3% from the fill. Target 8%.",
            sizing=unit, holding="Up to 8 bars.",
            works_when="The break follows genuine compression and agrees with the trend.",
            reject_when="Range expands against the trend, or there was no prior narrow bar.",
        ),
        "orig_clv_persistence": dict(
            behavior="Two consecutive closes in the top quarter of the bar range, with relative volume at least 1.2, in an uptrend.",
            why="Repeated closes near the high with participation are demand, not a one-bar wick.",
            advantage="The sequence continues for a few bars more often than it reverses.",
            entry="clv_persist == 1, rel_volume >= 1.2, regime_trend == 1.",
            exit="close_location < 0.35, or stop, target, or 6-bar hold.",
            stop="3% from the fill. Target 6%.",
            sizing=unit, holding="Up to 6 bars.",
            works_when="Closes stay high and volume is above its 20-bar average.",
            reject_when="Relative volume is ordinary, or the close falls into the bottom of the bar.",
        ),
        "orig_drawdown_pullback": dict(
            behavior="A 6% to 15% drawdown from the 63-bar high while 252-bar momentum is still positive and RSI-14 is 30 to 45.",
            why="Pullbacks inside a positive 12-month trend are often inventory transfers, not trend breaks. This is not an RSI-2 rule.",
            advantage="The bounce back toward the 63-bar high has positive expectancy after costs.",
            entry="drawdown_63 between -0.15 and -0.06, momentum_252 > 0, rsi_14 between 30 and 45.",
            exit="rsi_14 >= 65, or stop, target, or 15-bar hold.",
            stop="6% from the fill. Target 10%.",
            sizing=unit, holding="Up to 15 bars.",
            works_when="The long window is still up and the drawdown is deep but not a trend break.",
            reject_when="Drawdown exceeds 15%, 252-bar momentum is negative, or RSI is already washed out below 30 or firm above 45.",
        ),
        "orig_capitulation_dryup": dict(
            behavior="A 3-bar decline of at least 6% while volume falls for two consecutive bars, and the 200-bar trend is up.",
            why="Selling that gets smaller as price falls is exhaustion. Expanding volume on the decline is liquidation.",
            advantage="The next few bars rebound more than they continue.",
            entry="ret_3 <= -0.06, volume_decline_3 == 1, regime_ma200 == 1.",
            exit="momentum_5 > 0.01, or stop, target, or 5-bar hold.",
            stop="5% from the fill. Target 8%.",
            sizing=unit, holding="Up to 5 bars.",
            works_when="The decline is drying up inside a long uptrend.",
            reject_when="Volume is still rising, or price is below the 200-bar mean.",
        ),
        "orig_rs_acceleration": dict(
            behavior="Positive and still-rising relative strength versus the benchmark, positive 20-bar momentum, and a quiet volatility regime.",
            why="Plain relative strength was already tested. Acceleration in a quiet regime is the part that was not: leadership that is still increasing, not leadership that is noisy.",
            advantage="Leaders that are accelerating in low volatility keep outperforming for a few weeks.",
            entry="relative_strength > 0, rs_slope_5 > 0, momentum_20 > 0, regime_vol == 0.",
            exit="rs_slope_5 < 0, or stop, target, or 20-bar hold.",
            stop="5% from the fill. Target 10%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="A benchmark series is present, volatility is below its own median, and relative strength is rising.",
            reject_when="No benchmark, high-volatility regime, or relative strength is flat or falling.",
        ),
        "orig_laggard_catchup": dict(
            behavior="Two consecutive bars where the symbol fell and the benchmark rose, while the symbol is above its 200-bar mean.",
            why="A name that lags a rising benchmark for two sessions, without breaking its own long trend, is often a delayed participant rather than a broken trend.",
            advantage="The laggard closes the gap over the next few bars.",
            entry="laggard_2 == 1 and regime_ma200 == 1.",
            exit="relative_strength > 0, or stop, target, or 5-bar hold.",
            stop="4% from the fill. Target 6%.",
            sizing=unit, holding="Up to 5 bars.",
            works_when="Both the symbol's long trend and the benchmark tape are constructive.",
            reject_when="The symbol is below its 200-bar mean, or there is no benchmark.",
        ),
        "orig_tom_in_trend": dict(
            behavior="The first three or last three calendar days of the month, only when the 200-bar trend is up, 20-bar momentum is positive, and volatility is quiet.",
            why="The turn-of-month effect is a known calendar pattern. Unconditional tests on this platform did not generalize. The open question is whether it survives only inside a quiet uptrend.",
            advantage="The conditional window has positive expectancy; the unconditional window does not need to.",
            entry="turn_of_month == 1, regime_ma200 == 1, momentum_20 > 0, regime_vol == 0.",
            exit="turn_of_month == 0, or stop, target, or 8-bar hold.",
            stop="3% from the fill. Target 4%.",
            sizing=unit, holding="The calendar window, at most 8 bars.",
            works_when="The calendar window coincides with a quiet uptrend.",
            reject_when="Downtrend, negative 20-bar momentum, or a high-volatility regime.",
        ),
        "orig_friday_down_monday": dict(
            behavior="Friday closes down at least 0.5% while price is above the 200-bar mean. Buy the next session's open and exit that session's close.",
            why="A down Friday in an uptrend is often weekend hedging rather than a change in trend. The next cash session is usually Monday; a holiday makes it the next open, which is stated rather than hidden.",
            advantage="The next session's open-to-close return is positive after costs.",
            entry="is_friday == 1, returns_1 <= -0.005, regime_ma200 == 1.",
            exit="No signal exit. max_hold_bars is 0, so the position exits at the close of the fill bar unless the 2% stop or target hits first.",
            stop="2% from the fill. Target 2%.",
            sizing=unit, holding="One session (the fill bar).",
            works_when="The long trend is up and Friday was a modest down close.",
            reject_when="Friday was not down, or price is below the 200-bar mean.",
        ),
        "orig_failed_high_reversal": dict(
            behavior="The prior bar closed at a 20-bar high and this bar closes below that bar's low, in a downtrend.",
            why="A one-bar failure of a 20-bar high while the 50-bar trend is down is distribution, not a breakout.",
            advantage="The short has positive expectancy after costs.",
            entry="failed_high_reversal == 1 and regime_trend == 0.",
            exit="momentum_5 > 0, or stop, target, or 5-bar hold.",
            stop="4% from the fill. Target 8%.",
            sizing=unit, holding="Up to 5 bars.",
            works_when="The failure happens against a downtrend.",
            reject_when="The 50-bar trend is up. Breakout failure in an uptrend is a different bet and is not taken.",
        ),
        "orig_compression_breakout": dict(
            behavior="A close through the prior 20-bar high immediately after a 7-bar narrow range, with relative volume at least 1.3.",
            why="A 20-bar high that was not preceded by compression is the usual breakout. Requiring the narrow bar and volume separates a squeeze release from a drift through the high.",
            advantage="The qualified breakout follows through farther than an unqualified 20-bar high.",
            entry="breakout_20 == 1, prior_nr7 == 1, rel_volume >= 1.3.",
            exit="below_sma10 == 1, or stop, target, or 20-bar hold.",
            stop="4% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars, or a close under the 10-bar mean.",
            works_when="Compression, a new 20-bar high, and above-average volume arrive together.",
            reject_when="The high prints without the narrow bar or without relative volume.",
        ),
        "orig_vol_spike_fade": dict(
            behavior="20-bar volatility spikes to more than twice its 60-bar median, the bar itself is down at least 2% and closes in the bottom 35% of its range, and the 200-bar trend is up.",
            why="A volatility spike that closes weak inside an uptrend is often a liquidation bar, not a regime change.",
            advantage="The next few bars mean-revert.",
            entry="vol_spike == 1, returns_1 <= -0.02, close_location <= 0.35, regime_ma200 == 1.",
            exit="returns_1 > 0.01, or stop, target, or 4-bar hold.",
            stop="5% from the fill. Target 6%.",
            sizing=unit, holding="Up to 4 bars.",
            works_when="The spike is a down close inside a long uptrend.",
            reject_when="Price is below the 200-bar mean, or the spike bar did not close weak.",
        ),
        "orig_higher_low_demand": dict(
            behavior="Three rising lows, positive 20-bar momentum, and a close in the top 40% of the bar.",
            why="Rising lows with a strong close are demand stepping up. One higher low is noise.",
            advantage="The sequence continues until a lower low.",
            entry="higher_low_3 == 1, momentum_20 > 0, close_location >= 0.6.",
            exit="lower_low == 1, or stop, target, or 10-bar hold.",
            stop="4% from the fill. Target 8%.",
            sizing=unit, holding="Up to 10 bars.",
            works_when="The swing structure and the 20-bar momentum agree.",
            reject_when="Momentum is negative, or the close is not in the upper part of the bar.",
        ),
        "orig_momo_ungated": dict(
            behavior="Baseline 20-bar momentum above 2% in a 50-bar uptrend, with none of the preferred small-cap gates.",
            why="This is the control. The owner's price, float, relative-volume, and 10–80% momentum gates are tested against this rule, not assumed.",
            advantage="If the gates help, this control should be worse out of sample than the gated variants on the same names. If it is not, the gates are not earning their keep.",
            entry="momentum_20 >= 0.02 and regime_trend == 1.",
            exit="momentum_20 < 0, or stop, target, or 20-bar hold.",
            stop="6% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="Used as the ungated reference on the same symbols and costs as the gated variants.",
            reject_when="Do not read this row alone as a small-cap system.",
        ),
        "orig_momo_band_10_80": dict(
            behavior="The same trend rule restricted to 20-bar momentum between 10% and 80%.",
            why="Very small momentum may be noise. Very large momentum may be a completed move. The band is the owner's preferred momentum range.",
            advantage="Out-of-sample expectancy improves versus the ungated control on the same symbols.",
            entry="momentum_20 between 0.10 and 0.80, regime_trend == 1.",
            exit="momentum_20 < 0, or stop, target, or 20-bar hold.",
            stop="6% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="The symbol actually spends time inside that momentum band.",
            reject_when="The band only reduces sample size and does not improve out-of-sample expectancy.",
        ),
        "orig_momo_band_rvol": dict(
            behavior="The 10–80% momentum band plus relative volume at least 2x the 20-bar average.",
            why="The scanner treats 2x relative volume as confirmation that the move has attention. On daily bars this is a 20-day volume ratio, not an intraday print.",
            advantage="Adding the volume gate improves out-of-sample expectancy versus the band alone.",
            entry="momentum_20 between 0.10 and 0.80, rel_volume >= 2, regime_trend == 1.",
            exit="momentum_20 < 0, or stop, target, or 20-bar hold.",
            stop="6% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="Daily relative volume is a fair stand-in for attention. It is not the opening-auction RVOL.",
            reject_when="The extra gate only drops trades and the remaining sample is not better out of sample.",
        ),
        "orig_momo_sub5_float25": dict(
            behavior="Band plus 2x relative volume, and only on bars whose own close is $0.50–$5 with the attached float below 25 million.",
            why="This is the owner's preferred conjunction. Price is this bar's price. Float is whatever column the dataset carries, which for Yahoo is the current float stamped on every bar.",
            advantage="The conjunction improves out-of-sample expectancy versus the band-plus-volume rule.",
            entry="momentum_20 between 0.10 and 0.80, rel_volume >= 2, sub5_band == 1, float_below_25m == 1, regime_trend == 1.",
            exit="momentum_20 < 0, or stop, target, or 20-bar hold.",
            stop="6% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="A point-in-time float would be required before this could be treated as historical. This run cannot supply that.",
            reject_when="Float is missing, not point-in-time, or the gate does not beat the looser rule out of sample.",
        ),
        "orig_momo_sub5_float50": dict(
            behavior="The same conjunction with the float cap widened from 25 million to 50 million.",
            why="25 million is the preference and 50 million is the stated research maximum. The wider cap is a separate hypothesis, not a tuned one.",
            advantage="The 50 million cap retains more trades without giving up out-of-sample expectancy versus the 25 million cap.",
            entry="momentum_20 between 0.10 and 0.80, rel_volume >= 2, sub5_band == 1, float_below_50m == 1, regime_trend == 1.",
            exit="momentum_20 < 0, or stop, target, or 20-bar hold.",
            stop="6% from the fill. Target 12%.",
            sizing=unit, holding="Up to 20 bars.",
            works_when="Compared with the 25 million variant on the same non-point-in-time float.",
            reject_when="The wider cap only adds losers, or float is not point-in-time.",
        ),
        "orig_last_hour_reversal": dict(
            behavior="The last 30 minutes of the cash session are down at least 0.8% versus the session open, and the 50-bar trend is up.",
            why="An unconditional overnight long was already tested and did not validate. This asks whether a late selloff inside an uptrend is the part that reverts by the next open.",
            advantage="The open after the selloff is higher, net of costs.",
            entry="is_closing_30m == 1, session_return <= -0.008, regime_trend == 1.",
            exit="is_opening_15m == 1, or stop, target, or 8-bar hold.",
            stop="1.5% from the fill. Target 2%.",
            sizing=unit, holding="From the closing window to the next opening window, at most 8 bars.",
            works_when="Intraday bars that actually mark the cash close. Daily bars do not, and should not trade this.",
            reject_when="The session is not down into the close, or the trend is down.",
        ),
        "orig_vwap_lowvol_fade": dict(
            behavior="Price is at least 0.8% above session VWAP, RSI-14 is at least 65, and volatility is below its own median.",
            why="The existing futures fade requires a high-volatility regime and did not validate. Stretch in a quiet regime is a different mechanism: there is no news vol to justify the extension.",
            advantage="The extension returns toward VWAP.",
            entry="vwap_deviation >= 0.008, rsi_14 >= 65, regime_vol == 0.",
            exit="vwap_deviation <= 0.001, or stop, target, or 12-bar hold.",
            stop="1.5% from the fill. Target 1.5%.",
            sizing=unit, holding="Up to 12 bars.",
            works_when="Intraday equity sessions in a quiet volatility regime.",
            reject_when="Volatility is already elevated. That case is the old hypothesis and is not re-opened here.",
        ),
        "orig_sweep_displacement": dict(
            behavior="A liquidity sweep of the prior session extreme, then positive 5-bar momentum, relative volume at least 1.5, and an uptrend.",
            why="A sweep alone is a stop run and can keep going. Requiring displacement in the trend direction asks whether the sweep was fuel rather than a reversal.",
            advantage="The displacement continues.",
            entry="liquidity_sweep == 1, rel_volume >= 1.5, momentum_5 > 0, regime_trend == 1.",
            exit="momentum_5 < 0, or stop, target, or 16-bar hold.",
            stop="2% from the fill. Target 4%.",
            sizing=unit, holding="Up to 16 bars.",
            works_when="The sweep and the subsequent momentum agree with the trend.",
            reject_when="There is a sweep but no displacement or no volume.",
        ),
        "orig_or_fail_holds_vwap": dict(
            behavior="The bar trades through the opening-range high, closes back below it, and still closes above session VWAP, with relative volume at least 1.2.",
            why="A failed opening-range break that cannot even lose VWAP is a trap for the breakout shorts and a different trade from either a pure failure or a pure VWAP reclaim.",
            advantage="Price continues higher once the failed break holds VWAP.",
            entry="or_fail_holds_vwap == 1 and rel_volume >= 1.2.",
            exit="vwap_rejection == 1, or stop, target, or 12-bar hold.",
            stop="2% from the fill. Target 3%.",
            sizing=unit, holding="Up to 12 bars.",
            works_when="Intraday bars with a completed opening range.",
            reject_when="The failed break also loses VWAP, or volume is ordinary.",
        ),
        "orig_premarket_rvol_momo": dict(
            behavior="Premarket volume at least 1,000,000 shares, relative volume at least 2, 5-bar momentum positive, and 20-bar momentum inside 10–80%.",
            why="This is the owner's premarket gate, tested as written. Free Yahoo extended-hours volume and IEX are not the consolidated tape. If the gate never fires, that is a data result, not a reason to lower it.",
            advantage="Names that clear the gate trend through the regular session.",
            entry="premarket_volume >= 1000000, rel_volume >= 2, momentum_5 > 0, momentum_20 between 0.10 and 0.80.",
            exit="momentum_5 < 0, or stop, target, or 12-bar hold.",
            stop="5% from the fill. Target 10%.",
            sizing=unit, holding="Up to 12 bars.",
            works_when="The feed's premarket volume is consolidated volume. This run's feed is not.",
            reject_when="Premarket volume on the available feed stays under 1,000,000. Do not lower the gate to manufacture trades.",
        ),
        "orig_fut_vwap_lowvol_fade": dict(
            behavior="Index futures at least 0.4% above session VWAP, RSI-14 at least 65, volatility below its median.",
            why="Same quiet-regime stretch idea as the equity fade, with a tighter distance because index futures rarely sit 0.8% off VWAP without already being a different regime.",
            advantage="The extension returns toward VWAP after costs and the contract multiplier.",
            entry="vwap_deviation >= 0.004, rsi_14 >= 65, regime_vol == 0.",
            exit="vwap_deviation <= 0.001, or stop, target, or 12-bar hold.",
            stop="0.4% from the fill. Target 0.6%.",
            sizing=unit, holding="Up to 12 bars. P&L uses the recorded contract multiplier.",
            works_when="Intraday MNQ or MES in a quiet volatility regime. Yahoo's continuous series is not a stitched roll.",
            reject_when="High-volatility regime, or the only evidence is a daily bar whose session VWAP is the bar itself.",
        ),
        "orig_fut_sweep_displacement": dict(
            behavior="A futures liquidity sweep followed by positive 5-bar momentum and relative volume at least 1.5, in an uptrend.",
            why="The existing sweep-reversal fades the sweep and failed out of sample. This takes the other side only when price actually leaves in the trend direction.",
            advantage="Displacement after the sweep continues, in points and after futures costs.",
            entry="liquidity_sweep == 1, rel_volume >= 1.5, momentum_5 > 0, regime_trend == 1.",
            exit="momentum_5 < 0, or stop, target, or 16-bar hold.",
            stop="0.3% from the fill. Target 0.6%.",
            sizing=unit, holding="Up to 16 bars.",
            works_when="Intraday index futures. Rolls are not stitched.",
            reject_when="The sweep is not followed by momentum. That case is the old reversal and is not re-tested here.",
        ),
    }


def hypothesis_cards() -> dict[str, dict]:
    cards = _cards()
    for key, card in cards.items():
        missing = [name for name in _CARD_FIELDS if name not in card]
        if missing:
            raise RuntimeError(f"{key} missing {missing}")
    return cards


def _build() -> list[StrategySpec]:
    c = Condition
    daily = "original_daily"
    gate = "original_threshold"
    intra = "original_intraday"
    pre = "original_premarket"
    fut = "original_futures"
    eq, fx = "equity", "futures"
    specs = [
        _spec("orig_panic_gap_reclaim", 1, daily, eq,
              [c("gap_reclaimed", "==", 1), c("regime_ma200", "==", 1)],
              [c("momentum_5", "<", 0.0)], 0.04, 0.06, 5,
              "Long a reclaimed down-gap inside a 200-bar uptrend.",
              "Same-session absorption of a down gap in an uptrend continues."),
        _spec("orig_failed_gap_fade", -1, daily, eq,
              [c("gap_failed", "==", 1), c("regime_trend", "==", 0)],
              [c("close_location", ">", 0.70)], 0.04, 0.06, 4,
              "Short a failed up-gap in a downtrend.",
              "An unclosed up gap in a downtrend mean-reverts."),
        _spec("orig_nr7_expansion", 1, daily, eq,
              [c("prior_nr7", "==", 1), c("range_expansion", "==", 1),
               c("momentum_20", ">", 0.0), c("regime_trend", "==", 1)],
              [c("momentum_5", "<", 0.0)], 0.03, 0.08, 8,
              "Long a range expansion after a 7-bar narrow range, with the trend.",
              "Compression then trend-aligned expansion follows through."),
        _spec("orig_clv_persistence", 1, daily, eq,
              [c("clv_persist", "==", 1), c("rel_volume", ">=", 1.2),
               c("regime_trend", "==", 1)],
              [c("close_location", "<", 0.35)], 0.03, 0.06, 6,
              "Long two strong closes with relative volume in an uptrend.",
              "Repeated high closes with participation continue."),
        _spec("orig_drawdown_pullback", 1, daily, eq,
              [c("drawdown_63", "between", -0.15, -0.06),
               c("momentum_252", ">", 0.0),
               c("rsi_14", "between", 30, 45)],
              [c("rsi_14", ">=", 65)], 0.06, 0.10, 15,
              "Long a 6–15% pullback inside positive 252-bar momentum.",
              "A contained drawdown in a positive 12-month trend rebounds."),
        _spec("orig_capitulation_dryup", 1, daily, eq,
              [c("ret_3", "<=", -0.06), c("volume_decline_3", "==", 1),
               c("regime_ma200", "==", 1)],
              [c("momentum_5", ">", 0.01)], 0.05, 0.08, 5,
              "Long a 6% three-bar drop on declining volume in an uptrend.",
              "Selling that dries up inside an uptrend exhausts."),
        _spec("orig_rs_acceleration", 1, daily, eq,
              [c("relative_strength", ">", 0.0), c("rs_slope_5", ">", 0.0),
               c("momentum_20", ">", 0.0), c("regime_vol", "==", 0)],
              [c("rs_slope_5", "<", 0.0)], 0.05, 0.10, 20,
              "Long rising relative strength in a quiet volatility regime.",
              "Accelerating leadership in low volatility persists."),
        _spec("orig_laggard_catchup", 1, daily, eq,
              [c("laggard_2", "==", 1), c("regime_ma200", "==", 1)],
              [c("relative_strength", ">", 0.0)], 0.04, 0.06, 5,
              "Long a two-bar laggard versus the benchmark inside a 200-bar uptrend.",
              "Temporary underperformance versus a rising benchmark reverts."),
        _spec("orig_tom_in_trend", 1, daily, eq,
              [c("turn_of_month", "==", 1), c("regime_ma200", "==", 1),
               c("momentum_20", ">", 0.0), c("regime_vol", "==", 0)],
              [c("turn_of_month", "==", 0)], 0.03, 0.04, 8,
              "Long the turn-of-month window only in a quiet uptrend.",
              "Turn-of-month payoffs concentrate in quiet uptrends."),
        _spec("orig_friday_down_monday", 1, daily, eq,
              [c("is_friday", "==", 1), c("returns_1", "<=", -0.005),
               c("regime_ma200", "==", 1)],
              [], 0.02, 0.02, 0,
              "Buy the next open after a down Friday in an uptrend; exit that close.",
              "A down Friday in an uptrend reverses over the next session."),
        _spec("orig_failed_high_reversal", -1, daily, eq,
              [c("failed_high_reversal", "==", 1), c("regime_trend", "==", 0)],
              [c("momentum_5", ">", 0.0)], 0.04, 0.08, 5,
              "Short a failed 20-bar high in a downtrend.",
              "A failed 20-bar high in a downtrend continues lower."),
        _spec("orig_compression_breakout", 1, daily, eq,
              [c("breakout_20", "==", 1), c("prior_nr7", "==", 1),
               c("rel_volume", ">=", 1.3)],
              [c("below_sma10", "==", 1)], 0.04, 0.12, 20,
              "Long a 20-bar high that follows a narrow bar and relative volume.",
              "A compressed 20-bar breakout with volume follows through."),
        _spec("orig_vol_spike_fade", 1, daily, eq,
              [c("vol_spike", "==", 1), c("returns_1", "<=", -0.02),
               c("close_location", "<=", 0.35), c("regime_ma200", "==", 1)],
              [c("returns_1", ">", 0.01)], 0.05, 0.06, 4,
              "Long a weak volatility-spike bar inside a 200-bar uptrend.",
              "A down volatility spike in an uptrend mean-reverts."),
        _spec("orig_higher_low_demand", 1, daily, eq,
              [c("higher_low_3", "==", 1), c("momentum_20", ">", 0.0),
               c("close_location", ">=", 0.6)],
              [c("lower_low", "==", 1)], 0.04, 0.08, 10,
              "Long three rising lows with a strong close and positive momentum.",
              "A rising-low sequence with momentum continues."),
        _spec("orig_momo_ungated", 1, gate, eq,
              [c("momentum_20", ">=", 0.02), c("regime_trend", "==", 1)],
              [c("momentum_20", "<", 0.0)], 0.06, 0.12, 20,
              "Ungated momentum control for the scanner-threshold test.",
              "Baseline momentum without price, float, or relative-volume gates."),
        _spec("orig_momo_band_10_80", 1, gate, eq,
              [c("momentum_20", "between", 0.10, 0.80), c("regime_trend", "==", 1)],
              [c("momentum_20", "<", 0.0)], 0.06, 0.12, 20,
              "Momentum restricted to the 10–80% band.",
              "The 10–80% momentum band improves on ungated momentum."),
        _spec("orig_momo_band_rvol", 1, gate, eq,
              [c("momentum_20", "between", 0.10, 0.80), c("rel_volume", ">=", 2.0),
               c("regime_trend", "==", 1)],
              [c("momentum_20", "<", 0.0)], 0.06, 0.12, 20,
              "10–80% momentum plus 2x relative volume.",
              "Adding 2x relative volume improves the momentum band."),
        _spec("orig_momo_sub5_float25", 1, gate, eq,
              [c("momentum_20", "between", 0.10, 0.80), c("rel_volume", ">=", 2.0),
               c("sub5_band", "==", 1), c("float_below_25m", "==", 1),
               c("regime_trend", "==", 1)],
              [c("momentum_20", "<", 0.0)], 0.06, 0.12, 20,
              "Preferred scanner conjunction: $0.50–$5, float under 25M, 2x volume, 10–80% momentum.",
              "The preferred small-cap conjunction improves on the looser momentum rules."),
        _spec("orig_momo_sub5_float50", 1, gate, eq,
              [c("momentum_20", "between", 0.10, 0.80), c("rel_volume", ">=", 2.0),
               c("sub5_band", "==", 1), c("float_below_50m", "==", 1),
               c("regime_trend", "==", 1)],
              [c("momentum_20", "<", 0.0)], 0.06, 0.12, 20,
              "Scanner conjunction with the float cap widened to 50M.",
              "A 50M float cap keeps more trades without losing the out-of-sample result."),
        _spec("orig_last_hour_reversal", 1, intra, eq,
              [c("is_closing_30m", "==", 1), c("session_return", "<=", -0.008),
               c("regime_trend", "==", 1)],
              [c("is_opening_15m", "==", 1)], 0.015, 0.02, 8,
              "Long a late-session selloff in an uptrend; exit at the next open window.",
              "A down close inside an uptrend reverts by the next opening window."),
        _spec("orig_vwap_lowvol_fade", -1, intra, eq,
              [c("vwap_deviation", ">=", 0.008), c("rsi_14", ">=", 65),
               c("regime_vol", "==", 0)],
              [c("vwap_deviation", "<=", 0.001)], 0.015, 0.015, 12,
              "Short a quiet-regime extension above VWAP.",
              "VWAP extensions in a low-volatility regime revert."),
        _spec("orig_sweep_displacement", 1, intra, eq,
              [c("liquidity_sweep", "==", 1), c("rel_volume", ">=", 1.5),
               c("momentum_5", ">", 0.0), c("regime_trend", "==", 1)],
              [c("momentum_5", "<", 0.0)], 0.02, 0.04, 16,
              "Long displacement after a liquidity sweep, with trend and volume.",
              "A sweep followed by trend-aligned displacement continues."),
        _spec("orig_or_fail_holds_vwap", 1, intra, eq,
              [c("or_fail_holds_vwap", "==", 1), c("rel_volume", ">=", 1.2)],
              [c("vwap_rejection", "==", 1)], 0.02, 0.03, 12,
              "Long a failed opening-range break that holds VWAP.",
              "A failed opening-range break above VWAP continues."),
        _spec("orig_premarket_rvol_momo", 1, pre, eq,
              [c("premarket_volume", ">=", 1_000_000), c("rel_volume", ">=", 2.0),
               c("momentum_5", ">", 0.0), c("momentum_20", "between", 0.10, 0.80)],
              [c("momentum_5", "<", 0.0)], 0.05, 0.10, 12,
              "Long the preferred premarket-volume and momentum gate, unchanged.",
              "Premarket volume above 1M plus 2x relative volume trends intraday."),
        _spec("orig_fut_vwap_lowvol_fade", -1, fut, fx,
              [c("vwap_deviation", ">=", 0.004), c("rsi_14", ">=", 65),
               c("regime_vol", "==", 0)],
              [c("vwap_deviation", "<=", 0.001)], 0.004, 0.006, 12,
              "Short a quiet-regime futures extension above VWAP.",
              "Index-futures extensions in a quiet regime revert to VWAP."),
        _spec("orig_fut_sweep_displacement", 1, fut, fx,
              [c("liquidity_sweep", "==", 1), c("rel_volume", ">=", 1.5),
               c("momentum_5", ">", 0.0), c("regime_trend", "==", 1)],
              [c("momentum_5", "<", 0.0)], 0.003, 0.006, 16,
              "Long futures displacement after a liquidity sweep.",
              "Futures displacement after a sweep continues with the trend."),
    ]
    return specs


def original_library() -> dict[str, StrategySpec]:
    specs = _build()
    cards = hypothesis_cards()
    if len(specs) < 20:
        raise RuntimeError("the research set must contain at least 20 hypotheses")
    keys = [s.key for s in specs]
    if len(keys) != len(set(keys)):
        raise RuntimeError("duplicate hypothesis key")
    missing = [k for k in keys if k not in cards]
    extra = [k for k in cards if k not in set(keys)]
    if missing or extra:
        raise RuntimeError(f"card mismatch missing={missing} extra={extra}")
    return {s.key: s for s in specs}


def research_candidates(kind: str) -> list[StrategySpec]:
    """Candidates for one research campaign, including the named benchmarks.

    ``kind`` is ``equity_daily``, ``equity_intraday``, ``premarket``, or
    ``futures_intraday``. Benchmarks are included so the trial count on that
    campaign deflates the new hypotheses against a simple existing rule.
    """
    lib = original_library()
    if kind == "equity_daily":
        from pal.strategies.library import library as base
        keys = [k for k, s in lib.items()
                if s.family in ("original_daily", "original_threshold")]
        specs = [lib[k] for k in keys]
        specs.append(base()["eq_largecap_trend_momentum"])
        specs.append(base()["eq_relative_strength_leader"])
        return specs
    if kind == "equity_intraday":
        return [s for s in lib.values() if s.family == "original_intraday"]
    if kind == "premarket":
        return [s for s in lib.values() if s.family == "original_premarket"]
    if kind == "futures_intraday":
        from pal.strategies.library import library as base
        specs = [s for s in lib.values() if s.family == "original_futures"]
        specs.append(base()["fut_vwap_reversion"])
        return specs
    raise ValueError(f"unknown research set: {kind}")
