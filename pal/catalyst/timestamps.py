"""Timestamp normalization.

Every catalyst time is timezone-aware UTC. The source's original string is
kept. Missing, unparseable, future, and implausible values are rejected so a
caller cannot mistake them for an event time. Date-only and naive values are
kept only with an explicit flag.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

# SEC electronic filings start in 1994. Anything earlier is not a real
# acceptance time. News and halt notices use a slightly wider floor.
SEC_EARLIEST = datetime(1994, 1, 1, tzinfo=timezone.utc)
NEWS_EARLIEST = datetime(1990, 1, 1, tzinfo=timezone.utc)

# Clock skew allowed before a timestamp is treated as future.
MAX_FUTURE_SKEW_SECONDS = 10 * 60

_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$|^\d{1,2}/\d{1,2}/\d{4}$")
_UNIX = re.compile(r"^\d{10,13}(?:\.\d+)?$")


@dataclass(frozen=True)
class CheckedTime:
    """A parsed instant, or a rejection. ``utc`` is set only when it parsed."""

    utc: datetime | None
    raw: str
    quality: str
    flags: tuple[str, ...]
    rejected: bool
    reason: str | None


def iso_z(dt: datetime) -> str:
    """Format an aware datetime as UTC with a Z suffix. Naive input is refused."""
    if dt.tzinfo is None:
        raise ValueError("refusing to format a naive timestamp as UTC")
    text = dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def parse_iso_z(value: str) -> datetime:
    """Parse an ``iso_z`` string back to an aware UTC datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"timestamp is not timezone-aware: {value}")
    return dt.astimezone(timezone.utc)


def check_timestamp(value, *, raw: str, now: datetime, quality: str,
                    earliest: datetime) -> CheckedTime:
    """Normalize ``value`` and reject anything that cannot be an event time.

    ``now`` must be timezone-aware. A date-only raw string is not rejected; it
    is flagged ``date_only`` and pinned to 00:00 UTC so the lack of a clock
    time stays visible. A naive clock time is flagged ``assumed_utc``.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(timezone.utc)
    raw_text = "" if raw is None else str(raw).strip()
    if value is None or raw_text == "" or (isinstance(value, str) and not value.strip()):
        return CheckedTime(None, raw_text, quality, ("missing",), True, "missing")

    date_only = bool(_DATE_ONLY.match(raw_text))
    parsed, assumed_utc = _parse(value, date_only=date_only)
    if parsed is None:
        return CheckedTime(None, raw_text, quality, ("unparseable",), True, "unparseable")

    flags: list[str] = []
    out_quality = quality
    if date_only:
        flags.append("date_only")
        out_quality = "date_only"
    if assumed_utc:
        flags.append("assumed_utc")

    # Anything past the clock-skew allowance is future, including dates years
    # ahead. "Implausible" is reserved for a clock that cannot be a real event
    # in this corpus (before EDGAR, or before the news floor).
    skew = (parsed - now_utc).total_seconds()
    if skew > MAX_FUTURE_SKEW_SECONDS:
        flags.append("future")
        return CheckedTime(parsed, raw_text, out_quality, tuple(flags), True, "future")
    if parsed < earliest:
        flags.append("implausible")
        return CheckedTime(parsed, raw_text, out_quality, tuple(flags), True, "implausible")

    return CheckedTime(parsed, raw_text, out_quality, tuple(flags), False, None)


def _parse(value, *, date_only: bool) -> tuple[datetime | None, bool]:
    """Return ``(aware_utc, assumed_utc)``. ``assumed_utc`` is True for naive clocks."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            if date_only:
                return value.replace(tzinfo=timezone.utc), False
            return value.replace(tzinfo=timezone.utc), True
        return value.astimezone(timezone.utc), False

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _from_unix(float(value)), False

    text = str(value).strip()
    if not text:
        return None, False

    if _UNIX.match(text):
        return _from_unix(float(text)), False

    if date_only and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.fromisoformat(text).replace(tzinfo=timezone.utc), False
    if date_only and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", text):
        try:
            dt = datetime.strptime(text, "%m/%d/%Y")
        except ValueError:
            return None, False
        return dt.replace(tzinfo=timezone.utc), False

    iso = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = None
    if dt is not None:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc), True
        return dt.astimezone(timezone.utc), False

    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        dt = None
    if dt is None:
        return None, False
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc), True
    return dt.astimezone(timezone.utc), False


def _from_unix(number: float) -> datetime | None:
    # Milliseconds are 13 digits. Seconds are 10. Anything else is not a time.
    if number > 1e12:
        number = number / 1000.0
    if number < 1e9 or number > 1e11:
        return None
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
