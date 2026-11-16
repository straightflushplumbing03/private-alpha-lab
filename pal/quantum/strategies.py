"""Pre-registered PAL Quantum hypotheses.

These are not added to the default discovery library. A scheduled run has to
name a program. Thresholds were written before the research pass and are not
revised after results.

Order-book language in a description is a proxy built from OHLCV. The
``l2_would_add`` text says what a paid depth feed would change.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pal.quantum import features as _features  # noqa: F401  (registers features)
from pal.strategies.spec import Condition, StrategySpec

_INTRADAY = ("1m", "2m", "5m", "15m", "1h")
_L2_DEPTH = (
    "A depth feed would show whether the book actually thinned, whether size "
    "was pulled, and whether the print was buyer- or seller-initiated. This "
    "rule uses range, volume, and close location instead."
)
_L2_NONE = "This rule does not claim to read the order book."


def _c(feature: str, op: str, value, value2=None) -> Condition:
    return Condition(feature, op, value, value2)


def _spec(key: str, direction: int, family: str, entry: list[Condition],
          exit_: list[Condition], *, hold: int = 400,
          stop_pct: float | None = None, take_pct: float | None = None,
          stop_feature: str | None = None, target_feature: str | None = None,
          min_rr: float | None = None, description: str, hypothesis: str) -> StrategySpec:
    return StrategySpec(
        key=key, direction=direction, family=family, entry=entry, exit=exit_,
        max_hold_bars=hold, stop_loss_pct=stop_pct, take_profit_pct=take_pct,
        stop_feature=stop_feature, target_feature=target_feature,
        min_reward_risk=min_rr, description=description, hypothesis=hypothesis,
        asset_class="equity",
    )


def _intra_exit(*extra: Condition) -> list[Condition]:
    return [*extra, _c("qqq_new_session", "==", 1)]


@dataclass
class Hypothesis:
    key: str
    program: str
    role: str
    runner: str
    intervals: tuple[str, ...]
    summary: str
    mechanism: str
    proxy: bool
    l2_would_add: str
    spec: StrategySpec | None = None
    params: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "key": self.key, "program": self.program, "role": self.role,
            "runner": self.runner, "intervals": list(self.intervals),
            "summary": self.summary, "mechanism": self.mechanism,
            "proxy": self.proxy, "l2_would_add": self.l2_would_add,
            "params": self.params,
            "description": self.spec.description if self.spec else self.summary,
            "hypothesis": self.spec.hypothesis if self.spec else self.mechanism,
        }


def _h(spec: StrategySpec | None, *, program: str, role: str, runner: str = "spec",
       intervals: tuple[str, ...] = _INTRADAY, summary: str, mechanism: str,
       proxy: bool, l2: str, params: dict | None = None, key: str | None = None) -> Hypothesis:
    return Hypothesis(
        key=key or (spec.key if spec else ""), program=program, role=role, runner=runner,
        intervals=intervals, summary=summary, mechanism=mechanism, proxy=proxy,
        l2_would_add=l2, spec=spec, params=params or {},
    )


def _edge_specs() -> list[Hypothesis]:
    program = "qqq_edge"
    session = _intra_exit()
    out = []
    out.append(_h(_spec(
        "qqq_base_clock", 1, program, [_c("qqq_clock_1000", "==", 1)], session,
        stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long", min_rr=0.8,
        description="Long the first regular-session bar at or after 10:00 ET. A clock null.",
        hypothesis="A fixed clock has no edge after costs. It is the null inside the search.",
    ), program=program, role="baseline", summary="Clock null at 10:00 ET.",
       mechanism="No price condition. Exists so a real rule has to beat a clock.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_base_vwap", 1, program,
        [_c("vwap_reclaim", "==", 1), _c("qqq_rth", "==", 1)],
        _intra_exit(_c("vwap_rejection", "==", 1)),
        stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long a VWAP reclaim during the cash session. Comparison baseline.",
        hypothesis="A plain VWAP reclaim is the baseline a new rule has to beat.",
    ), program=program, role="baseline", summary="Plain VWAP reclaim baseline.",
       mechanism="Price crossing back above session VWAP.", proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_base_orb", 1, program,
        [_c("qqq_or15_break", "==", 1), _c("qqq_rth", "==", 1)], session,
        stop_feature="qqq_or15_low", target_feature="qqq_or15_target", min_rr=1.0,
        description="Long the first close above the 15-minute opening range. Comparison baseline.",
        hypothesis="A plain opening-range breakout is the baseline a filtered breakout has to beat.",
    ), program=program, role="baseline", summary="Plain 15-minute opening-range breakout.",
       mechanism="Close crosses the completed 15-minute high.", proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_base_momo", 1, program,
        [_c("momentum_5", ">", 0.002), _c("qqq_ema9_above", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long when 5-bar momentum is positive and the 9 EMA is above the 21 EMA.",
        hypothesis="Simple momentum is the baseline a filtered momentum rule has to beat.",
    ), program=program, role="baseline", summary="Simple 9/21 momentum baseline.",
       mechanism="Short-horizon momentum with EMA alignment.", proxy=False, l2=_L2_NONE))

    def _orb(key, tag, gated, summary):
        entry = [_c(f"qqq_or{tag}_break", "==", 1), _c("qqq_rth", "==", 1),
                 _c("rel_volume", ">=", 1.2), _c("vwap_deviation", ">", 0.0)]
        if gated:
            entry.append(_c("qqq_trend_gate", "==", 1))
        return _h(_spec(
            key, 1, program, entry, session,
            stop_feature=f"qqq_or{tag}_low", target_feature=f"qqq_or{tag}_target", min_rr=1.0,
            description=summary,
            hypothesis="The prior completed daily trend-and-relative-strength state changes the expectancy of an opening-range break.",
        ), program=program, role="ablation" if not gated else "engine",
           summary=summary,
           mechanism="Opening-range break, with or without the prior daily QQQ trend gate.",
           proxy=False, l2=_L2_NONE)

    out.append(_orb("qqq_orb15_trend", "15", True, "15-minute opening-range break only when the prior daily trend gate is on."))
    out.append(_orb("qqq_orb15_ungated", "15", False, "Same 15-minute break without the daily trend gate."))
    out.append(_orb("qqq_orb5_trend", "5", True, "5-minute opening-range break with the prior daily trend gate."))
    out.append(_orb("qqq_orb30_trend", "30", True, "30-minute opening-range break with the prior daily trend gate."))
    for key, gated, summary in (
        ("qqq_vwap_pullback_trend", True, "VWAP pullback from above, with the prior daily trend gate."),
        ("qqq_vwap_pullback_ungated", False, "Same VWAP pullback without the daily trend gate."),
    ):
        entry = [_c("qqq_vwap_pullback", "==", 1), _c("qqq_ema9_above", "==", 1),
                 _c("rel_volume", ">=", 0.8), _c("qqq_rth", "==", 1)]
        if gated:
            entry.append(_c("qqq_trend_gate", "==", 1))
        out.append(_h(_spec(
            key, 1, program, entry, _intra_exit(_c("vwap_rejection", "==", 1)),
            stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
            description=summary,
            hypothesis="A pullback to VWAP in an already-up day is not the same trade as a VWAP reclaim.",
        ), program=program, role="ablation" if not gated else "engine", summary=summary,
           mechanism="Price was extended above VWAP and has come back to it without crossing below.",
           proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_ema_cross_trend", 1, program,
        [_c("qqq_ema_cross_up", "==", 1), _c("rel_volume", ">=", 1.5),
         _c("qqq_trend_gate", "==", 1), _c("minute_of_day", ">=", 600),
         _c("minute_of_day", "<", 900), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="9/21 EMA cross up after 10:00 ET, with relative volume and the daily trend gate.",
        hypothesis="An EMA cross adds nothing unless the prior daily trend and volume agree.",
    ), program=program, role="engine", summary="EMA cross with trend and volume.",
       mechanism="9-bar EMA crosses above 21-bar EMA away from the open.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_pdh_trend", 1, program,
        [_c("qqq_pdh_break", "==", 1), _c("rel_volume", ">=", 1.3),
         _c("qqq_trend_gate", "==", 1), _c("vwap_deviation", ">", 0), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="First close above the prior session high, with volume and the daily trend gate.",
        hypothesis="A prior-day-high break in an existing uptrend continues more often than an ungated break.",
    ), program=program, role="engine", summary="Prior-day high break with the trend gate.",
       mechanism="Close takes out the previous session high.", proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_fail_immediate", -1, program,
        [_c("qqq_failed_auction_up", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_bar_high", target_feature="qqq_atr_target_short", min_rr=0.8,
        description="Short a failed push through the prior session high as soon as the bar closes back below it.",
        hypothesis="Entering at the failure, with no extra confirmation, is the control for the confirmed failure.",
    ), program=program, role="engine", summary="Failed upside auction, immediate entry.",
       mechanism="High took the prior high and the close rejected it. OHLCV proxy, not a trade-classified auction.",
       proxy=True, l2=_L2_DEPTH))
    out.append(_h(_spec(
        "qqq_fail_confirmed", -1, program,
        [_c("qqq_failed_auction_up", "==", 1), _c("qqq_compression_recent", "==", 1),
         _c("vwap_rejection", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_bar_high", target_feature="qqq_atr_target_short", min_rr=0.8,
        description="Short a failed upside auction only after recent range compression and a VWAP rejection.",
        hypothesis="Confirmation should improve expectancy versus entering at the failure itself. If it does not, the confirmation is dropped.",
    ), program=program, role="engine", summary="Failed auction after compression and VWAP rejection.",
       mechanism="Compression proxy, then a failed prior-high test, then a loss of VWAP.",
       proxy=True, l2=_L2_DEPTH))
    out.append(_h(_spec(
        "qqq_vol_spring_long", 1, program,
        [_c("qqq_vol_spring", "==", 1), _c("qqq_trend_gate", "==", 1),
         _c("qqq_ema9_above", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long a volatility-compression proxy only when the daily trend and the short EMA agree.",
        hypothesis="Compression forecasts expansion more reliably than it forecasts direction. The directional trade is the test.",
    ), program=program, role="engine", summary="Volatility spring, long only with trend.",
       mechanism="ATR and range compression. Direction is borrowed from the daily gate, not from the squeeze.",
       proxy=True, l2="Depth would show whether quoted size shrank with the range. This uses ATR and range only."))
    out.append(_h(_spec(
        "qqq_xmarket_catchup", 1, program,
        [_c("qqq_nq_disagreement", "==", 1), _c("qqq_trend_gate", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long QQQ when its session is down and Nasdaq futures are up on the session, in a daily uptrend.",
        hypothesis="QQQ lagging NQ is either a catch-up or noise. The holdout decides which.",
    ), program=program, role="engine", summary="QQQ lagging NQ, daily trend on.",
       mechanism="Sign disagreement between QQQ and NQ session returns.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_exhaustion_short", -1, program,
        [_c("qqq_exhaustion_up", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
        description="Short the exhaustion proxy: high relative volume, a small range, and a close in the lower half after an up move.",
        hypothesis="Effort without result is a reversal only if it survives costs. The proxy is not bid/ask absorption.",
    ), program=program, role="engine", summary="Upside exhaustion proxy.",
       mechanism="High volume and little upward close progress.",
       proxy=True, l2=_L2_DEPTH))
    out.append(_h(_spec(
        "qqq_trapped_or_short", -1, program,
        [_c("qqq_trapped_or", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_bar_high", target_feature="qqq_atr_target_short", min_rr=0.8,
        description="Short a 15-minute opening-range break that closes back inside the range on elevated volume.",
        hypothesis="Breakout participants who are back inside the range are trapped only if the reversal continues after costs.",
    ), program=program, role="engine", summary="Trapped opening-range break, short.",
       mechanism="Range break and same-bar failure with relative volume.",
       proxy=True, l2=_L2_DEPTH))
    out.append(_h(_spec(
        "qqq_power_hour_trend", 1, program,
        [_c("minute_of_day", ">=", 900), _c("minute_of_day", "<", 945),
         _c("session_return", ">=", 0.003), _c("qqq_ema9_above", "==", 1),
         _c("qqq_trend_gate", "==", 1), _c("vwap_deviation", ">", 0),
         _c("vwap_deviation", "<", 0.008), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long the 15:00–15:45 ET window when the session is already up and the daily trend gate is on.",
        hypothesis="Late-day continuation in an uptrend is a time-of-day effect, not a reason to hold overnight.",
    ), program=program, role="engine", summary="Power-hour continuation with the trend gate.",
       mechanism="Time of day plus an already-positive session.", proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_rsi_div_trend", 1, program,
        [_c("qqq_rsi_bull_div", "==", 1), _c("vwap_deviation", "<", 0),
         _c("qqq_trend_gate", "==", 1), _c("regime_vol", "==", 0), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long a 10-bar RSI higher-low against a price lower-low, below VWAP, in a quiet daily uptrend.",
        hypothesis="The two-point RSI divergence is a mean-reversion entry only while the daily trend is up.",
    ), program=program, role="engine", summary="RSI divergence dip in a daily uptrend.",
       mechanism="Price lower than 10 bars ago, RSI higher than 10 bars ago.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_fusion_vacuum", -1, program,
        [_c("qqq_failed_auction_up", "==", 1), _c("qqq_compression_recent", "==", 1),
         _c("vwap_rejection", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_bar_high", target_feature="qqq_atr_target_short",
        description="Fusion: compression proxy, failed upside auction, and VWAP rejection. Same gates as the confirmed failure, kept as the named fusion so the comparison is explicit.",
        hypothesis="Stacking the three proxies helps only if its out-of-sample expectancy beats each piece.",
    ), program=program, role="fusion", summary="Compression plus failed auction plus VWAP.",
       mechanism="Pre-registered conjunction. Not a weight fit on the holdout.",
       proxy=True, l2=_L2_DEPTH))
    out.append(_h(_spec(
        "qqq_fusion_spring_xmarket", 1, program,
        [_c("qqq_vol_spring", "==", 1), _c("qqq_nq_confirms", "==", 1),
         _c("qqq_trend_gate", "==", 1), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
        description="Long when the compression proxy, a positive NQ session return, and the daily trend gate are all on.",
        hypothesis="NQ confirmation adds value to the compression proxy only if this beats the spring alone.",
    ), program=program, role="fusion", summary="Volatility spring plus NQ confirmation.",
       mechanism="Compression proxy and same-direction Nasdaq futures.",
       proxy=True, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_fusion_trapped_vwap", -1, program,
        [_c("qqq_trapped_or", "==", 1), _c("vwap_deviation", "<", 0), _c("qqq_rth", "==", 1)],
        session, stop_feature="qqq_bar_high", target_feature="qqq_atr_target_short",
        description="Short a failed opening-range break that is also below session VWAP.",
        hypothesis="Adding a VWAP filter to the trapped-breakout short helps only if out-of-sample expectancy improves.",
    ), program=program, role="fusion", summary="Trapped opening-range break below VWAP.",
       mechanism="Failed range break and a negative VWAP deviation.",
       proxy=True, l2=_L2_DEPTH))
    return out


def _session_specs() -> list[Hypothesis]:
    program = "qqq_session"
    daily = ("1d",)
    out = []
    for key, leg, gate, summary in (
        ("qqq_on_ungated", "overnight", "all", "Hold QQQ from the close to the next open, every session."),
        ("qqq_on_trend", "overnight", "trend", "Hold the overnight leg only when the close is above its 200-session mean and ahead of SPY."),
        ("qqq_day_ungated", "day", "all", "Hold QQQ from the next open to that session's close, every session."),
        ("qqq_day_trend", "day", "trend", "Hold the cash-session leg only when the prior close passed the trend gate."),
    ):
        out.append(_h(None, key=key, program=program, role="engine", runner="overnight",
                      intervals=daily, summary=summary,
                      mechanism="Close-to-open versus open-to-close, with an optional trend gate known at the decision close.",
                      proxy=False, l2=_L2_NONE, params={"leg": leg, "gate": gate}))
    out.append(_h(_spec(
        "qqq_eod_drift", 1, program, [_c("qqq_closing_30m_first", "==", 1)],
        _intra_exit(), stop_pct=0.004, take_pct=0.004,
        description="Long the first bar of the last 30 cash minutes and exit by the next session.",
        hypothesis="The last half hour has a drift. Coarse bars cannot isolate it; a 1-hour bar that contains the window is not a 30-minute test.",
    ), program=program, role="engine", summary="Unconditional last-30-minute long.",
       mechanism="Time-of-day drift into the cash close.", proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_eod_drift_gap_down", 1, program,
        [_c("qqq_closing_30m_first", "==", 1), _c("gap_pct", "<", 0)],
        _intra_exit(), stop_pct=0.004, take_pct=0.004,
        description="Same last-30-minute long, only when the session opened below the prior close.",
        hypothesis="Conditioning the close drift on a down overnight gap changes expectancy. If it does not, the condition is noise.",
    ), program=program, role="ablation", summary="Last-30-minute long after a down gap.",
       mechanism="Close drift conditioned on the sign of the overnight gap.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_open30_fade_gap", -1, program,
        [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", ">=", 0.003)],
        _intra_exit(_c("qqq_after_open_30", "==", 1), _c("qqq_gap_filled_up", "==", 1)),
        stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
        description="Short the first bar of the session when the opening gap is at least 0.3%, and exit by 10:00 ET or when the gap fills.",
        hypothesis="A modest up gap reverses in the first 30 minutes more often than it continues, after costs.",
    ), program=program, role="engine", summary="Opening-30-minute fade of an up gap.",
       mechanism="Overnight gap up, faded during the first 30 minutes.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_open30_fade_in_range", -1, program,
        [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", ">=", 0.003),
         _c("qqq_gap_over_range", "<=", 1.0)],
        _intra_exit(_c("qqq_after_open_30", "==", 1), _c("qqq_gap_filled_up", "==", 1)),
        stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
        description="Same opening fade, only when the gap is no larger than the prior session's range.",
        hypothesis="Gaps inside the prior range fill more often than gaps that exceed it.",
    ), program=program, role="ablation", summary="Opening fade only when the gap fits inside the prior range.",
       mechanism="Gap size relative to the prior session range.",
       proxy=False, l2=_L2_NONE))
    return out


def _vix_specs() -> list[Hypothesis]:
    program = "qqq_vix"
    daily_exit = [_c("relative_strength", "<", 0)]
    control_entry = [
        _c("relative_strength", ">", 0), _c("momentum_20", ">", 0),
        _c("regime_ma200", "==", 1), _c("regime_vol", "==", 0),
    ]
    out = []
    out.append(_h(_spec(
        "qqq_trend_rs_control", 1, program, control_entry, daily_exit,
        hold=120, stop_pct=0.05, take_pct=0.10,
        description="Control copy of the prior daily trend-plus-relative-strength rule, so the VIX gate has a paired comparison. Not a new claim.",
        hypothesis="The ungated daily rule is the control. The hypothesis under test is the VIX gate.",
    ), program=program, role="control", intervals=("1d",),
       summary="Paired control: daily trend plus relative strength, no VIX gate.",
       mechanism="Close above the 200-bar mean, positive relative strength, positive 20-bar momentum, quiet volatility.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_trend_rs_vix_calm", 1, program,
        [*control_entry, _c("qqq_vix_calm", "==", 1)], daily_exit,
        hold=120, stop_pct=0.05, take_pct=0.10,
        description="The daily trend rule only when VIX is below 20 and below VIX3M. The level 20 was pre-registered and not searched.",
        hypothesis="The daily trend rule's expectancy is concentrated in calm, contango VIX regimes.",
    ), program=program, role="engine", intervals=("1d",),
       summary="Daily trend rule only in calm VIX contango.",
       mechanism="Same trend rule, plus VIX < 20 and VIX < VIX3M on the completed signal bar.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_trend_rs_vix_stress", 1, program,
        [*control_entry, _c("qqq_vix_stress", "==", 1)], daily_exit,
        hold=120, stop_pct=0.05, take_pct=0.10,
        description="The daily trend rule only when VIX is above VIX3M. A pre-registered contrast, not a claim that stress helps.",
        hypothesis="If the edge is a calm-regime effect, this contrast should be worse than the calm gate.",
    ), program=program, role="ablation", intervals=("1d",),
       summary="Daily trend rule only in VIX backwardation.",
       mechanism="Same trend rule, plus VIX > VIX3M.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(_spec(
        "qqq_orb15_vix_calm", 1, program,
        [_c("qqq_or15_break", "==", 1), _c("rel_volume", ">=", 1.2),
         _c("qqq_vix_calm", "==", 1), _c("qqq_rth", "==", 1)],
        _intra_exit(), stop_feature="qqq_or15_low", target_feature="qqq_or15_target", min_rr=1.0,
        description="15-minute opening-range break only when the prior day's VIX was below 20 and in contango.",
        hypothesis="A calm prior-day VIX state changes the intraday breakout. The level was not fit on this sample.",
    ), program=program, role="engine", summary="Opening-range break gated by prior-day calm VIX.",
       mechanism="Intraday breakout with yesterday's VIX term structure.",
       proxy=False, l2=_L2_NONE))
    out.append(_h(None, key="qqq_on_vix_calm", program=program, role="engine", runner="overnight",
                  intervals=("1d",), summary="Overnight hold only when VIX is below 20 and in contango.",
                  mechanism="Close-to-open return conditioned on the VIX gate known at that close.",
                  proxy=False, l2=_L2_NONE, params={"leg": "overnight", "gate": "vix_calm"}))
    return out


def _diverge_specs() -> list[Hypothesis]:
    program = "qqq_diverge"
    return [
        _h(_spec(
            "qqq_spy_lead_long", 1, program,
            [_c("qqq_spy_leads", "==", 1), _c("qqq_rth", "==", 1)],
            _intra_exit(), stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
            description="Long QQQ when SPY is up over 3 bars and QQQ is down over those bars.",
            hypothesis="SPY leading QQQ on a 5-minute clock is either a short-horizon catch-up or noise.",
        ), program=program, role="engine", intervals=("5m",),
           summary="SPY up, QQQ not yet, on 5-minute bars.",
           mechanism="Three-bar sign disagreement. Tested on 5-minute data because that is the clock it was written for.",
           proxy=False, l2=_L2_NONE),
        _h(_spec(
            "qqq_iwm_disagree_short", -1, program,
            [_c("qqq_iwm_disagrees", "==", 1), _c("qqq_rth", "==", 1)],
            _intra_exit(), stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
            description="Short QQQ when QQQ is up over 3 bars and IWM is down over those bars.",
            hypothesis="Nasdaq rising while small caps fall is a breadth disagreement. It predicts a QQQ reversal only if the holdout says so.",
        ), program=program, role="engine", intervals=("5m",),
           summary="QQQ up, IWM down, on 5-minute bars.",
           mechanism="Three-bar disagreement between QQQ and IWM.",
           proxy=False, l2=_L2_NONE),
    ]


def _gap_specs() -> list[Hypothesis]:
    program = "qqq_gap"
    return [
        _h(_spec(
            "qqq_gap_fill_short_small", -1, program,
            [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", "between", 0.0015, 0.006)],
            _intra_exit(_c("qqq_gap_filled_up", "==", 1)),
            stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
            description="Short a gap up between 0.15% and 0.60% and exit if price trades back to the prior close.",
            hypothesis="Small up gaps fill more often than they continue, after costs.",
        ), program=program, role="engine", summary="Fade a small up gap.",
           mechanism="Gap size band, pre-registered, not searched.", proxy=False, l2=_L2_NONE),
        _h(_spec(
            "qqq_gap_fill_long_small", 1, program,
            [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", "between", -0.006, -0.0015)],
            _intra_exit(_c("qqq_gap_filled_down", "==", 1)),
            stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
            description="Buy a gap down between 0.15% and 0.60% and exit if price trades back to the prior close.",
            hypothesis="Small down gaps fill more often than they continue, after costs.",
        ), program=program, role="engine", summary="Buy a small down gap.",
           mechanism="Symmetric small-gap band.", proxy=False, l2=_L2_NONE),
        _h(_spec(
            "qqq_gap_fill_short_inside_range", -1, program,
            [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", "between", 0.0015, 0.006),
             _c("qqq_gap_over_range", "<=", 0.5)],
            _intra_exit(_c("qqq_gap_filled_up", "==", 1)),
            stop_feature="qqq_atr_stop_short", target_feature="qqq_atr_target_short",
            description="Fade a small up gap only when it is at most half the prior session's range.",
            hypothesis="Conditioning the fill on the prior day's range changes the fill rate.",
        ), program=program, role="ablation", summary="Small up-gap fade inside half the prior range.",
           mechanism="Gap divided by the prior session range.", proxy=False, l2=_L2_NONE),
        _h(_spec(
            "qqq_gap_go_long", 1, program,
            [_c("qqq_opening_30m_first", "==", 1), _c("gap_pct", ">", 0.006),
             _c("qqq_gap_over_range", ">", 1.0)],
            _intra_exit(), stop_feature="qqq_atr_stop_long", target_feature="qqq_atr_target_long",
            description="Buy a gap up larger than 0.60% that also exceeds the prior session's range. The continuation contrast.",
            hypothesis="Gaps that exceed the prior range continue more often than they fill. This is the contrast, not a fitted threshold.",
        ), program=program, role="ablation", summary="Large gap continuation contrast.",
           mechanism="Gap larger than the prior session range.", proxy=False, l2=_L2_NONE),
    ]


ROTATION_UNIVERSE = (
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "GLD", "TLT", "SPY", "QQQ",
)


def _rotation_specs() -> list[Hypothesis]:
    program = "sector_rotation"
    rows = [
        ("rot_top1_cash200", 1, True, "Hold the one name with the best 63-day return. If SPY is below its 200-day mean, hold cash."),
        ("rot_top2_cash200", 2, True, "Hold the top two 63-day returns in equal weight, with the same SPY 200-day cash filter."),
        ("rot_top1_nocash", 1, False, "Same top-one rotation with the cash filter removed. The ablation."),
        ("rot_qqq_monthly", 1, False, "Buy QQQ at each monthly rebalance. The benchmark inside this program."),
    ]
    out = []
    for key, top_n, cash, summary in rows:
        universe = ["QQQ"] if key == "rot_qqq_monthly" else list(ROTATION_UNIVERSE)
        out.append(_h(
            None, key=key, program=program, role="baseline" if key == "rot_qqq_monthly" else "engine",
            runner="rotation", intervals=("1d",), summary=summary,
            mechanism="Monthly rebalance from the prior close, filled at the next open. Lookback 63 sessions. Cash filter is SPY versus its 200-session mean.",
            proxy=False, l2=_L2_NONE,
            params={"top_n": top_n, "cash_filter": cash, "lookback": 63, "ma_window": 200,
                    "universe": universe, "notional": 10000.0},
        ))
    return out


def all_hypotheses() -> list[Hypothesis]:
    return (_edge_specs() + _session_specs() + _vix_specs() + _diverge_specs()
            + _gap_specs() + _rotation_specs())


def hypothesis_map() -> dict[str, Hypothesis]:
    return {h.key: h for h in all_hypotheses()}
