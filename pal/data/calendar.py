"""Exchange sessions and calendars.

Session windows are computed in America/New_York by :mod:`pal.data.sessions`
so daylight-saving time and early closes are not a fixed UTC offset. Holiday
dates prefer ``exchange_calendars`` and fall back to a bounded list when that
package is absent. This is still not a licensed exchange calendar.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from pal.data.sessions import is_us_market_holiday, named_windows


@dataclass(frozen=True)
class Session:
    name: str
    start_hour: int      # legacy UTC hour; named sessions ignore this
    start_minute: int
    end_hour: int
    end_minute: int
    weekdays_only: bool = True

    def windows(self, start: str, end: str) -> list[tuple[str, str]]:
        """Return UTC (start_iso, end_iso) windows for each open day in range.

        Known session names are delegated to ``pal.data.sessions``, which
        builds the window in America/New_York. Unknown names keep the original
        fixed-UTC behaviour for callers that constructed a custom session.
        """
        named = named_windows(self.name, start, end)
        if named is not None:
            return named
        d0 = _parse_date(start)
        d1 = _parse_date(end)
        out: list[tuple[str, str]] = []
        day = d0
        while day <= d1:
            if (not self.weekdays_only) or day.weekday() < 5:
                if not is_us_market_holiday(day):
                    s = datetime(day.year, day.month, day.day, self.start_hour,
                                 self.start_minute, tzinfo=timezone.utc)
                    e = datetime(day.year, day.month, day.day, self.end_hour,
                                 self.end_minute, tzinfo=timezone.utc)
                    out.append((s.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                e.strftime("%Y-%m-%dT%H:%M:%SZ")))
            day += timedelta(days=1)
        return out


# Names select the clock in pal.data.sessions. The hour fields are unused for
# these named sessions; they remain so older callers can still read them.
EQUITY_REGULAR = Session("equity_regular", 13, 30, 20, 0)
EQUITY_PREMARKET = Session("equity_premarket", 8, 0, 13, 30)
EQUITY_AFTERHOURS = Session("equity_afterhours", 20, 0, 23, 59)
FUTURES_CME = Session("cme_index", 0, 0, 23, 59, weekdays_only=False)

SESSIONS = {
    "equity_regular": EQUITY_REGULAR,
    "equity_premarket": EQUITY_PREMARKET,
    "equity_afterhours": EQUITY_AFTERHOURS,
    "futures_cme": FUTURES_CME,
}


def sessions_for(asset_class: str, session: str | None = None,
                 start: str = "", end: str = "") -> list[tuple[str, str]]:
    """Return session windows for an asset class over a date range."""
    if session and session in SESSIONS:
        return SESSIONS[session].windows(start, end)
    if asset_class == "futures":
        return FUTURES_CME.windows(start, end)
    return EQUITY_REGULAR.windows(start, end)


def _parse_date(s: str) -> date:
    if not s:
        return date(2024, 1, 1)
    s = s.replace("-", "") if len(s) == 8 else s
    if "-" in s:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    return datetime.strptime(s, "%Y%m%d").date()
