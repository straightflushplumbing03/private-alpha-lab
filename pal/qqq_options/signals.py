"""The three intraday momentum strategies, causal and session-bounded.

Every signal is evaluated on a *completed* bar and acted on at the *next* bar's
open. No bar is used before it closes, so a backtest here cannot peek at the
future. Signals are only allowed from the end of the opening range onward: the
first fifteen minutes of the regular session are used to *define* the range and
never to enter a trade.

Time is handled in US/Eastern for session logic (the market's own clock) and
reported in both Eastern and Pacific, because the operating instruction is in
Pacific time while the data arrives in Eastern time.

The three strategies
--------------------
1. ``orb15_vwap_retest`` — a 15-minute opening-range breakout confirmed by
   relative volume, followed by a retest of VWAP that holds.
2. ``vwap_reclaim_rejection`` — price reclaims VWAP from below (long) or is
   rejected at VWAP from above (short).
3. ``pullback5_trend15`` — a 5-minute pullback in the direction of the 15-minute
   trend, with the trend confirmed by EMA 9/20 and higher highs / lower lows.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.qqq_options import (
    MARKET_OPEN_PT,
    OPENING_RANGE_END_PT,
    STRATEGY_IDS,
)

ET = "America/New_York"
PT = "America/Los_Angeles"


@dataclass
class Signal:
    ts_utc: str
    ts_et: str
    ts_pt: str
    symbol: str
    strategy: str
    direction: str          # "CALL" or "PUT"
    price: float
    reasons: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


# -- session helpers ------------------------------------------------------

def _et_index(frame: pd.DataFrame) -> pd.DataFrame:
    """Return the frame with a tz-aware Eastern timestamp column."""
    f = frame.copy()
    ts = pd.to_datetime(f["ts"], utc=True, errors="coerce")
    f = f.assign(_ts=ts)
    f = f.dropna(subset=["_ts"]).sort_values("_ts").reset_index(drop=True)
    f["_et"] = f["_ts"].dt.tz_convert(ET)
    f["_date_et"] = f["_et"].dt.strftime("%Y-%m-%d")
    f["_minute"] = f["_et"].dt.hour * 60 + f["_et"].dt.minute
    return f


def _session_open_minute(date_et: str) -> int:
    """Minutes-from-midnight of the 09:30 ET regular open for a date."""
    return 9 * 60 + 30


def _opening_range_end_minute(date_et: str) -> int:
    return _session_open_minute(date_et) + 15


def opening_range(frame: pd.DataFrame, date_et: str) -> dict | None:
    """High, low and VWAP of the first 15 minutes of the regular session."""
    f = _et_index(frame)
    f = f[f["_date_et"] == date_et]
    if f.empty:
        return None
    start = _session_open_minute(date_et)
    end = _opening_range_end_minute(date_et)
    orb = f[(f["_minute"] >= start) & (f["_minute"] < end)]
    if orb.empty:
        return None
    tp = (orb["high"] + orb["low"] + orb["close"]) / 3.0
    vol = orb["volume"].replace(0, np.nan)
    vwap = float((tp * vol).sum() / vol.sum()) if vol.notna().any() and vol.sum() > 0 else float(orb["close"].mean())
    return {
        "date": date_et,
        "high": float(orb["high"].max()),
        "low": float(orb["low"].min()),
        "vwap": vwap,
        "bars": len(orb),
        "start_et": f"{date_et} 09:30",
        "end_et": f"{date_et} 09:45",
    }


def _session_vwap(f: pd.DataFrame) -> pd.Series:
    """Cumulative session VWAP, reset each ET date."""
    tp = (f["high"] + f["low"] + f["close"]) / 3.0
    pv = (tp * f["volume"].fillna(0.0)).groupby(f["_date_et"]).cumsum()
    vv = f["volume"].fillna(0.0).groupby(f["_date_et"]).cumsum().replace(0, np.nan)
    return (pv / vv).ffill()


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0.0)
    down = (-delta).clip(lower=0.0)
    roll_up = up.ewm(alpha=1 / period, adjust=False).mean()
    roll_down = down.ewm(alpha=1 / period, adjust=False).mean()
    rs = roll_up / roll_down.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50.0)


def prepare(frame: pd.DataFrame) -> pd.DataFrame:
    """Attach every indicator the strategies need, all causal.

    ``rvol`` is the bar volume divided by the trailing 20-bar mean *excluding*
    the current bar, so it cannot leak the bar it is judging.
    """
    f = _et_index(frame)
    if f.empty:
        return f
    f["ema9"] = f["close"].ewm(span=9, adjust=False).mean()
    f["ema20"] = f["close"].ewm(span=20, adjust=False).mean()
    f["rsi"] = _rsi(f["close"], 14)
    prior_mean = f["volume"].shift(1).rolling(20, min_periods=5).mean()
    f["rvol"] = (f["volume"] / prior_mean.replace(0, np.nan)).fillna(1.0)
    f["vwap"] = _session_vwap(f)
    return f


def _time_labels(ts) -> tuple[str, str]:
    et = pd.Timestamp(ts).tz_convert(ET)
    pt = pd.Timestamp(ts).tz_convert(PT)
    return et.strftime("%Y-%m-%d %H:%M ET"), pt.strftime("%Y-%m-%d %H:%M PT")


def _eligible(row, date_et: str) -> bool:
    """True only after the opening range has completed."""
    return row["_minute"] >= _opening_range_end_minute(date_et)


# -- strategy 1: ORB15 breakout with volume + VWAP retest -----------------

def orb15_vwap_retest(f: pd.DataFrame, date_et: str, orb: dict,
                      *, rvol_min: float = 1.5,
                      retest_tolerance: float = 0.0015) -> list[Signal]:
    """Breakout of the 15-minute range on volume, then a VWAP retest that holds.

    The breakout bar must close beyond the range with ``rvol >= rvol_min``. A
    later bar must trade back to within ``retest_tolerance`` of VWAP and close on
    the breakout side. Entry is the next bar after the retest confirms.
    """
    out: list[Signal] = []
    day = f[f["_date_et"] == date_et].reset_index(drop=True)
    if day.empty:
        return out
    armed_dir = 0
    breakout_i = None
    for i in range(len(day)):
        row = day.iloc[i]
        if not _eligible(row, date_et):
            continue
        if armed_dir == 0:
            if row["close"] > orb["high"] and row["rvol"] >= rvol_min:
                armed_dir, breakout_i = 1, i
            elif row["close"] < orb["low"] and row["rvol"] >= rvol_min:
                armed_dir, breakout_i = -1, i
            continue
        # looking for the retest after the breakout
        if i <= breakout_i:
            continue
        vwap = row["vwap"]
        if not np.isfinite(vwap):
            continue
        touched = abs(row["low"] - vwap) / vwap <= retest_tolerance or \
            abs(row["high"] - vwap) / vwap <= retest_tolerance
        held = (row["close"] > vwap) if armed_dir == 1 else (row["close"] < vwap)
        if touched and held:
            et, pt = _time_labels(row["_ts"])
            out.append(Signal(
                ts_utc=pd.Timestamp(row["_ts"]).isoformat(),
                ts_et=et, ts_pt=pt, symbol="QQQ",
                strategy="orb15_vwap_retest",
                direction="CALL" if armed_dir == 1 else "PUT",
                price=float(row["close"]),
                reasons=[
                    f"opening-range breakout {'above' if armed_dir==1 else 'below'} "
                    f"{orb['high'] if armed_dir==1 else orb['low']:.2f} on "
                    f"{row['rvol']:.1f}x volume",
                    f"VWAP retest held at {vwap:.2f}",
                    f"RSI {row['rsi']:.0f}, EMA9 {row['ema9']:.2f} vs "
                    f"EMA20 {row['ema20']:.2f}",
                ],
                context={"rvol": round(float(row["rvol"]), 3),
                         "rsi": round(float(row["rsi"]), 2),
                         "vwap": round(float(vwap), 4),
                         "orb_high": orb["high"], "orb_low": orb["low"]},
            ))
            armed_dir = 0  # one signal per breakout
    return out


# -- strategy 2: VWAP reclaim / rejection --------------------------------

def vwap_reclaim_rejection(f: pd.DataFrame, date_et: str,
                           *, rvol_min: float = 1.2) -> list[Signal]:
    """Reclaim of VWAP from below (CALL) or rejection at VWAP from above (PUT).

    A reclaim needs the prior bar below VWAP and the current bar closing above
    it. A rejection needs the prior bar above VWAP and the current bar closing
    below it. Both need ``rvol >= rvol_min``.
    """
    out: list[Signal] = []
    day = f[f["_date_et"] == date_et].reset_index(drop=True)
    if len(day) < 2:
        return out
    for i in range(1, len(day)):
        row = day.iloc[i]
        prev = day.iloc[i - 1]
        if not _eligible(row, date_et):
            continue
        vwap, pv = row["vwap"], prev["vwap"]
        if not (np.isfinite(vwap) and np.isfinite(pv)):
            continue
        if row["rvol"] < rvol_min:
            continue
        long = prev["close"] < pv and row["close"] > vwap
        short = prev["close"] > pv and row["close"] < vwap
        if not (long or short):
            continue
        et, pt = _time_labels(row["_ts"])
        out.append(Signal(
            ts_utc=pd.Timestamp(row["_ts"]).isoformat(), ts_et=et, ts_pt=pt,
            symbol="QQQ", strategy="vwap_reclaim_rejection",
            direction="CALL" if long else "PUT", price=float(row["close"]),
            reasons=[
                f"VWAP {'reclaim from below' if long else 'rejection from above'} "
                f"at {vwap:.2f}",
                f"volume {row['rvol']:.1f}x trailing average",
                f"RSI {row['rsi']:.0f}",
            ],
            context={"rvol": round(float(row["rvol"]), 3),
                     "rsi": round(float(row["rsi"]), 2),
                     "vwap": round(float(vwap), 4)},
        ))
    return out


# -- strategy 3: 5m pullback with 15m trend confirmation -----------------

def pullback5_trend15(f5: pd.DataFrame, f15: pd.DataFrame, date_et: str,
                      *, rvol_min: float = 1.0) -> list[Signal]:
    """A 5-minute pullback that resumes in the direction of the 15-minute trend.

    The 15-minute trend is up when EMA9 > EMA20 and the last two 15-minute
    closes are rising. A 5-minute pullback is two lower closes followed by a
    close back above the prior 5-minute high.
    """
    out: list[Signal] = []
    d15 = f15[f15["_date_et"] == date_et]
    d5 = f5[f5["_date_et"] == date_et].reset_index(drop=True)
    if len(d15) < 2 or len(d5) < 3:
        return out
    trend_up = (d15["ema9"] > d15["ema20"]).to_numpy()
    trend_dn = (d15["ema9"] < d15["ema20"]).to_numpy()
    for i in range(2, len(d5)):
        row = d5.iloc[i]
        if not _eligible(row, date_et):
            continue
        # 15-minute trend state as of the most recent completed 15m bar
        prior15 = d15[d15["_ts"] <= row["_ts"]]
        if len(prior15) < 2:
            continue
        up = (prior15["ema9"].iloc[-1] > prior15["ema20"].iloc[-1]
              and prior15["close"].iloc[-1] >= prior15["close"].iloc[-2])
        dn = (prior15["ema9"].iloc[-1] < prior15["ema20"].iloc[-1]
              and prior15["close"].iloc[-1] <= prior15["close"].iloc[-2])
        prev1, prev2 = d5.iloc[i - 1], d5.iloc[i - 2]
        pullback_long = prev1["close"] < prev2["close"] and row["close"] > prev1["high"]
        pullback_short = prev1["close"] > prev2["close"] and row["close"] < prev1["low"]
        if not ((up and pullback_long) or (dn and pullback_short)):
            continue
        if row["rvol"] < rvol_min:
            continue
        et, pt = _time_labels(row["_ts"])
        long = up and pullback_long
        out.append(Signal(
            ts_utc=pd.Timestamp(row["_ts"]).isoformat(), ts_et=et, ts_pt=pt,
            symbol="QQQ", strategy="pullback5_trend15",
            direction="CALL" if long else "PUT", price=float(row["close"]),
            reasons=[
                f"15-minute trend {'up' if long else 'down'} "
                f"(EMA9 {prior15['ema9'].iloc[-1]:.2f} vs "
                f"EMA20 {prior15['ema20'].iloc[-1]:.2f})",
                f"5-minute pullback resumed {'above' if long else 'below'} "
                f"the prior bar",
                f"RSI {row['rsi']:.0f}, volume {row['rvol']:.1f}x",
            ],
            context={"rvol": round(float(row["rvol"]), 3),
                     "rsi": round(float(row["rsi"]), 2),
                     "trend": "up" if long else "down"},
        ))
    return out


# -- confirmation --------------------------------------------------------

def confirmation(frame: pd.DataFrame, date_et: str, direction: str,
                 *, lookback: int = 4) -> dict:
    """Do SPY and NDX agree with the QQQ direction over recent bars?

    This is a filter input, not a signal. When a symbol is missing the result
    says so rather than defaulting to agreement.
    """
    if frame is None or frame.empty:
        return {"available": False, "agrees": None}
    f = _et_index(frame)
    day = f[f["_date_et"] == date_et]
    if len(day) <= lookback:
        return {"available": False, "agrees": None}
    change = float(day["close"].iloc[-1] / day["close"].iloc[-1 - lookback] - 1.0)
    agrees = (change > 0) if direction == "CALL" else (change < 0)
    return {"available": True, "change": round(change, 5), "agrees": bool(agrees)}


def detect(f5: pd.DataFrame, f15: pd.DataFrame, date_et: str) -> list[Signal]:
    """Run all three strategies for one session date."""
    f5p = prepare(f5)
    f15p = prepare(f15)
    orb = opening_range(f5, date_et)
    signals: list[Signal] = []
    if orb is not None:
        signals.extend(orb15_vwap_retest(f5p, date_et, orb))
    signals.extend(vwap_reclaim_rejection(f5p, date_et))
    signals.extend(pullback5_trend15(f5p, f15p, date_et))
    signals.sort(key=lambda s: s.ts_utc)
    return signals


def session_dates(f5: pd.DataFrame) -> list[str]:
    f = _et_index(f5)
    return sorted(f["_date_et"].unique().tolist())
