"""US equity session clock.

Sessions are defined on the America/New_York clock so daylight-saving time
comes from the zone database rather than a fixed UTC offset.

* Premarket: 04:00 inclusive through 09:30 exclusive
* Regular: 09:30 inclusive through the cash close (16:00, or 13:00 on an
  early close) exclusive
* After-hours: the cash close inclusive through 20:00 exclusive, or through
  17:00 on an early close
* Anything else, plus weekends and exchange holidays: closed

Daily bars in this platform are timestamped at 00:00 UTC (the yfinance and CSV
adapters both do this). Those rows are the regular session of that UTC
calendar date, not midnight in New York.
"""
from __future__ import annotations

import pandas as pd

from pal.data.sessions import (
    AFTERHOURS_CLOSE,
    EARLY_AFTERHOURS_CLOSE,
    EARLY_CLOSE,
    PREMARKET_OPEN,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    is_us_market_holiday,
    rth_close_minute,
)

ET = "America/New_York"


def parse_timestamp(value) -> pd.Timestamp:
    """Parse a bar or as-of time and return an aware UTC timestamp.

    Naive values are treated as UTC, which is how stored bars are written.
    """
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def annotate(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of ``frame`` with session columns attached.

    Added columns: ``ts_utc``, ``minute_et``, ``is_daily``, ``trade_date``,
    ``phase``, ``is_weekend``, ``is_holiday``. ``phase`` is one of
    ``premarket``, ``regular``, ``afterhours``, ``closed``.
    """
    if "ts" not in frame.columns:
        raise ValueError("frame is missing the ts column")
    out = frame.copy()
    ts = pd.to_datetime(out["ts"], utc=True, errors="coerce")
    et = ts.dt.tz_convert(ET)
    is_daily = (
        ts.notna()
        & (ts.dt.hour == 0)
        & (ts.dt.minute == 0)
        & (ts.dt.second == 0)
        & (ts.dt.microsecond == 0)
    )
    # An intraday frame (any bar off 00:00 UTC) has no daily rows: a Yahoo
    # 1-minute bar at 19:00/20:00 ET lands on 00:00 UTC and must stay an
    # extended-hours bar, not become the "daily close" of the next date.
    if bool((ts.notna() & ~is_daily).any()):
        is_daily = is_daily & False
    minute = (et.dt.hour * 60 + et.dt.minute).fillna(-1).astype(int)
    trade_date = et.dt.strftime("%Y-%m-%d")
    trade_date = trade_date.mask(is_daily, ts.dt.strftime("%Y-%m-%d"))
    dates = pd.to_datetime(trade_date, errors="coerce")
    weekend = dates.dt.weekday >= 5
    weekend = weekend.fillna(False)
    holiday = dates.dt.date.map(
        lambda d: bool(is_us_market_holiday(d)) if pd.notna(d) else False
    ).astype(bool)

    # Clock phase applies only to intraday prints on a real session day.
    # Daily bars represent the regular session of their UTC date. Weekends
    # and holidays are closed even when the clock would say otherwise.
    # The cash close is per session date, so a 13:00 early close is not
    # still "regular" at 15:30.
    session_day = ~is_daily & ~weekend & ~holiday & ts.notna()
    close_minute = dates.dt.date.map(
        lambda d: rth_close_minute(d) if pd.notna(d) else REGULAR_CLOSE
    ).fillna(REGULAR_CLOSE).astype(int)
    after_end = close_minute.map(
        lambda m: EARLY_AFTERHOURS_CLOSE if int(m) <= EARLY_CLOSE else AFTERHOURS_CLOSE
    ).astype(int)
    phase = pd.Series("closed", index=out.index, dtype=object)
    phase = phase.mask(
        session_day & (minute >= PREMARKET_OPEN) & (minute < REGULAR_OPEN),
        "premarket",
    )
    phase = phase.mask(
        session_day & (minute >= REGULAR_OPEN) & (minute < close_minute),
        "regular",
    )
    phase = phase.mask(
        session_day & (minute >= close_minute) & (minute < after_end),
        "afterhours",
    )
    phase = phase.mask(is_daily & ~weekend & ~holiday, "regular")

    out["ts_utc"] = ts
    out["minute_et"] = minute
    out["is_daily"] = is_daily.to_numpy()
    out["trade_date"] = trade_date
    out["phase"] = phase.to_numpy()
    out["is_weekend"] = weekend.to_numpy()
    out["is_holiday"] = holiday.to_numpy()
    return out
