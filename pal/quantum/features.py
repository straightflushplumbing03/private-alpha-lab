"""Causal OHLCV proxies for PAL Quantum.

Every feature uses only the current bar and bars before it. Order-book
imbalance, depth, and bid/ask pressure are NOT measured. Where a name sounds
like microstructure, the description says it is a proxy and what it actually
uses (range, volume, wick location, VWAP).

A bar-spacing guard uses the trailing gap between bars, never the future, so a
15-minute opening range is not invented from a 1-hour bar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.data.sessions import (
    REGULAR_OPEN,
    is_cash_session_mask,
    minute_et,
    rth_close_minutes,
)
from pal.features import (
    atr_14,
    close_location,
    gap_pct,
    momentum_5,
    prior_session_high,
    prior_session_low,
    register,
    rel_volume,
    rsi_14,
    vwap_deviation,
    vwap_rejection,
)


def _ts(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(frame["ts"], utc=True)


def _day(frame: pd.DataFrame) -> pd.Series:
    return _ts(frame).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")


def _flag(mask: pd.Series) -> pd.Series:
    return mask.fillna(False).astype(int)


def _trailing_spacing(frame: pd.DataFrame) -> pd.Series:
    """Minutes since the previous bar. Trailing median, so the future cannot change it."""
    delta = _ts(frame).diff().dt.total_seconds() / 60.0
    return delta.rolling(20, min_periods=3).median()


def _or_level(frame: pd.DataFrame, column: str, window: int) -> pd.Series:
    spacing = _trailing_spacing(frame)
    too_coarse = spacing > float(window)
    ts = _ts(frame)
    minutes = minute_et(ts)
    cash = is_cash_session_mask(ts)
    in_window = cash & (minutes >= REGULAR_OPEN) & (minutes < REGULAR_OPEN + window)
    values = pd.to_numeric(frame[column], errors="coerce").where(in_window)
    day = _day(frame)
    if column == "low":
        running = values.groupby(day).transform(lambda s: s.expanding().min())
    else:
        running = values.groupby(day).transform(lambda s: s.expanding().max())
    known = cash & (minutes >= REGULAR_OPEN + window)
    # NaN spacing (warmup) does not count as coarse: both the full series and a
    # prefix see the same NaN at that bar.
    coarse = too_coarse.fillna(False)
    return running.where(known & ~coarse)


def _first_cross(frame: pd.DataFrame, level: pd.Series) -> pd.Series:
    above = frame["close"] > level
    prev = above.groupby(_day(frame)).shift(1)
    prev = prev.fillna(False).astype(bool)
    return _flag(above & ~prev & level.notna())


def _ema(close: pd.Series, span: int) -> pd.Series:
    return close.ewm(span=span, adjust=False).mean()


def _optional_number(frame: pd.DataFrame, *names: str) -> pd.Series | None:
    for name in names:
        if name in frame.columns:
            return pd.to_numeric(frame[name], errors="coerce")
    return None


@register("qqq_rth", "1 during the cash session, from 09:30 until that day's close. Holidays are 0.")
def qqq_rth(f):
    ts = _ts(f)
    minutes = minute_et(ts)
    close_min = rth_close_minutes(ts)
    cash = is_cash_session_mask(ts)
    return _flag(cash & (minutes >= REGULAR_OPEN) & (minutes < close_min))


@register("qqq_new_session", "1 on the first bar of a new New York cash date. Exit signal for intraday holds.")
def qqq_new_session(f):
    day = _day(f)
    changed = day.ne(day.shift(1))
    if len(changed):
        changed.iloc[0] = False
    return changed.astype(int)


@register("qqq_clock_1000", "1 on the first regular-session bar at or after 10:00 ET. A clock null, not a price signal.")
def qqq_clock_1000(f):
    minutes = minute_et(_ts(f))
    prev = minutes.shift(1)
    return _flag(qqq_rth(f).astype(bool) & (minutes >= 600) & (prev < 600))


def _register_or(window: int, tag: str) -> None:
    @register(f"qqq_or{tag}_high", f"High of the first {window} cash minutes. NaN until the window closes, and NaN when bars are coarser than the window.")
    def or_high(f, window=window):
        return _or_level(f, "high", window)

    @register(f"qqq_or{tag}_low", f"Low of the first {window} cash minutes. Same availability rules as the high.")
    def or_low(f, window=window):
        return _or_level(f, "low", window)

    @register(f"qqq_or{tag}_break", f"1 when close first trades above the completed {window}-minute opening-range high.")
    def or_break(f, window=window):
        return _first_cross(f, _or_level(f, "high", window))

    @register(f"qqq_or{tag}_target", f"Opening-range high plus 1.5 times the {window}-minute range. A price, known once the range is complete.")
    def or_target(f, window=window):
        hi = _or_level(f, "high", window)
        lo = _or_level(f, "low", window)
        return hi + 1.5 * (hi - lo)

    # Keep the functions reachable for tests that call them by name.
    or_high.__name__ = f"qqq_or{tag}_high"
    or_low.__name__ = f"qqq_or{tag}_low"
    or_break.__name__ = f"qqq_or{tag}_break"
    or_target.__name__ = f"qqq_or{tag}_target"


_register_or(5, "5")
_register_or(15, "15")
_register_or(30, "30")


@register("qqq_ema9_above", "1 when the 9-bar EMA is above the 21-bar EMA.")
def qqq_ema9_above(f):
    close = f["close"]
    return _flag(_ema(close, 9) > _ema(close, 21))


@register("qqq_ema_cross_up", "1 on the bar the 9-bar EMA crosses above the 21-bar EMA.")
def qqq_ema_cross_up(f):
    above = qqq_ema9_above(f).astype(bool)
    prev = above.shift(1)
    prev = prev.fillna(False).astype(bool)
    return _flag(above & ~prev)


@register(
    "qqq_vwap_pullback",
    "1 when price was at least 0.15% above session VWAP within the prior 6 bars and is now between 0 and 0.08% above VWAP. "
    "This is a pullback, not a cross up from below VWAP.",
)
def qqq_vwap_pullback(f):
    dev = vwap_deviation(f)
    was = dev.shift(1).rolling(6).max() >= 0.0015
    near = (dev >= 0) & (dev <= 0.0008)
    return _flag(was & near)


@register(
    "qqq_rsi_bull_div",
    "1 when the low is below the low 10 bars ago and RSI-14 is above RSI-14 from that same bar. "
    "A two-point proxy, not a swing-labelled divergence.",
)
def qqq_rsi_bull_div(f):
    rsi = rsi_14(f)
    low = f["low"]
    return _flag((low < low.shift(10)) & (rsi > rsi.shift(10)))


@register(
    "qqq_liq_compression",
    "OHLCV proxy for liquidity compression: bar range and volume both below their trailing 20-bar medians, "
    "and ATR-14 below its trailing 50-bar median. Not order-book depth.",
)
def qqq_liq_compression(f):
    rng = (f["high"] - f["low"]) / f["close"].replace(0, np.nan)
    vol = f["volume"]
    atr = atr_14(f)
    narrow = rng < rng.rolling(20).median()
    quiet = vol < vol.rolling(20).median()
    tight = atr < atr.rolling(50).median()
    return _flag(narrow & quiet & tight)


@register("qqq_compression_recent", "1 when the compression proxy was on during any of the prior 8 bars, not including this bar.")
def qqq_compression_recent(f):
    prior = qqq_liq_compression(f).shift(1)
    return _flag(prior.rolling(8).max() >= 1)


@register(
    "qqq_failed_auction_up",
    "OHLCV proxy for a failed auction up: high took the prior session high and the close finished back below it "
    "in the bottom 40% of the bar. Not a classified aggressive-trade count.",
)
def qqq_failed_auction_up(f):
    level = prior_session_high(f)
    return _flag((f["high"] > level) & (f["close"] < level) & (close_location(f) <= 0.4))


@register(
    "qqq_vol_spring",
    "1 when ATR-14 is below 60% of its trailing 100-bar median and the compression proxy is on. "
    "Forecasts compression, not direction.",
)
def qqq_vol_spring(f):
    atr = atr_14(f)
    tight = atr < 0.6 * atr.rolling(100).median()
    return _flag(tight & (qqq_liq_compression(f) == 1))


@register(
    "qqq_exhaustion_up",
    "OHLCV proxy for buying exhaustion: relative volume at least 1.8, range below its 20-bar median, "
    "5-bar momentum still positive, close in the bottom 45% of the bar. Not bid/ask absorption.",
)
def qqq_exhaustion_up(f):
    rng = (f["high"] - f["low"]) / f["close"].replace(0, np.nan)
    return _flag(
        (rel_volume(f) >= 1.8)
        & (rng < rng.rolling(20).median())
        & (momentum_5(f) > 0)
        & (close_location(f) <= 0.45)
    )


@register(
    "qqq_trapped_or",
    "1 when the bar trades above the 15-minute opening-range high, closes back below it, and relative volume is at least 1.2. "
    "A trapped-breakout proxy. It does not require the close to stay above VWAP.",
)
def qqq_trapped_or(f):
    orh = _or_level(f, "high", 15)
    return _flag((f["high"] > orh) & (f["close"] < orh) & (rel_volume(f) >= 1.2))


@register("qqq_bar_high", "This bar's high, as a price level for a structural stop.")
def qqq_bar_high(f):
    return pd.to_numeric(f["high"], errors="coerce")


@register("qqq_bar_low", "This bar's low, as a price level for a structural stop.")
def qqq_bar_low(f):
    return pd.to_numeric(f["low"], errors="coerce")


@register("qqq_atr_stop_long", "Close minus ATR-14. A long stop price known at the signal bar.")
def qqq_atr_stop_long(f):
    return f["close"] - atr_14(f)


@register("qqq_atr_target_long", "Close plus 1.5 ATR-14. A long target price known at the signal bar.")
def qqq_atr_target_long(f):
    return f["close"] + 1.5 * atr_14(f)


@register("qqq_atr_stop_short", "Close plus ATR-14. A short stop price known at the signal bar.")
def qqq_atr_stop_short(f):
    return f["close"] + atr_14(f)


@register("qqq_atr_target_short", "Close minus 1.5 ATR-14. A short target price known at the signal bar.")
def qqq_atr_target_short(f):
    return f["close"] - 1.5 * atr_14(f)


@register("qqq_pdh_break", "1 on the first bar of the cash date that closes above the prior session high.")
def qqq_pdh_break(f):
    return _first_cross(f, prior_session_high(f))


@register(
    "qqq_trend_gate",
    "1 when the attached prior completed session closed above its 200-session mean and its 20-session "
    "return beat the benchmark. NaN when those columns are absent. Does not use today's close.",
)
def qqq_trend_gate(f):
    above = _optional_number(f, "prior_above_ma200")
    rs = _optional_number(f, "prior_rs20")
    if above is None or rs is None:
        return pd.Series(np.nan, index=f.index)
    ok = above.notna() & rs.notna()
    flag = (above == 1) & (rs > 0) & ok
    return flag.astype(float).where(ok, np.nan)


def _vix_pair(f: pd.DataFrame) -> tuple[pd.Series, pd.Series] | None:
    # Intraday frames carry the prior completed day. Daily frames carry the
    # completed bar's own close, which the engine fills on the next bar.
    vix = _optional_number(f, "prior_vix", "vix_close")
    vix3 = _optional_number(f, "prior_vix3m", "vix3m_close")
    if vix is None or vix3 is None:
        return None
    return vix, vix3


@register(
    "qqq_vix_calm",
    "1 when VIX is below 20 and below VIX3M. The level 20 is pre-registered and was not searched. "
    "Intraday bars use the prior completed VIX day. NaN without VIX columns.",
)
def qqq_vix_calm(f):
    pair = _vix_pair(f)
    if pair is None:
        return pd.Series(np.nan, index=f.index)
    vix, vix3 = pair
    ok = vix.notna() & vix3.notna()
    flag = (vix < 20) & (vix < vix3) & ok
    return flag.astype(float).where(ok, np.nan)


@register(
    "qqq_vix_stress",
    "1 when VIX is above VIX3M (backwardation). NaN without VIX columns.",
)
def qqq_vix_stress(f):
    pair = _vix_pair(f)
    if pair is None:
        return pd.Series(np.nan, index=f.index)
    vix, vix3 = pair
    ok = vix.notna() & vix3.notna()
    flag = (vix > vix3) & ok
    return flag.astype(float).where(ok, np.nan)


@register(
    "qqq_nq_confirms",
    "1 when the attached NQ cash-session return, as of this bar, is positive. NaN without nq_session_ret. "
    "Futures are the continuous Yahoo series when that is the source; rolls are not stitched.",
)
def qqq_nq_confirms(f):
    ret = _optional_number(f, "nq_session_ret")
    if ret is None:
        return pd.Series(np.nan, index=f.index)
    return (ret > 0).astype(float).where(ret.notna(), np.nan)


@register(
    "qqq_nq_disagreement",
    "1 when QQQ's session return is negative and the attached NQ session return is positive. "
    "NaN without nq_session_ret. A cross-market proxy, not a lead-lag coefficient.",
)
def qqq_nq_disagreement(f):
    nq = _optional_number(f, "nq_session_ret")
    if nq is None:
        return pd.Series(np.nan, index=f.index)
    from pal.features import session_return
    own = session_return(f)
    ok = nq.notna() & own.notna()
    return ((own < 0) & (nq > 0) & ok).astype(float).where(ok, np.nan)


@register(
    "qqq_spy_leads",
    "1 when the attached SPY close is up more than 0.1% over 3 bars and QQQ is down over those same 3 bars. "
    "NaN without spy_close. The SPY close is an as-of join, not a future bar.",
)
def qqq_spy_leads(f):
    spy = _optional_number(f, "spy_close")
    if spy is None:
        return pd.Series(np.nan, index=f.index)
    spy_ret = spy.pct_change(3)
    own = f["close"].pct_change(3)
    ok = spy_ret.notna() & own.notna()
    return ((spy_ret > 0.001) & (own < 0) & ok).astype(float).where(ok, np.nan)


@register(
    "qqq_iwm_disagrees",
    "1 when QQQ is up more than 0.1% over 3 bars and the attached IWM close is down over those bars. "
    "NaN without iwm_close.",
)
def qqq_iwm_disagrees(f):
    iwm = _optional_number(f, "iwm_close")
    if iwm is None:
        return pd.Series(np.nan, index=f.index)
    iwm_ret = iwm.pct_change(3)
    own = f["close"].pct_change(3)
    ok = iwm_ret.notna() & own.notna()
    return ((own > 0.001) & (iwm_ret < 0) & ok).astype(float).where(ok, np.nan)


@register("qqq_opening_30m_first", "1 on the first cash bar of 09:30–10:00 ET.")
def qqq_opening_30m_first(f):
    ts = _ts(f)
    minutes = minute_et(ts)
    cash = is_cash_session_mask(ts)
    inside = cash & (minutes >= REGULAR_OPEN) & (minutes < REGULAR_OPEN + 30)
    prev = inside.astype(int).shift(1).fillna(0).astype(int)
    return _flag(inside & (prev == 0))


@register("qqq_closing_30m_first", "1 on the first bar of the last 30 cash minutes, including early closes.")
def qqq_closing_30m_first(f):
    from pal.features import is_closing_30m
    flag = is_closing_30m(f).astype(int)
    prev = flag.shift(1).fillna(0).astype(int)
    return _flag((flag == 1) & (prev == 0))


@register("qqq_after_open_30", "1 on the first cash bar at or after 10:00 ET.")
def qqq_after_open_30(f):
    minutes = minute_et(_ts(f))
    prev = minutes.shift(1)
    return _flag(qqq_rth(f).astype(bool) & (minutes >= 600) & (prev < 600))


def _prior_close(frame: pd.DataFrame) -> pd.Series:
    from pal.features import _prior_session
    return _prior_session(frame, "close", "last")


@register("qqq_prior_range_pct", "Prior session high-low range divided by the prior session close.")
def qqq_prior_range_pct(f):
    hi = prior_session_high(f)
    lo = prior_session_low(f)
    prev = _prior_close(f).replace(0, np.nan)
    return (hi - lo) / prev


@register("qqq_gap_over_range", "Absolute opening gap divided by the prior session range. NaN when the range is 0.")
def qqq_gap_over_range(f):
    gap = gap_pct(f).abs()
    rng = qqq_prior_range_pct(f).replace(0, np.nan)
    return gap / rng


@register("qqq_gap_filled_up", "1 when an up gap's bar low has traded back to the prior close or below.")
def qqq_gap_filled_up(f):
    prior = _prior_close(f)
    return _flag((gap_pct(f) > 0) & (f["low"] <= prior))


@register("qqq_gap_filled_down", "1 when a down gap's bar high has traded back to the prior close or above.")
def qqq_gap_filled_down(f):
    prior = _prior_close(f)
    return _flag((gap_pct(f) < 0) & (f["high"] >= prior))


# Imported so a reader sees the rejection feature is reused, not redefined.
_USED = (vwap_rejection,)
