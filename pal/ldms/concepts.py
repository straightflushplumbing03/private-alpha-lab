"""LDMS concept detectors.

Measurable, configurable implementations of the market-structure concepts the
Liquidity-to-Displacement Master Strategy is built on: liquidity pools, sweeps,
fair-value gaps, order blocks, displacement and break-of-structure.

Every function here is causal. A swing pivot at bar ``p`` only becomes visible
at bar ``p + right`` (its confirmation bar); nothing is ever read from a bar
that would not yet have closed. The look-ahead auditor in
``pal.backtest.lookahead`` is used to test this.

The functions return plain pandas objects so they can be registered as features
(``pal.ldms.features``) and used by strategies, the scanner and the dashboard.
Record-returning helpers (``detect_fvg``, ``detect_order_blocks``, ...) expose
the same logic as inspectable dicts for reporting and unit tests.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pal.data.sessions import (
    PREMARKET_OPEN,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    is_cash_session_mask,
    minute_et,
    rth_close_minutes,
    session_id,
)

# Cash session in America/New_York minutes. Early closes are shorter than
# SESSION_CLOSE_MIN; liquidity_levels uses the per-bar close.
SESSION_OPEN_MIN = REGULAR_OPEN
SESSION_CLOSE_MIN = REGULAR_CLOSE


def _ts(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(frame["ts"], utc=True)


# -- detector cache ------------------------------------------------------
# Feature computation calls the detectors repeatedly on the same frame (one
# call per registered feature, plus nested calls). The detectors are pure
# functions of the frame, so results are memoised on a cheap content
# fingerprint. The cache is bounded and keyed on content, so prefix frames used
# by the look-ahead auditor never collide with full frames.
_CACHE: "dict[tuple, object]" = {}
_CACHE_MAX = 256


def _fingerprint(frame: pd.DataFrame) -> tuple:
    if frame.empty:
        return ("empty", len(frame))
    return (len(frame), str(frame["ts"].iloc[0]), str(frame["ts"].iloc[-1]),
            float(frame["open"].iloc[0]), float(frame["close"].iloc[-1]))


def _cached(frame: pd.DataFrame, name: str, fn):
    key = (name,) + _fingerprint(frame)
    if key in _CACHE:
        return _CACHE[key]
    val = fn()
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = val
    return val


def clear_cache() -> None:
    """Drop cached detector results (used by tests)."""
    _CACHE.clear()


def memo(fn):
    """Memoise a detector whose first positional argument is the frame.

    Other arguments are part of the cache key so different parameterisations
    never collide.
    """
    @functools.wraps(fn)
    def wrapper(frame, *args, **kwargs):
        key = (fn.__name__, repr(args), repr(sorted(kwargs.items()))) + _fingerprint(frame)
        if key in _CACHE:
            return _CACHE[key]
        val = fn(frame, *args, **kwargs)
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = val
        return val
    return wrapper


def _minute_of_day(frame: pd.DataFrame) -> np.ndarray:
    """Minutes since midnight America/New_York, not UTC."""
    return minute_et(_ts(frame)).to_numpy()


@memo
def atr(frame: pd.DataFrame, window: int = 14) -> pd.Series:
    """Average true range (rolling mean of true range)."""
    high, low, close = frame["high"], frame["low"], frame["close"]
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(window, min_periods=1).mean()


# -- confirmed swing points ----------------------------------------------
@memo
def confirmed_swings(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                     ) -> pd.DataFrame:
    """Swing highs/lows with the bar at which each becomes *confirmed*.

    A pivot at bar ``p`` is a swing high when ``high[p]`` is the maximum of the
    ``left + right + 1`` bars centred on ``p``; it is only knowable at
    ``p + right``. The returned frame carries ``confirmed_at`` for that reason.
    """
    n = len(frame)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    win = left + right + 1
    roll_max = pd.Series(high).rolling(win, center=True).max().to_numpy()
    roll_min = pd.Series(low).rolling(win, center=True).min().to_numpy()
    rows = []
    for p in range(n):
        c = p + right
        if c >= n:
            break
        if np.isfinite(roll_max[p]) and high[p] == roll_max[p]:
            rows.append({"kind": "high", "pivot_index": p, "price": float(high[p]),
                         "confirmed_at": c, "ts": str(ts[p]),
                         "confirmed_ts": str(ts[c])})
        if np.isfinite(roll_min[p]) and low[p] == roll_min[p]:
            rows.append({"kind": "low", "pivot_index": p, "price": float(low[p]),
                         "confirmed_at": c, "ts": str(ts[p]),
                         "confirmed_ts": str(ts[c])})
    return pd.DataFrame(rows, columns=["kind", "pivot_index", "price",
                                       "confirmed_at", "ts", "confirmed_ts"])


def _last_confirmed(swings: pd.DataFrame, kind: str, n: int) -> np.ndarray:
    """Price of the most recent confirmed swing of ``kind`` at each bar."""
    out = np.full(n, np.nan)
    sub = swings[swings["kind"] == kind] if not swings.empty else swings
    for _, r in sub.iterrows():
        c = int(r["confirmed_at"])
        if c < n:
            out[c] = float(r["price"])
    return pd.Series(out).ffill().to_numpy()


def swing_high_level(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                     ) -> pd.Series:
    """Causal series of the last confirmed swing-high price."""
    swings = confirmed_swings(frame, left=left, right=right)
    return pd.Series(_last_confirmed(swings, "high", len(frame)), index=frame.index)


def swing_low_level(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                    ) -> pd.Series:
    """Causal series of the last confirmed swing-low price."""
    swings = confirmed_swings(frame, left=left, right=right)
    return pd.Series(_last_confirmed(swings, "low", len(frame)), index=frame.index)


def equal_levels(swings: pd.DataFrame, *, tol_frac: float = 0.001) -> pd.DataFrame:
    """Equal highs / equal lows: consecutive same-kind swings within tolerance."""
    rows = []
    if swings.empty:
        return pd.DataFrame(rows, columns=["kind", "price", "first_ts", "second_ts",
                                           "confirmed_at"])
    for kind in ("high", "low"):
        sub = swings[swings["kind"] == kind].sort_values("pivot_index")
        prev = None
        for _, r in sub.iterrows():
            if prev is not None:
                tol = tol_frac * float(r["price"])
                if abs(float(r["price"]) - float(prev["price"])) <= tol:
                    rows.append({
                        "kind": kind,
                        "price": float((r["price"] + prev["price"]) / 2.0),
                        "first_ts": prev["ts"], "second_ts": r["ts"],
                        "confirmed_at": int(r["confirmed_at"]),
                    })
            prev = r
    return pd.DataFrame(rows, columns=["kind", "price", "first_ts", "second_ts",
                                       "confirmed_at"])


# -- liquidity pools -----------------------------------------------------
@memo
def liquidity_levels(frame: pd.DataFrame, *, left: int = 2, right: int = 2,
                     include_premarket: bool = True) -> list[dict]:
    """Named liquidity levels with a timestamp, price, source and validity.

    Every level records the bar index at which it becomes *known* so callers
    never use a level before it existed.
    """
    ts = _ts(frame)
    # Session date, not the UTC calendar date. A CME session that crosses
    # midnight stays one session, and the previous session's high is the
    # prior completed session (shift once), known at the first bar of the next.
    session = session_id(ts)
    week = pd.to_datetime(session).dt.strftime("%G-%V")
    mod = _minute_of_day(frame)
    close_min = rth_close_minutes(ts).to_numpy()
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    n = len(frame)
    levels: list[dict] = []

    session_arr = session.to_numpy()
    week_arr = week.to_numpy()
    prev_day_high = pd.Series(high).groupby(session_arr, sort=True).max().shift(1)
    prev_day_low = pd.Series(low).groupby(session_arr, sort=True).min().shift(1)
    prev_week_high = pd.Series(high).groupby(week_arr, sort=True).max().shift(1)
    prev_week_low = pd.Series(low).groupby(week_arr, sort=True).min().shift(1)
    first_of_day = ~pd.Series(session_arr).duplicated().to_numpy()
    first_of_week = ~pd.Series(week_arr).duplicated().to_numpy()
    for i in range(n):
        if first_of_day[i]:
            key = session_arr[i]
            if key in prev_day_high.index and np.isfinite(prev_day_high.loc[key]):
                levels.append({"source": "prev_day_high", "price": float(prev_day_high.loc[key]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})
                levels.append({"source": "prev_day_low", "price": float(prev_day_low.loc[key]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})
        if first_of_week[i]:
            w = week_arr[i]
            if w in prev_week_high.index and np.isfinite(prev_week_high.loc[w]):
                levels.append({"source": "prev_week_high", "price": float(prev_week_high.loc[w]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})
                levels.append({"source": "prev_week_low", "price": float(prev_week_low.loc[w]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})

    # Premarket is 04:00–09:30 New York on a cash session day, not "anything
    # before 13:30 UTC".
    cash = is_cash_session_mask(ts).to_numpy()
    in_pre = cash & (mod >= PREMARKET_OPEN) & (mod < REGULAR_OPEN)
    in_reg = cash & (mod >= REGULAR_OPEN) & (mod <= close_min)
    if include_premarket and in_pre.any():
        pre = pd.Series(np.where(in_pre, high, np.nan))
        pre_lo = pd.Series(np.where(in_pre, low, np.nan))
        # expanding ignores the NaNs outside the premarket window. cummax would
        # drop the level at the first regular-session bar.
        pre_high = pre.groupby(session_arr).transform(lambda s: s.expanding().max())
        pre_low = pre_lo.groupby(session_arr).transform(lambda s: s.expanding().min())
        for i in range(n):
            if in_reg[i] and np.isfinite(pre_high.iloc[i]):
                levels.append({"source": "premarket_high", "price": float(pre_high.iloc[i]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})
                levels.append({"source": "premarket_low", "price": float(pre_low.iloc[i]),
                               "known_at_index": i, "ts": str(ts.iloc[i])})
    # Swing-based liquidity (external / internal) from confirmed pivots.
    swings = confirmed_swings(frame, left=left, right=right)
    for _, r in swings.iterrows():
        levels.append({"source": f"swing_{r['kind']}", "price": float(r["price"]),
                       "known_at_index": int(r["confirmed_at"]), "ts": r["confirmed_ts"]})
    return levels


# -- liquidity sweeps ----------------------------------------------------
@memo
def detect_sweeps(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                  ) -> pd.DataFrame:
    """Sweeps of the last confirmed swing low/high, with depth and reclaim.

    A bullish sweep is a bar whose low trades *below* the last confirmed swing
    low but whose close reclaims back above it. A bearish sweep is the mirror.
    """
    n = len(frame)
    sh = swing_high_level(frame, left=left, right=right).to_numpy()
    sl = swing_low_level(frame, left=left, right=right).to_numpy()
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    rows = []
    for i in range(n):
        if np.isfinite(sl[i]) and low[i] < sl[i] and close[i] > sl[i]:
            rows.append({"index": i, "ts": str(ts[i]), "side": "bullish",
                         "level": float(sl[i]), "extreme": float(low[i]),
                         "depth": float((sl[i] - low[i]) / sl[i]),
                         "internal": False})
        if np.isfinite(sh[i]) and high[i] > sh[i] and close[i] < sh[i]:
            rows.append({"index": i, "ts": str(ts[i]), "side": "bearish",
                         "level": float(sh[i]), "extreme": float(high[i]),
                         "depth": float((high[i] - sh[i]) / sh[i]),
                         "internal": False})
    return pd.DataFrame(rows, columns=["index", "ts", "side", "level", "extreme",
                                       "depth", "internal"])


@memo
def sweep_flags(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                ) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Return (bull_flag, bear_flag, bull_level, bear_level) as causal series.

    ``bull_level`` is the swept swing-low price at a bullish sweep (the natural
    stop reference); it forward-fills until the next sweep.
    """
    sweeps = detect_sweeps(frame, left=left, right=right)
    n = len(frame)
    bull = np.zeros(n, dtype=int)
    bear = np.zeros(n, dtype=int)
    bull_level = np.full(n, np.nan)
    bear_level = np.full(n, np.nan)
    for _, r in sweeps.iterrows():
        i = int(r["index"])
        if r["side"] == "bullish":
            bull[i] = 1
            bull_level[i] = float(r["level"])
        else:
            bear[i] = 1
            bear_level[i] = float(r["level"])
    idx = frame.index
    return (pd.Series(bull, index=idx), pd.Series(bear, index=idx),
            pd.Series(bull_level, index=idx).ffill(), pd.Series(bear_level, index=idx).ffill())


# -- displacement --------------------------------------------------------
@memo
def displacement(frame: pd.DataFrame, *, atr_window: int = 14, k: float = 1.5
                 ) -> tuple[pd.Series, pd.Series]:
    """Directional displacement: an outsized body in one direction.

    Returns (up_flag, down_flag). A bar displaces up when its body is at least
    ``k`` ATRs and it closes above the previous bar's high.
    """
    a = atr(frame, atr_window)
    body = (frame["close"] - frame["open"]).abs()
    up = (frame["close"] > frame["open"]) & (body >= k * a) & (
        frame["close"] > frame["high"].shift(1))
    down = (frame["close"] < frame["open"]) & (body >= k * a) & (
        frame["close"] < frame["low"].shift(1))
    return up.astype(int), down.astype(int)


# -- fair value gaps -----------------------------------------------------
@dataclass
class FVG:
    index: int
    ts: str
    direction: int  # +1 bullish, -1 bearish
    lower: float
    upper: float
    size: float
    atr_norm: float
    filled: bool = False
    fill_index: int | None = None
    invalidated: bool = False
    midpoint: float = 0.0
    from_displacement: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@memo
def detect_fvg(frame: pd.DataFrame, *, atr_window: int = 14,
               min_atr: float = 0.25, require_displacement: bool = False
               ) -> list[FVG]:
    """Three-candle fair-value gaps, with fill tracking.

    Bullish FVG: ``low[i] > high[i-2]``; bearish: ``high[i] < low[i-2]``. Gaps
    smaller than ``min_atr`` ATRs are ignored as noise. Fills are tracked on
    bars strictly after formation.
    """
    n = len(frame)
    a = atr(frame, atr_window).to_numpy()
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    disp_up, disp_down = displacement(frame, atr_window=atr_window)
    dup = disp_up.to_numpy()
    ddn = disp_down.to_numpy()

    out: list[FVG] = []
    for i in range(2, n):
        if not np.isfinite(a[i]) or a[i] <= 0:
            continue
        if low[i] > high[i - 2]:
            lo, hi = float(high[i - 2]), float(low[i])
            size = hi - lo
            if size >= min_atr * a[i]:
                disp = bool(dup[i] or dup[i - 1])
                if require_displacement and not disp:
                    continue
                out.append(FVG(i, str(ts[i]), 1, lo, hi, size, size / a[i],
                               midpoint=(lo + hi) / 2.0, from_displacement=disp))
        elif high[i] < low[i - 2]:
            lo, hi = float(high[i]), float(low[i - 2])
            size = hi - lo
            if size >= min_atr * a[i]:
                disp = bool(ddn[i] or ddn[i - 1])
                if require_displacement and not disp:
                    continue
                out.append(FVG(i, str(ts[i]), -1, lo, hi, size, size / a[i],
                               midpoint=(lo + hi) / 2.0, from_displacement=disp))

    # Fill tracking (post-formation only).
    for g in out:
        for j in range(g.index + 1, n):
            if g.direction > 0 and low[j] <= g.lower:
                g.filled = True
                g.fill_index = j
                break
            if g.direction < 0 and high[j] >= g.upper:
                g.filled = True
                g.fill_index = j
                break
    return out


def active_fvg_zone(frame: pd.DataFrame, direction: int, *, atr_window: int = 14,
                    min_atr: float = 0.25) -> tuple[np.ndarray, np.ndarray]:
    """Lower/upper bounds of the most recent *unfilled* FVG in ``direction``.

    A gap becomes active at its formation bar and is cleared once price fills
    it. Returns two arrays aligned to ``frame`` (NaN where no active gap).
    """
    n = len(frame)
    fvgs = detect_fvg(frame, atr_window=atr_window, min_atr=min_atr)
    lower = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    for g in fvgs:
        if g.direction != direction:
            continue
        end = g.fill_index if g.fill_index is not None else n - 1
        lower[g.index:end + 1] = g.lower
        upper[g.index:end + 1] = g.upper
    return lower, upper


# -- order blocks --------------------------------------------------------
@dataclass
class OrderBlock:
    index: int
    ts: str
    direction: int  # +1 bullish OB (support), -1 bearish OB (resistance)
    lower: float
    upper: float
    origin_index: int
    revisits: int = 0
    first_revisit: int | None = None
    mitigated: bool = False
    invalidated: bool = False
    invalid_index: int | None = None
    from_displacement: bool = True

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@memo
def detect_order_blocks(frame: pd.DataFrame, *, atr_window: int = 14,
                        k: float = 1.5) -> list[OrderBlock]:
    """Order blocks: the last opposing candle before a displacement leg.

    Bullish OB: the last down candle before an up-displacement; its zone is that
    candle's ``[low, high]``. Bearish OB: the mirror. Mitigation is a revisit
    into the zone; invalidation is a close beyond the far side.
    """
    n = len(frame)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    open_ = frame["open"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    dup, ddn = displacement(frame, atr_window=atr_window, k=k)
    dup = dup.to_numpy()
    ddn = ddn.to_numpy()

    blocks: list[OrderBlock] = []
    last_down = None
    last_up = None
    for i in range(n):
        if close[i] < open_[i]:
            last_down = i
        if close[i] > open_[i]:
            last_up = i
        if dup[i] and last_down is not None and i - last_down <= 5:
            blocks.append(OrderBlock(i, str(ts[i]), 1,
                                     float(low[last_down]), float(high[last_down]),
                                     origin_index=last_down))
            last_down = None
        if ddn[i] and last_up is not None and i - last_up <= 5:
            blocks.append(OrderBlock(i, str(ts[i]), -1,
                                     float(low[last_up]), float(high[last_up]),
                                     origin_index=last_up))
            last_up = None

    for b in blocks:
        for j in range(b.index + 1, n):
            if b.direction > 0:
                if low[j] <= b.upper:
                    b.revisits += 1
                    if b.first_revisit is None:
                        b.first_revisit = j
                    b.mitigated = True
                if close[j] < b.lower:
                    b.invalidated = True
                    b.invalid_index = j
                    break
            else:
                if high[j] >= b.lower:
                    b.revisits += 1
                    if b.first_revisit is None:
                        b.first_revisit = j
                    b.mitigated = True
                if close[j] > b.upper:
                    b.invalidated = True
                    b.invalid_index = j
                    break
    return blocks


def active_ob_zone(frame: pd.DataFrame, direction: int, *, atr_window: int = 14,
                   k: float = 1.5) -> tuple[np.ndarray, np.ndarray]:
    """Lower/upper bounds of the most recent *still-valid* order block.

    A block is active from its formation bar until the bar that invalidates it
    (a close beyond the far side). Earlier bars keep the zone: invalidation is
    only applied at the bar it happens, so this stays causal.
    """
    n = len(frame)
    blocks = detect_order_blocks(frame, atr_window=atr_window, k=k)
    lower = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    for b in blocks:
        if b.direction != direction:
            continue
        end = b.invalid_index if b.invalid_index is not None else n - 1
        lower[b.index:end + 1] = b.lower
        upper[b.index:end + 1] = b.upper
    return lower, upper


# -- market structure ----------------------------------------------------
@memo
def market_structure(frame: pd.DataFrame, *, left: int = 2, right: int = 2
                     ) -> pd.DataFrame:
    """Break of structure and market-structure shift, with confirmation timing.

    A bullish BOS is a close above the last confirmed swing high; a bearish BOS
    is a close below the last confirmed swing low. The *shift* (MSS) is a BOS in
    the opposite direction to the prior structural trend.
    """
    n = len(frame)
    sh = swing_high_level(frame, left=left, right=right).to_numpy()
    sl = swing_low_level(frame, left=left, right=right).to_numpy()
    close = frame["close"].to_numpy(dtype=float)
    ts = frame["ts"].to_numpy()
    rows = []
    trend = 0  # 1 up, -1 down
    for i in range(n):
        if np.isfinite(sh[i]) and close[i] > sh[i] and trend != 1:
            rows.append({"index": i, "ts": str(ts[i]), "kind": "bullish_bos",
                         "level": float(sh[i]), "shift": trend == -1})
            trend = 1
        elif np.isfinite(sl[i]) and close[i] < sl[i] and trend != -1:
            rows.append({"index": i, "ts": str(ts[i]), "kind": "bearish_bos",
                         "level": float(sl[i]), "shift": trend == 1})
            trend = -1
    return pd.DataFrame(rows, columns=["index", "ts", "kind", "level", "shift"])


@memo
def bos_flags(frame: pd.DataFrame, *, left: int = 2, right: int = 2
              ) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """(bos_up, bos_down, mss_up, mss_down) as causal 0/1 series."""
    ms = market_structure(frame, left=left, right=right)
    n = len(frame)
    bos_up = np.zeros(n, dtype=int)
    bos_dn = np.zeros(n, dtype=int)
    mss_up = np.zeros(n, dtype=int)
    mss_dn = np.zeros(n, dtype=int)
    for _, r in ms.iterrows():
        i = int(r["index"])
        if r["kind"] == "bullish_bos":
            bos_up[i] = 1
            if r["shift"]:
                mss_up[i] = 1
        else:
            bos_dn[i] = 1
            if r["shift"]:
                mss_dn[i] = 1
    idx = frame.index
    return (pd.Series(bos_up, index=idx), pd.Series(bos_dn, index=idx),
            pd.Series(mss_up, index=idx), pd.Series(mss_dn, index=idx))
