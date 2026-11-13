"""Intraday ingestion architecture.

Intraday research needs more than "download 1-minute bars": it needs a plan that
states, up front, how far back the source actually goes, which session the bars
belong to, and how completeness is measured against that session rather than
against a naive 24/7 grid. This module produces that plan and the session grid
the quality checker should validate against, so intraday coverage is explicit
and reproducible instead of implicit in a download call.

The free sources wired into the platform cap intraday history (Yahoo: ~7-30 days
for 1-minute, ~60 days for 5-30 minute, ~730 days for hourly). Those caps are
recorded here, not hidden, and the plan says plainly when a requested window
cannot be satisfied for free.
"""
from __future__ import annotations

from dataclasses import dataclass

from pal.data.calendar import sessions_for

# Verified against the live free source during development. Values are the
# rolling look-back the source will return, in days. None = unlimited.
FREE_INTRADAY_CAP_DAYS: dict[str, int | None] = {
    "1m": 30, "2m": 60, "5m": 60, "15m": 60, "30m": 60,
    "60m": 730, "1h": 730, "90m": 60,
    "1d": None, "1wk": None,
}

INTRADAY_INTERVALS = tuple(k for k, v in FREE_INTRADAY_CAP_DAYS.items() if v)


@dataclass
class IntradayPlan:
    symbol: str
    asset_class: str
    interval: str
    session: str
    requested_start: str
    requested_end: str
    free_cap_days: int | None
    satisfiable_free: bool
    effective_start: str | None
    sessions: list[tuple[str, str]]
    notes: list[str]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "asset_class": self.asset_class,
            "interval": self.interval, "session": self.session,
            "requested_start": self.requested_start,
            "requested_end": self.requested_end,
            "free_cap_days": self.free_cap_days,
            "satisfiable_free": self.satisfiable_free,
            "effective_start": self.effective_start,
            "session_windows": len(self.sessions),
            "notes": self.notes,
        }


def session_label(asset_class: str, *, extended_hours: bool = False) -> str:
    if asset_class == "futures":
        return "futures_cme"
    return "equity_extended" if extended_hours else "equity_regular"


def plan_intraday(symbol: str, *, asset_class: str, interval: str,
                  start: str, end: str,
                  extended_hours: bool = False) -> IntradayPlan:
    """Build the session grid and coverage plan for an intraday request.

    ``effective_start`` is the latest of the requested start and the free
    source's rolling cap, so a caller sees exactly what window the platform can
    actually satisfy for free instead of assuming the full request was met.
    """
    from datetime import date, timedelta

    notes: list[str] = []
    if interval not in INTRADAY_INTERVALS:
        notes.append(f"interval '{interval}' is not an intraday interval; "
                     "the plan still returns a session grid for completeness")
    label = session_label(asset_class, extended_hours=extended_hours)
    cap = FREE_INTRADAY_CAP_DAYS.get(interval)
    d0 = date.fromisoformat(start[:10])
    d1 = date.fromisoformat(end[:10])
    requested_days = (d1 - d0).days
    effective_start = start
    satisfiable = True
    if cap is not None and requested_days > cap:
        satisfiable = False
        effective_start = max(d0, d1 - timedelta(days=cap)).isoformat()
        notes.append(
            f"requested {requested_days} days but the free source caps {interval} "
            f"at ~{cap} days; the earliest free date is {effective_start}. Longer "
            "intraday history requires a paid feed.")
    if extended_hours and asset_class == "equity":
        notes.append("extended-hours bars included; liquidity and spreads differ "
                     "materially from the regular session.")
    sessions = sessions_for(asset_class, label, effective_start, end)
    notes.append(f"{len(sessions)} session windows in the satisfiable window; "
                 "completeness is measured against these windows, not a 24/7 grid.")
    return IntradayPlan(
        symbol=symbol.upper(), asset_class=asset_class, interval=interval,
        session=label, requested_start=start, requested_end=end,
        free_cap_days=cap, satisfiable_free=satisfiable,
        effective_start=effective_start, sessions=sessions, notes=notes)
