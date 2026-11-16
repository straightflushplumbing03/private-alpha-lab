"""US cash and CME session clock.

Session boundaries are defined on the America/New_York clock. Daylight-saving
time comes from the zone database, so a 09:30 open is 14:30 UTC in winter and
13:30 UTC in summer. Callers must not hardcode those UTC hours.

Holiday and early-close dates prefer the open-source ``exchange_calendars``
package (XNYS for equities, CMES for CME equity-index futures). If that package
is not installed, a bounded holiday and early-close list is used instead. The
fallback is explicit and incomplete; it is not a licensed exchange calendar.

ICT killzones are exposed in New York minutes so later research can share one
definition. They are labels for time of day, not trading signals.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

ET = "America/New_York"
_ET = ZoneInfo(ET)

# Minutes since midnight, America/New_York.
PREMARKET_OPEN = 4 * 60
REGULAR_OPEN = 9 * 60 + 30
OPENING_RANGE_MINUTES = 15
# 09:30–12:00 New York. This is the daylight-saving-stable form of the old
# 13:30–16:00 UTC morning filter.
MORNING_END = 12 * 60
REGULAR_CLOSE = 16 * 60
EARLY_CLOSE = 13 * 60
AFTERHOURS_CLOSE = 20 * 60
EARLY_AFTERHOURS_CLOSE = 17 * 60

# CME equity-index futures (ES, NQ, MES, MNQ): Sunday 18:00 ET through Friday
# 17:00 ET, with a daily halt 17:00–18:00 ET. The session date is the date of
# the 17:00 ET close, so Sunday evening belongs to Monday.
CME_OPEN = 18 * 60
CME_CLOSE = 17 * 60

# ICT killzones, [start, end) in America/New_York minutes.
# Asia 20:00–00:00, London 02:00–05:00, NY AM 08:30–11:00, NY PM 13:30–16:00.
KILLZONES: dict[str, tuple[int, int]] = {
    "asia": (20 * 60, 24 * 60),
    "london": (2 * 60, 5 * 60),
    "ny_am": (8 * 60 + 30, 11 * 60),
    "ny_pm": (13 * 60 + 30, 16 * 60),
}

# Used only when exchange_calendars is unavailable. Weekends are not listed;
# is_us_market_holiday is false on Saturday and Sunday.
_US_HOLIDAYS = {
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29",
    "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25",
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27",
    "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25",
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26",
    "2025-06-19", "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
}

# 13:00 ET early closes. Ignored when exchange_calendars is installed.
_EARLY_CLOSES = {
    "2023-07-03", "2023-11-24",
    "2024-07-03", "2024-11-29", "2024-12-24",
    "2025-07-03", "2025-11-28", "2025-12-24",
    "2026-11-27", "2026-12-24",
}

_CALENDARS: dict[str, object] = {}
_CLOSE_CACHE: dict[date, int] = {}


def clear_caches() -> None:
    """Drop cached calendars and close times. Used by tests."""
    _CALENDARS.clear()
    _CLOSE_CACHE.clear()


def _calendar(name: str):
    """Return an exchange_calendars calendar, or None if it cannot be loaded."""
    if name in _CALENDARS:
        return _CALENDARS[name]
    cal = None
    try:
        import exchange_calendars as xcals
        cal = xcals.get_calendar(name)
    except Exception:
        cal = None
    _CALENDARS[name] = cal
    return cal


def is_us_market_holiday(day: date) -> bool:
    """True on a NYSE full close. Weekends are not holidays.

    Prefers the XNYS calendar. Falls back to the bounded list above.
    """
    if not isinstance(day, date):
        return False
    if day.weekday() >= 5:
        return False
    cal = _calendar("XNYS")
    if cal is not None:
        try:
            return not bool(cal.is_session(pd.Timestamp(day)))
        except Exception:
            pass
    return day.isoformat() in _US_HOLIDAYS


def rth_close_minute(day: date) -> int:
    """Cash-session close in New York minutes (16:00, or 13:00 on an early close)."""
    cached = _CLOSE_CACHE.get(day)
    if cached is not None:
        return cached
    minute = REGULAR_CLOSE
    cal = _calendar("XNYS")
    if cal is not None:
        try:
            ts = pd.Timestamp(day)
            if bool(cal.is_session(ts)):
                close = pd.Timestamp(cal.session_close(ts)).tz_convert(ET)
                minute = int(close.hour) * 60 + int(close.minute)
        except Exception:
            minute = EARLY_CLOSE if day.isoformat() in _EARLY_CLOSES else REGULAR_CLOSE
    elif day.isoformat() in _EARLY_CLOSES:
        minute = EARLY_CLOSE
    _CLOSE_CACHE[day] = minute
    return minute


def _parse_date(value: str) -> date:
    text = (value or "")[:10]
    if not text:
        return date(2024, 1, 1)
    return datetime.strptime(text, "%Y-%m-%d").date()


def _iter_days(start: str, end: str):
    day = _parse_date(start)
    last = _parse_date(end)
    while day <= last:
        yield day
        day += timedelta(days=1)


def _at(day: date, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=_ET)


def _fmt(moment: datetime | pd.Timestamp) -> str:
    ts = pd.Timestamp(moment)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def to_utc(ts) -> pd.Series:
    """Parse timestamps the way stored bars are written: naive values are UTC."""
    out = pd.to_datetime(ts, utc=True)
    if isinstance(out, pd.DatetimeIndex):
        return pd.Series(out)
    return out


def minute_et(ts) -> pd.Series:
    """Minutes since midnight America/New_York for each timestamp."""
    et = to_utc(ts).dt.tz_convert(ET)
    return et.dt.hour * 60 + et.dt.minute


def is_cash_session_mask(ts) -> pd.Series:
    """True on weekday dates that are not NYSE holidays."""
    et = to_utc(ts).dt.tz_convert(ET)
    days = et.dt.date
    flags: dict[date, bool] = {}
    for day in set(days.dropna()):
        flags[day] = day.weekday() < 5 and not is_us_market_holiday(day)
    return days.map(lambda day: bool(flags.get(day, False))).astype(bool)


def rth_close_minutes(ts) -> pd.Series:
    """Per-bar cash close, in New York minutes."""
    et = to_utc(ts).dt.tz_convert(ET)
    days = et.dt.date
    mapping = {day: rth_close_minute(day) for day in set(days.dropna())}
    return days.map(mapping).astype(float)


def opening_15m_mask(ts) -> pd.Series:
    """First 15 minutes of the cash session, 09:30–09:45 New York. Holidays are off."""
    minutes = minute_et(ts)
    cash = is_cash_session_mask(ts)
    return cash & (minutes >= REGULAR_OPEN) & (minutes < REGULAR_OPEN + OPENING_RANGE_MINUTES)


def closing_30m_mask(ts) -> pd.Series:
    """Last 30 minutes through the cash close, including 13:00 early closes."""
    minutes = minute_et(ts)
    cash = is_cash_session_mask(ts)
    close = rth_close_minutes(ts)
    return cash & (minutes >= close - 30) & (minutes <= close)


def session_id(ts) -> pd.Series:
    """CME equity-index session date (YYYY-MM-DD of the 17:00 ET close).

    Bars at or after 18:00 ET belong to the next session. Friday evening rolls
    to Monday, and the weekend halt stays on Friday's session so Monday's prior
    session is Friday. A cash-session bar before 18:00 ET keeps that New York
    date, which is the regular-session date for equities as well.

    Equity prints from 18:00–20:00 ET share the next CME session date. Regular
    hours (09:30–16:00) and premarket do not.
    """
    utc = to_utc(ts)
    et = utc.dt.tz_convert(ET)
    minute = et.dt.hour * 60 + et.dt.minute
    # Naive midnights so day arithmetic does not cross a DST boundary twice.
    dates = et.dt.tz_localize(None).dt.normalize()
    weekday = et.dt.weekday
    evening = minute >= CME_OPEN
    forward = pd.Series(1, index=et.index, dtype="int64")
    forward = forward.mask(weekday == 4, 3)  # Friday 18:00 -> Monday
    forward = forward.mask(weekday == 5, 2)  # Saturday 18:00 -> Monday
    forward = forward.mask(weekday == 6, 1)  # Sunday 18:00 -> Monday
    rolled = dates + pd.to_timedelta(forward, unit="D")
    back = pd.Series(0, index=et.index, dtype="int64")
    back = back.mask(weekday == 5, 1)  # Saturday daytime -> Friday
    back = back.mask(weekday == 6, 2)  # Sunday before 18:00 -> Friday
    same = dates - pd.to_timedelta(back, unit="D")
    chosen = same.where(~evening, rolled)
    return chosen.dt.strftime("%Y-%m-%d")


def in_killzone(minutes, name: str) -> pd.Series:
    """True where ``minutes`` (New York minutes) fall inside a named killzone."""
    if name not in KILLZONES:
        raise KeyError(f"unknown killzone: {name}")
    start, end = KILLZONES[name]
    minutes = pd.Series(minutes)
    if start < end:
        return (minutes >= start) & (minutes < end)
    return (minutes >= start) | (minutes < end)


def killzone_name(minutes) -> pd.Series:
    """Label each New York minute with its killzone, or ``none``."""
    minutes = pd.Series(minutes)
    out = pd.Series("none", index=minutes.index, dtype=object)
    for name in ("asia", "london", "ny_am", "ny_pm"):
        out = out.mask(in_killzone(minutes, name), name)
    return out


def _equity_windows(start: str, end: str, kind: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for day in _iter_days(start, end):
        if day.weekday() >= 5 or is_us_market_holiday(day):
            continue
        close_min = rth_close_minute(day)
        if kind == "equity_regular":
            open_min, end_min = REGULAR_OPEN, close_min
        elif kind == "equity_premarket":
            open_min, end_min = PREMARKET_OPEN, REGULAR_OPEN
        elif kind == "equity_afterhours":
            end_min = EARLY_AFTERHOURS_CLOSE if close_min <= EARLY_CLOSE else AFTERHOURS_CLOSE
            open_min = close_min
        else:
            raise KeyError(kind)
        out.append((_fmt(_at(day, open_min)), _fmt(_at(day, end_min))))
    return out


def _futures_windows_fallback(start: str, end: str) -> list[tuple[str, str]]:
    """Sunday 18:00 ET through the next session's 17:00 ET, Sun–Thu opens."""
    out: list[tuple[str, str]] = []
    for day in _iter_days(start, end):
        wd = day.weekday()
        if wd not in (6, 0, 1, 2, 3):
            continue
        if wd == 6:
            close_day = day + timedelta(days=1)
        else:
            close_day = day + timedelta(days=1)
        out.append((_fmt(_at(day, CME_OPEN)), _fmt(_at(close_day, CME_CLOSE))))
    return out


def futures_windows(start: str, end: str) -> list[tuple[str, str]]:
    """CME equity-index session windows as UTC ``(open, close)`` pairs.

    Uses the CMES calendar when exchange_calendars is installed so Sunday
    evening is the start of Monday's session. Otherwise the fixed 18:00–17:00
    ET fallback is used.
    """
    cal = _calendar("CMES")
    if cal is not None:
        try:
            sessions = cal.sessions_in_range(
                pd.Timestamp(_parse_date(start)), pd.Timestamp(_parse_date(end)))
            out = []
            for session in sessions:
                out.append((
                    _fmt(pd.Timestamp(cal.session_open(session))),
                    _fmt(pd.Timestamp(cal.session_close(session))),
                ))
            return out
        except Exception:
            pass
    return _futures_windows_fallback(start, end)


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def market_clock(now=None) -> dict:
    """Classify one instant on the America/New_York cash clock.

    ``now`` omitted means the current time. A naive timestamp is UTC, the same
    convention stored bars use. The regular close follows the exchange calendar,
    including 13:00 early closes. Weekends and full holidays are closed.
    """
    if now is None:
        ts = pd.Timestamp.now(tz="UTC")
    else:
        ts = pd.Timestamp(now)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        else:
            ts = ts.tz_convert("UTC")
    et = ts.tz_convert(ET)
    day = et.date()
    minute = int(et.hour) * 60 + int(et.minute)
    weekend = day.weekday() >= 5
    holiday = (not weekend) and is_us_market_holiday(day)
    session_day = not weekend and not holiday
    close_min = rth_close_minute(day) if session_day else REGULAR_CLOSE
    after_end = EARLY_AFTERHOURS_CLOSE if close_min <= EARLY_CLOSE else AFTERHOURS_CLOSE
    if not session_day:
        phase = "closed"
    elif PREMARKET_OPEN <= minute < REGULAR_OPEN:
        phase = "premarket"
    elif REGULAR_OPEN <= minute < close_min:
        phase = "regular"
    elif close_min <= minute < after_end:
        phase = "afterhours"
    else:
        phase = "closed"
    return {
        "timezone": ET,
        "now_utc": _fmt(ts),
        "now_et": et.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "trade_date": day.isoformat(),
        "phase": phase,
        "weekend": weekend,
        "holiday": holiday,
        "early_close": bool(session_day and close_min <= EARLY_CLOSE),
        "premarket_open_et": _hhmm(PREMARKET_OPEN),
        "regular_open_et": _hhmm(REGULAR_OPEN),
        "regular_close_et": _hhmm(close_min) if session_day else None,
        "afterhours_close_et": _hhmm(after_end) if session_day else None,
        "regular_open_utc": _fmt(_at(day, REGULAR_OPEN)) if session_day else None,
        "regular_close_utc": _fmt(_at(day, close_min)) if session_day else None,
        "live_trading": False,
    }


def named_windows(name: str, start: str, end: str) -> list[tuple[str, str]] | None:
    """UTC windows for a known session name, or None if ``name`` is unknown."""
    if name in {"equity_regular", "equity_premarket", "equity_afterhours"}:
        return _equity_windows(start, end, name)
    if name in {"cme_index", "futures_cme"}:
        return futures_windows(start, end)
    return None
