"""Exchange sessions and calendars.

Session definitions are explicit and timezone-normalised to UTC. They exist so
that completeness is computed against a real trading calendar instead of a naive
24/7 grid, which would report every overnight and weekend as "missing".

This is a small, honest calendar: it covers regular and extended equity sessions
and the CME index-futures session, and it knows US market holidays for a bounded
range. It is not a substitute for a licensed exchange calendar and says so.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class Session:
    name: str
    start_hour: int      # UTC hour the session opens
    start_minute: int
    end_hour: int        # UTC hour the session closes
    end_minute: int
    weekdays_only: bool = True

    def windows(self, start: str, end: str) -> list[tuple[str, str]]:
        """Return UTC (start_iso, end_iso) windows for each open day in range."""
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


# UTC windows. US equities regular session is 13:30-20:00 UTC (09:30-16:00 ET).
EQUITY_REGULAR = Session("equity_regular", 13, 30, 20, 0)
# Premarket from 08:00 UTC (04:00 ET) to the open.
EQUITY_PREMARKET = Session("equity_premarket", 8, 0, 13, 30)
# After-hours to 00:00 UTC.
EQUITY_AFTERHOURS = Session("equity_afterhours", 20, 0, 23, 59)
# CME index futures (MNQ/MES/NQ/ES) trade nearly around the clock Sun-Fri.
FUTURES_CME = Session("cme_index", 0, 0, 23, 59, weekdays_only=False)

SESSIONS = {
    "equity_regular": EQUITY_REGULAR,
    "equity_premarket": EQUITY_PREMARKET,
    "equity_afterhours": EQUITY_AFTERHOURS,
    "futures_cme": FUTURES_CME,
}


# US market holidays (observed). Bounded, explicit, and incomplete by design.
_US_HOLIDAYS = {
    # 2023
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29",
    "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25",
    # 2024
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27",
    "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25",
    # 2025
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26",
    "2025-06-19", "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25",
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
}


def is_us_market_holiday(day: date) -> bool:
    return day.strftime("%Y-%m-%d") in _US_HOLIDAYS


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
