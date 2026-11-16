"""Attach prior-session context onto a bar frame without look-ahead.

Daily trend, VIX, and cross-market columns are joined from other series.
An intraday bar on date D never sees D's own daily close or D's own VIX close.
A daily bar used by the next-open backtest engine may carry that bar's own
completed VIX, because the fill is the next bar.

NQ, SPY, and IWM closes are as-of joins: the last print at or before the bar.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd


def _utc(series) -> pd.Series:
    return pd.to_datetime(series, utc=True)


def _cash_date(ts: pd.Series) -> pd.Series:
    return _utc(ts).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")


def daily_last(frame: pd.DataFrame, column: str = "close") -> pd.Series:
    """Last value of ``column`` per New York cash date. Index is the date string."""
    if frame is None or frame.empty:
        return pd.Series(dtype=float)
    dates = _cash_date(frame["ts"])
    values = pd.to_numeric(frame[column], errors="coerce")
    grouped = values.groupby(dates).last()
    grouped.index = grouped.index.astype(str)
    return grouped.sort_index()


def _prior_map(values: pd.Series, dates: pd.Series) -> pd.Series:
    """Map each date to the last ``values`` entry strictly before that date."""
    if values.empty:
        return pd.Series(np.nan, index=dates.index)
    ordered = values.sort_index()
    idx = ordered.index.astype(str)
    out = []
    # ISO dates sort lexicographically, so a binary search finds the prior day.
    keys = list(idx)
    for day in dates.astype(str):
        # first position strictly greater than any key < day
        lo, hi = 0, len(keys)
        while lo < hi:
            mid = (lo + hi) // 2
            if keys[mid] < day:
                lo = mid + 1
            else:
                hi = mid
        out.append(float(ordered.iloc[lo - 1]) if lo else np.nan)
    return pd.Series(out, index=dates.index)


def trend_columns(qqq_daily: pd.DataFrame, spy_daily: pd.DataFrame) -> pd.DataFrame:
    """One row per QQQ session with the trend gate known at that session's close.

    ``above_ma200`` and ``rs20`` use the close of that session. Callers that
    attach this onto intraday bars must shift to the prior session.
    """
    qqq = daily_last(qqq_daily)
    spy = daily_last(spy_daily)
    aligned = pd.concat([qqq.rename("qqq"), spy.rename("spy")], axis=1).dropna()
    ma = aligned["qqq"].rolling(200).mean()
    qqq_ret = aligned["qqq"] / aligned["qqq"].shift(20) - 1.0
    spy_ret = aligned["spy"] / aligned["spy"].shift(20) - 1.0
    return pd.DataFrame({
        "above_ma200": (aligned["qqq"] > ma).astype(float).where(ma.notna()),
        "rs20": qqq_ret - spy_ret,
    })


def attach_context(frame: pd.DataFrame, *, qqq_daily: pd.DataFrame | None = None,
                   spy_daily: pd.DataFrame | None = None,
                   vix_daily: pd.DataFrame | None = None,
                   vix3m_daily: pd.DataFrame | None = None,
                   nq: pd.DataFrame | None = None,
                   spy_intraday: pd.DataFrame | None = None,
                   iwm_intraday: pd.DataFrame | None = None,
                   same_day_vix: bool = False) -> pd.DataFrame:
    """Return a copy of ``frame`` with causal context columns added.

    ``same_day_vix`` is for daily bars consumed by a next-bar-open fill.
    Intraday research leaves it false.
    """
    out = frame.copy()
    dates = _cash_date(out["ts"])
    if qqq_daily is not None and spy_daily is not None and not qqq_daily.empty:
        gate = trend_columns(qqq_daily, spy_daily)
        # Intraday and same-day daily both use the prior completed gate when
        # same_day_vix is false. Daily next-open research of the trend itself
        # still uses the on-bar features (regime_ma200). This column is the
        # prior-session gate for intraday rules.
        above = _prior_map(gate["above_ma200"], dates) if not same_day_vix else _prior_map(gate["above_ma200"], dates)
        rs = _prior_map(gate["rs20"], dates)
        out["prior_above_ma200"] = above.to_numpy()
        out["prior_rs20"] = rs.to_numpy()
    if vix_daily is not None and not vix_daily.empty:
        vix = daily_last(vix_daily)
        vix3 = daily_last(vix3m_daily) if vix3m_daily is not None else pd.Series(dtype=float)
        if same_day_vix:
            out["vix_close"] = dates.map(vix).astype(float).to_numpy()
            if not vix3.empty:
                out["vix3m_close"] = dates.map(vix3).astype(float).to_numpy()
        else:
            out["prior_vix"] = _prior_map(vix, dates).to_numpy()
            if not vix3.empty:
                out["prior_vix3m"] = _prior_map(vix3, dates).to_numpy()
    if nq is not None and not nq.empty:
        out["nq_session_ret"] = _session_return_asof(out, nq).to_numpy()
    if spy_intraday is not None and not spy_intraday.empty:
        out["spy_close"] = _asof_close(out, spy_intraday).to_numpy()
    if iwm_intraday is not None and not iwm_intraday.empty:
        out["iwm_close"] = _asof_close(out, iwm_intraday).to_numpy()
    return out


def _asof_close(frame: pd.DataFrame, other: pd.DataFrame) -> pd.Series:
    left = pd.DataFrame({"ts": _utc(frame["ts"])}).sort_values("ts")
    right = pd.DataFrame({
        "ts": _utc(other["ts"]),
        "px": pd.to_numeric(other["close"], errors="coerce"),
    }).dropna().sort_values("ts")
    merged = pd.merge_asof(left, right, on="ts", direction="backward")
    # Restore the original row order.
    merged.index = left.index
    return merged["px"].reindex(frame.index)


def _session_return_asof(frame: pd.DataFrame, nq: pd.DataFrame) -> pd.Series:
    """NQ return from the first regular-session print of the cash date to this bar.

    Prints before 09:30 ET and any NQ bar after this bar are ignored.
    """
    nq_ts = _utc(nq["ts"])
    et = nq_ts.dt.tz_convert("America/New_York")
    nq_min = et.dt.hour * 60 + et.dt.minute
    rth = nq.loc[nq_min.to_numpy() >= (9 * 60 + 30), ["ts", "close"]].copy()
    if rth.empty:
        return pd.Series(np.nan, index=frame.index)
    rth["ts"] = _utc(rth["ts"])
    rth["day"] = rth["ts"].dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    rth["close"] = pd.to_numeric(rth["close"], errors="coerce")
    rth = rth.dropna().sort_values("ts")
    first = rth.groupby("day")["close"].transform("first")
    rth["ret"] = rth["close"] / first - 1.0
    left = pd.DataFrame({"ts": _utc(frame["ts"])}).sort_values("ts")
    merged = pd.merge_asof(left, rth[["ts", "ret"]], on="ts", direction="backward")
    merged.index = left.index
    return merged["ret"].reindex(frame.index)


def context_fingerprint(frame: pd.DataFrame) -> str:
    cols = [c for c in (
        "prior_above_ma200", "prior_rs20", "prior_vix", "prior_vix3m",
        "vix_close", "vix3m_close", "nq_session_ret", "spy_close", "iwm_close",
    ) if c in frame.columns]
    if not cols:
        return "none"
    blob = frame[cols].round(8).to_csv(index=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
