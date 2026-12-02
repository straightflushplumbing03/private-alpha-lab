"""Catalyst records. Nothing here has a default that invents an event."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


_STATUSES = {"confirmed", "speculation", "unverified"}


@dataclass(frozen=True)
class Sighting:
    """Another source that reported the same event. Not a second catalyst."""

    source: str
    source_url: str
    status: str
    event_time: str
    evidence: str
    title: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Rejection:
    """A candidate that was not emitted. Detail is source data, not a guess."""

    source: str
    ticker: str | None
    reason: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SourceReport:
    """What one source did for one query (or one ticker, when it varies)."""

    source: str
    status: str  # ok | empty | error
    message: str
    ticker: str | None = None
    emitted: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Catalyst:
    """One detected event. Required fields have no defaults.

    ``status`` is ``confirmed`` only for a primary source (SEC filing, exchange
    halt notice, or company press-release wire). ``speculation`` means the
    headline hedged. ``unverified`` is a headline with no hedge and no primary
    source. ``stale`` is True when the event is older than the freshness window.
    ``timestamp_flags`` may also contain ``date_only``, ``assumed_utc``,
    ``stale``, and ``rereported``.
    """

    type: str
    ticker: str
    status: str
    event_time: str
    event_time_raw: str
    timestamp_quality: str
    source: str
    source_url: str
    evidence: str
    dedupe_key: str
    family: str
    title: str
    rule: str
    observed_time: str | None = None
    observed_time_raw: str | None = None
    timestamp_flags: tuple[str, ...] = ()
    stale: bool = False
    accession: str | None = None
    cik: int | None = None
    form: str | None = None
    items: tuple[str, ...] = ()
    corroborated: bool = False
    corroborating: tuple[Sighting, ...] = field(default_factory=tuple)
    details: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        required = {
            "type": self.type,
            "ticker": self.ticker,
            "status": self.status,
            "event_time": self.event_time,
            "event_time_raw": self.event_time_raw,
            "timestamp_quality": self.timestamp_quality,
            "source": self.source,
            "source_url": self.source_url,
            "evidence": self.evidence,
            "dedupe_key": self.dedupe_key,
            "family": self.family,
            "title": self.title,
            "rule": self.rule,
        }
        blank = [name for name, value in required.items() if not str(value).strip()]
        if blank:
            raise ValueError(f"catalyst is missing required fields: {blank}")
        if self.status not in _STATUSES:
            raise ValueError(f"invalid catalyst status: {self.status}")
        if not self.event_time.endswith("Z"):
            raise ValueError(
                "event_time must be timezone-aware UTC (Z suffix); "
                f"got {self.event_time!r}")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["timestamp_flags"] = list(self.timestamp_flags)
        data["items"] = list(self.items)
        data["corroborating"] = [s.to_dict() for s in self.corroborating]
        return data


@dataclass
class SourceBatch:
    """What a source returns. A failure is an error report and no catalysts."""

    catalysts: list[Catalyst]
    reports: list[SourceReport]
    rejections: list[Rejection]
    warnings: list[str]


@dataclass(frozen=True)
class CatalystResult:
    """Catalysts plus the per-source reports. Errors are never dropped."""

    catalysts: tuple[Catalyst, ...]
    reports: tuple[SourceReport, ...]
    rejections: tuple[Rejection, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        reports = [r.to_dict() for r in self.reports]
        return {
            "count": len(self.catalysts),
            "catalysts": [c.to_dict() for c in self.catalysts],
            "reports": reports,
            "errors": [r for r in reports if r["status"] == "error"],
            "rejections": [r.to_dict() for r in self.rejections],
            "warnings": list(self.warnings),
        }
