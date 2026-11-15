"""Shared records for the scanner, the catalyst engine, and setup ranking.

The scanner (`pal/scanner/`) and the catalyst package (`pal/catalyst/`) keep
their own records. This module is the boundary they can both adopt. It does
not import either package: the scanner adapter reads the public ``to_dict()``
shape, so a change inside the scanner does not require an edit here as long
as that shape still carries the keys documented on
:func:`scan_candidate_from_scanner`.

A missing measurement is stored as ``None`` and named in ``missing_features``.
Constructing a record that hides a missing measurement, or that lists a
present measurement as missing, raises ``ValueError``.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

SESSIONS = ("premarket", "regular", "after")
CANDIDATE_STATUSES = ("matched", "degraded", "rejected")
CLASSIFICATIONS = ("A+", "A", "watchlist", "reject")

# Measurements that can be absent. ``cik`` is identity, not a rank input.
# The rest are rank inputs: a ``matched`` candidate has every one of them.
_ABSENT_WHEN_NONE = (
    "cik",
    "price",
    "gap_pct",
    "float_shares",
    "float_as_of",
    "rvol",
    "premarket_volume_cum",
    "dollar_volume_20d",
    "spread_bps",
)
_RANK_FIELDS = (
    "price",
    "gap_pct",
    "float_shares",
    "float_as_of",
    "rvol",
    "rvol_baseline",
    "premarket_volume_cum",
    "dollar_volume_20d",
    "spread_bps",
)

# Scanner ``snapshot.phase`` values. ``afterhours`` is the scanner's name for
# the post-close session. ``closed`` is not a session and is not mapped.
_PHASE_TO_SESSION = {
    "premarket": "premarket",
    "regular": "regular",
    "afterhours": "after",
    "after": "after",
}


class UnmappedScannerSession(ValueError):
    """The scanner phase is not ``premarket``, ``regular``, or ``after``.

    The adapter does not pick a session for ``closed``, missing, or unknown
    phases. Calling code can catch this and skip the row.
    """

    def __init__(self, symbol: str, phase: Any, detail: str | None = None):
        self.symbol = symbol
        self.phase = phase
        message = (
            f"{symbol}: scanner phase {phase!r} is not a ScanCandidate session "
            "(premarket, regular, or afterhours). A session was not invented."
        )
        if detail:
            message = f"{message} {detail}"
        super().__init__(message)


def parse_utc(value: datetime | str, *, field: str) -> datetime:
    """Parse a timezone-aware instant and return it in UTC.

    Naive timestamps are rejected. A ``Z`` suffix and a numeric offset are
    both accepted.
    """
    if isinstance(value, datetime):
        stamp = value
    else:
        text = str(value).strip()
        if not text:
            raise ValueError(f"{field} is blank")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{field} is not an ISO timestamp: {value!r}") from exc
    if stamp.tzinfo is None:
        raise ValueError(f"{field} must be timezone-aware UTC, got {value!r}")
    return stamp.astimezone(timezone.utc)


def format_utc(value: datetime | str, *, field: str) -> str:
    """Canonical UTC form ``YYYY-MM-DDTHH:MM:SSZ``, with fractional seconds kept."""
    stamp = parse_utc(value, field=field)
    if stamp.microsecond:
        fraction = f"{stamp.microsecond:06d}".rstrip("0")
        return stamp.strftime("%Y-%m-%dT%H:%M:%S") + f".{fraction}Z"
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _opt_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or null")
    text = value.strip()
    return text or None


def _finite(value: Any, field: str, *, minimum: float | None = None,
            maximum: float | None = None, allow_none: bool = False) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    if minimum is not None and number < minimum:
        raise ValueError(f"{field} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{field} must be <= {maximum}")
    return number


def _string_list(values: Any, field: str) -> tuple[str, ...]:
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        raise ValueError(f"{field} must be a list of strings")
    out = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field} must contain non-empty strings")
        out.append(item.strip())
    return tuple(out)


def _json_ready(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _object(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _exact_keys(data: Mapping[str, Any], fields: tuple[str, ...], label: str) -> dict:
    unknown = sorted(set(data) - set(fields))
    missing = [name for name in fields if name not in data]
    if unknown or missing:
        raise ValueError(f"{label} fields mismatch: missing {missing}, unknown {unknown}")
    return dict(data)


@dataclass(frozen=True)
class Provenance:
    """Where a scan or an event was read from. Not ``pal.data.base.Provenance``."""

    source: str
    retrieved_at: str
    dataset_id: int | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", _text(self.source, "provenance.source"))
        object.__setattr__(
            self, "retrieved_at", format_utc(self.retrieved_at, field="provenance.retrieved_at"))
        dataset_id = self.dataset_id
        if isinstance(dataset_id, bool) or (
            dataset_id is not None and not isinstance(dataset_id, (int, str))
        ):
            raise ValueError("provenance.dataset_id must be an int, a string, or null")
        if isinstance(dataset_id, str):
            dataset_id = dataset_id.strip()
            if not dataset_id:
                raise ValueError("provenance.dataset_id string is blank")
        object.__setattr__(self, "dataset_id", dataset_id)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "retrieved_at": self.retrieved_at,
            "dataset_id": self.dataset_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Provenance:
        body = _exact_keys(data, ("source", "retrieved_at", "dataset_id"), "provenance")
        return cls(**body)

    def to_json(self) -> str:
        return _json_ready(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> Provenance:
        return cls.from_dict(_object(text))


@dataclass(frozen=True)
class Verification:
    """How a catalyst was checked. Present for unverified events too."""

    method: str
    corroborating_sources: tuple[str, ...]
    checked_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "method", _text(self.method, "verification.method"))
        sources = self.corroborating_sources
        if sources is None:
            raise ValueError("verification.corroborating_sources is required")
        if isinstance(sources, list):
            sources = tuple(sources)
        object.__setattr__(
            self, "corroborating_sources",
            _string_list(sources, "verification.corroborating_sources"))
        object.__setattr__(
            self, "checked_at", format_utc(self.checked_at, field="verification.checked_at"))

    def to_dict(self) -> dict:
        return {
            "method": self.method,
            "corroborating_sources": list(self.corroborating_sources),
            "checked_at": self.checked_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Verification:
        body = _exact_keys(
            data, ("method", "corroborating_sources", "checked_at"), "verification")
        return cls(
            method=body["method"],
            corroborating_sources=tuple(body["corroborating_sources"]),
            checked_at=body["checked_at"],
        )

    def to_json(self) -> str:
        return _json_ready(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> Verification:
        return cls.from_dict(_object(text))


def _absent_names(*, cik, price, gap_pct, float_shares, float_as_of, rvol,
                  rvol_baseline, premarket_volume_cum, dollar_volume_20d,
                  spread_bps) -> tuple[str, ...]:
    values = {
        "cik": cik,
        "price": price,
        "gap_pct": gap_pct,
        "float_shares": float_shares,
        "float_as_of": float_as_of,
        "rvol": rvol,
        "rvol_baseline": rvol_baseline,
        "premarket_volume_cum": premarket_volume_cum,
        "dollar_volume_20d": dollar_volume_20d,
        "spread_bps": spread_bps,
    }
    missing = [name for name in _ABSENT_WHEN_NONE if values[name] is None]
    if not str(rvol_baseline or "").strip():
        missing.append("rvol_baseline")
    return tuple(missing)


@dataclass(frozen=True)
class ScanCandidate:
    """One symbol as of one scan, in the shape the setup ranker consumes.

    Units, matching the scanner snapshot this adapter reads:

    * ``price`` — last close.
    * ``gap_pct`` — percent change from the prior regular close (``26.6`` is
      +26.6%, the scanner's ``change_pct``, not a fraction).
    * ``rvol`` — the scanner's session relative volume, not bar ``rel_volume``.
    * ``rvol_baseline`` — prose naming the window and the method.
    * ``premarket_volume_cum`` — cumulative premarket share volume.
    * ``dollar_volume_20d`` — 20-day dollar volume. The scanner does not emit
      this yet; the adapter leaves it missing until the snapshot has it.
    * ``spread_bps`` — bid/ask width in basis points (a fraction × 10,000).
    """

    symbol: str
    cik: str | None
    as_of_utc: str
    session: str
    scan_id: str
    price: float | None
    gap_pct: float | None
    float_shares: float | None
    float_as_of: str | None
    float_source: str
    rvol: float | None
    rvol_baseline: str
    premarket_volume_cum: float | None
    dollar_volume_20d: float | None
    spread_bps: float | None
    status: str
    missing_features: tuple[str, ...] | None
    provenance: Provenance

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        cik = self.cik
        if isinstance(cik, bool):
            raise ValueError("cik must be a string, an int, or null")
        if isinstance(cik, int):
            cik = str(cik)
        object.__setattr__(self, "cik", _opt_text(cik, "cik"))
        object.__setattr__(self, "as_of_utc", format_utc(self.as_of_utc, field="as_of_utc"))
        session = _text(self.session, "session").lower()
        if session not in SESSIONS:
            raise ValueError(f"session must be one of {SESSIONS}, got {session!r}")
        object.__setattr__(self, "session", session)
        object.__setattr__(self, "scan_id", _text(self.scan_id, "scan_id"))
        object.__setattr__(self, "price", _finite(self.price, "price", minimum=0.0, allow_none=True))
        object.__setattr__(self, "gap_pct", _finite(self.gap_pct, "gap_pct", allow_none=True))
        shares = _finite(self.float_shares, "float_shares", allow_none=True)
        if shares is not None and shares <= 0:
            raise ValueError("float_shares must be > 0 when it is known")
        object.__setattr__(self, "float_shares", shares)
        object.__setattr__(self, "float_as_of", _opt_text(self.float_as_of, "float_as_of"))
        object.__setattr__(self, "float_source", _text(self.float_source, "float_source"))
        if self.float_shares is None and self.float_source != "missing":
            raise ValueError("float_source must be 'missing' when float_shares is null")
        if self.float_shares is not None and self.float_source == "missing":
            raise ValueError("float_source cannot be 'missing' when float_shares is known")
        object.__setattr__(self, "rvol", _finite(self.rvol, "rvol", minimum=0.0, allow_none=True))
        baseline = self.rvol_baseline if isinstance(self.rvol_baseline, str) else ""
        object.__setattr__(self, "rvol_baseline", baseline.strip())
        if self.rvol is not None and not self.rvol_baseline:
            raise ValueError("rvol_baseline must describe the window and method when rvol is known")
        object.__setattr__(
            self, "premarket_volume_cum",
            _finite(self.premarket_volume_cum, "premarket_volume_cum", minimum=0.0, allow_none=True))
        object.__setattr__(
            self, "dollar_volume_20d",
            _finite(self.dollar_volume_20d, "dollar_volume_20d", minimum=0.0, allow_none=True))
        object.__setattr__(
            self, "spread_bps",
            _finite(self.spread_bps, "spread_bps", minimum=0.0, allow_none=True))
        status = _text(self.status, "status")
        if status not in CANDIDATE_STATUSES:
            raise ValueError(f"status must be one of {CANDIDATE_STATUSES}, got {status!r}")
        object.__setattr__(self, "status", status)
        if not isinstance(self.provenance, Provenance):
            raise ValueError("provenance must be a Provenance")
        expected = _absent_names(
            cik=self.cik, price=self.price, gap_pct=self.gap_pct,
            float_shares=self.float_shares, float_as_of=self.float_as_of,
            rvol=self.rvol, rvol_baseline=self.rvol_baseline,
            premarket_volume_cum=self.premarket_volume_cum,
            dollar_volume_20d=self.dollar_volume_20d, spread_bps=self.spread_bps)
        supplied = self.missing_features
        canonical = tuple(sorted(expected))
        if supplied is None:
            object.__setattr__(self, "missing_features", canonical)
        else:
            names = _string_list(supplied, "missing_features") if supplied else tuple()
            if tuple(sorted(set(names))) != canonical:
                raise ValueError(
                    f"missing_features {list(names)} does not match absent inputs {list(canonical)}"
                )
            object.__setattr__(self, "missing_features", canonical)
        if self.status == "matched" and any(name in self.missing_features for name in _RANK_FIELDS):
            raise ValueError("status 'matched' requires every ranking measurement")

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "cik": self.cik,
            "as_of_utc": self.as_of_utc,
            "session": self.session,
            "scan_id": self.scan_id,
            "price": self.price,
            "gap_pct": self.gap_pct,
            "float_shares": self.float_shares,
            "float_as_of": self.float_as_of,
            "float_source": self.float_source,
            "rvol": self.rvol,
            "rvol_baseline": self.rvol_baseline,
            "premarket_volume_cum": self.premarket_volume_cum,
            "dollar_volume_20d": self.dollar_volume_20d,
            "spread_bps": self.spread_bps,
            "status": self.status,
            "missing_features": list(self.missing_features or ()),
            "provenance": self.provenance.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScanCandidate:
        fields = (
            "symbol", "cik", "as_of_utc", "session", "scan_id", "price", "gap_pct",
            "float_shares", "float_as_of", "float_source", "rvol", "rvol_baseline",
            "premarket_volume_cum", "dollar_volume_20d", "spread_bps", "status",
            "missing_features", "provenance",
        )
        body = _exact_keys(data, fields, "ScanCandidate")
        body["provenance"] = Provenance.from_dict(body["provenance"])
        body["missing_features"] = tuple(body["missing_features"])
        return cls(**body)

    def to_json(self) -> str:
        return _json_ready(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> ScanCandidate:
        return cls.from_dict(_object(text))


@dataclass(frozen=True)
class CatalystEvent:
    """One catalyst. ``usable_at`` is the look-ahead gate for ranking."""

    event_id: str
    symbol: str
    cik: str | None
    headline: str
    category: str
    source: str
    source_url: str
    source_published_at_utc: str
    first_seen_at_utc: str
    content_hash: str
    verified: bool
    verification: Verification
    promotional: bool
    confidence: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _text(self.event_id, "event_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        cik = self.cik
        if isinstance(cik, bool):
            raise ValueError("cik must be a string, an int, or null")
        if isinstance(cik, int):
            cik = str(cik)
        object.__setattr__(self, "cik", _opt_text(cik, "cik"))
        object.__setattr__(self, "headline", _text(self.headline, "headline"))
        object.__setattr__(self, "category", _text(self.category, "category"))
        object.__setattr__(self, "source", _text(self.source, "source"))
        object.__setattr__(self, "source_url", _text(self.source_url, "source_url"))
        object.__setattr__(
            self, "source_published_at_utc",
            format_utc(self.source_published_at_utc, field="source_published_at_utc"))
        object.__setattr__(
            self, "first_seen_at_utc",
            format_utc(self.first_seen_at_utc, field="first_seen_at_utc"))
        object.__setattr__(self, "content_hash", _text(self.content_hash, "content_hash"))
        if not isinstance(self.verified, bool):
            raise ValueError("verified must be a bool")
        if not isinstance(self.promotional, bool):
            raise ValueError("promotional must be a bool")
        if not isinstance(self.verification, Verification):
            raise ValueError("verification must be a Verification")
        object.__setattr__(
            self, "confidence",
            _finite(self.confidence, "confidence", minimum=0.0, maximum=1.0))

    def usable_at(self, as_of: datetime | str) -> bool:
        """True only when both known times are at or before ``as_of``.

        The later of publication and first sighting is what the ranker is
        allowed to use. An event that was published, or first seen, after
        ``as_of`` is not usable.
        """
        as_of_utc = parse_utc(as_of, field="as_of")
        published = parse_utc(self.source_published_at_utc, field="source_published_at_utc")
        first_seen = parse_utc(self.first_seen_at_utc, field="first_seen_at_utc")
        return max(published, first_seen) <= as_of_utc

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "symbol": self.symbol,
            "cik": self.cik,
            "headline": self.headline,
            "category": self.category,
            "source": self.source,
            "source_url": self.source_url,
            "source_published_at_utc": self.source_published_at_utc,
            "first_seen_at_utc": self.first_seen_at_utc,
            "content_hash": self.content_hash,
            "verified": self.verified,
            "verification": self.verification.to_dict(),
            "promotional": self.promotional,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CatalystEvent:
        fields = (
            "event_id", "symbol", "cik", "headline", "category", "source",
            "source_url", "source_published_at_utc", "first_seen_at_utc",
            "content_hash", "verified", "verification", "promotional", "confidence",
        )
        body = _exact_keys(data, fields, "CatalystEvent")
        body["verification"] = Verification.from_dict(body["verification"])
        return cls(**body)

    def to_json(self) -> str:
        return _json_ready(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> CatalystEvent:
        return cls.from_dict(_object(text))


@dataclass(frozen=True)
class ScoreComponent:
    """One named contribution. ``max`` is the component's weight."""

    name: str
    points: float
    max: float
    available: bool
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _text(self.name, "component.name"))
        points = _finite(self.points, "component.points", minimum=0.0)
        weight = _finite(self.max, "component.max", minimum=0.0)
        if points > weight + 1e-9:
            raise ValueError(f"{self.name} points {points} exceed max {weight}")
        object.__setattr__(self, "points", round(float(points), 4))
        object.__setattr__(self, "max", round(float(weight), 4))
        if not isinstance(self.available, bool):
            raise ValueError("component.available must be a bool")
        if not self.available and self.points != 0:
            raise ValueError(f"{self.name} is missing and must score 0")
        object.__setattr__(self, "reason", _text(self.reason, "component.reason"))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "points": self.points,
            "max": self.max,
            "available": self.available,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScoreComponent:
        body = _exact_keys(data, ("name", "points", "max", "available", "reason"), "component")
        return cls(**body)


@dataclass(frozen=True)
class InputsRef:
    """Pointers back to the records that produced a setup, not copies of them."""

    scan_id: str
    catalyst_event_ids: tuple[str, ...]
    ldms_signal_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "scan_id", _text(self.scan_id, "inputs_ref.scan_id"))
        ids = self.catalyst_event_ids
        if isinstance(ids, list):
            ids = tuple(ids)
        object.__setattr__(self, "catalyst_event_ids", _string_list(ids, "catalyst_event_ids")
                           if ids else tuple())
        signal = self.ldms_signal_id
        object.__setattr__(self, "ldms_signal_id", None if signal is None else _text(signal, "ldms_signal_id"))

    def to_dict(self) -> dict:
        return {
            "scan_id": self.scan_id,
            "catalyst_event_ids": list(self.catalyst_event_ids),
            "ldms_signal_id": self.ldms_signal_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> InputsRef:
        body = _exact_keys(
            data, ("scan_id", "catalyst_event_ids", "ldms_signal_id"), "inputs_ref")
        return cls(
            scan_id=body["scan_id"],
            catalyst_event_ids=tuple(body["catalyst_event_ids"]),
            ldms_signal_id=body["ldms_signal_id"],
        )


@dataclass(frozen=True)
class RankedSetup:
    """Per-symbol setup rank. A score, not an order.

    ``A+`` requires a ``verified_catalyst`` component that was actually
    awarded points. A failed hard gate requires classification ``reject``.
    """

    symbol: str
    as_of: str
    total: float
    classification: str
    components: tuple[ScoreComponent, ...]
    missing: tuple[str, ...]
    hard_gates_failed: tuple[str, ...]
    inputs_ref: InputsRef

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "as_of", format_utc(self.as_of, field="as_of"))
        total = _finite(self.total, "total", minimum=0.0)
        object.__setattr__(self, "total", round(float(total), 4))
        classification = _text(self.classification, "classification")
        if classification not in CLASSIFICATIONS:
            raise ValueError(f"classification must be one of {CLASSIFICATIONS}")
        object.__setattr__(self, "classification", classification)
        components = self.components
        if isinstance(components, list):
            components = tuple(components)
        if not isinstance(components, tuple) or not components:
            raise ValueError("components must be a non-empty list")
        if not all(isinstance(item, ScoreComponent) for item in components):
            raise ValueError("components must be ScoreComponent values")
        names = [item.name for item in components]
        if len(names) != len(set(names)):
            raise ValueError("component names must be unique")
        object.__setattr__(self, "components", components)
        points = round(sum(item.points for item in components), 4)
        if abs(self.total - points) > 1e-6:
            raise ValueError(f"total {self.total} does not equal component points {points}")
        missing_in = self.missing
        if isinstance(missing_in, list):
            missing_in = tuple(missing_in)
        missing = _string_list(missing_in, "missing") if missing_in else tuple()
        unavailable = tuple(item.name for item in components if not item.available)
        available = {item.name for item in components if item.available}
        if any(name in available for name in missing):
            raise ValueError("an available component cannot be listed as missing")
        if any(name not in missing for name in unavailable):
            raise ValueError("every unavailable component must be listed as missing")
        object.__setattr__(self, "missing", tuple(sorted(set(missing))))
        gates = self.hard_gates_failed
        if isinstance(gates, list):
            gates = tuple(gates)
        gate_names = _string_list(gates, "hard_gates_failed") if gates else tuple()
        object.__setattr__(self, "hard_gates_failed", tuple(dict.fromkeys(gate_names)))
        if self.hard_gates_failed and self.classification != "reject":
            raise ValueError("a failed hard gate requires classification 'reject'")
        if not isinstance(self.inputs_ref, InputsRef):
            raise ValueError("inputs_ref must be an InputsRef")
        catalyst = next((item for item in components if item.name == "verified_catalyst"), None)
        if self.classification == "A+" and (
            catalyst is None or not catalyst.available or catalyst.points <= 0
        ):
            raise ValueError("A+ requires awarded verified_catalyst points")

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "as_of": self.as_of,
            "total": self.total,
            "classification": self.classification,
            "components": [item.to_dict() for item in self.components],
            "missing": list(self.missing),
            "hard_gates_failed": list(self.hard_gates_failed),
            "inputs_ref": self.inputs_ref.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RankedSetup:
        fields = (
            "symbol", "as_of", "total", "classification", "components",
            "missing", "hard_gates_failed", "inputs_ref",
        )
        body = _exact_keys(data, fields, "RankedSetup")
        body["components"] = tuple(ScoreComponent.from_dict(item) for item in body["components"])
        body["missing"] = tuple(body["missing"])
        body["hard_gates_failed"] = tuple(body["hard_gates_failed"])
        body["inputs_ref"] = InputsRef.from_dict(body["inputs_ref"])
        return cls(**body)

    def to_json(self) -> str:
        return _json_ready(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> RankedSetup:
        return cls.from_dict(_object(text))


def _mapping(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, dict):
            return payload
    raise TypeError("scanner output must be a dict or provide to_dict()")


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _scan_identity(payload: Mapping[str, Any], explicit: str | None, *,
                   symbol: str, as_of: str) -> str:
    """A scan id from the payload, or a deterministic stand-in.

    The scanner does not emit ``scan_id``. A parent scan dict uses
    ``{scanner_version}:{scanned_at}``. A single row with neither uses
    ``symbol:{symbol}:{as_of}``. An explicit id, or a ``scan_id`` key the
    scanner may add later, wins.
    """
    if explicit:
        return explicit
    own = payload.get("scan_id")
    if isinstance(own, str) and own.strip():
        return own.strip()
    stamped = payload.get("scanned_at")
    if isinstance(stamped, str) and stamped.strip():
        version = payload.get("scanner_version") or "scanner"
        return f"{version}:{stamped.strip()}"
    return f"symbol:{symbol}:{as_of}"


def _spread_bps(snapshot: Mapping[str, Any], price: float | None) -> float | None:
    """Basis points from the scanner snapshot. Invalid quotes stay missing."""
    source = snapshot.get("spread_source")
    if source in {None, "missing", "invalid"}:
        return None
    pct = _num(snapshot.get("spread_pct"))
    if pct is not None and pct >= 0:
        return pct * 10_000.0
    absolute = _num(snapshot.get("spread_abs"))
    if absolute is not None and absolute >= 0 and price not in (None, 0):
        return absolute / float(price) * 10_000.0
    return None


def _first_number(snapshot: Mapping[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in snapshot:
            number = _num(snapshot.get(key))
            if number is not None and number >= 0:
                return number
    return None


def scan_candidate_from_scanner(result: Any, *, scan_id: str | None = None,
                                retrieved_at: str | None = None,
                                scan_meta: Mapping[str, Any] | None = None,
                                ) -> ScanCandidate:
    """Convert one scanner row into a :class:`ScanCandidate`.

    Accepts a ``SymbolResult`` or the dict from ``SymbolResult.to_dict()``.
    Also accepts a bare snapshot dict. Reads these snapshot keys:

    ``symbol``, ``phase``, ``as_of``, ``last_ts``, ``price``, ``change_pct``,
    ``float_shares``, ``float_as_of``, ``source``, ``rel_volume``,
    ``rel_volume_basis``, ``premarket_volume``, ``premarket_volume_source``,
    ``spread_source``, ``spread_pct``, ``spread_abs``, ``dataset_id``,
    ``cik``, ``dollar_volume_20d`` (or ``avg_dollar_volume_20d``),
    ``data_error``.

    ``phase`` maps ``premarket`` → ``premarket``, ``regular`` → ``regular``,
    ``afterhours`` → ``after``. Any other phase, including ``closed``, raises
    :class:`UnmappedScannerSession`.

    The scanner's own score and eligibility are not copied. Setup gates are
    applied later by :mod:`pal.ranking.setups`. A row with no price is
    ``rejected``. A row that is missing any ranking measurement is
    ``degraded``. Current scanner snapshots have no 20-day dollar volume,
    no float as-of date, and usually no quote, so those candidates are
    ``degraded`` until the snapshot carries the keys above.
    """
    payload = _mapping(result)
    meta = dict(scan_meta or {})
    if "snapshot" in payload and isinstance(payload["snapshot"], dict):
        row, snapshot = payload, payload["snapshot"]
    else:
        row, snapshot = payload, payload
    symbol = str(snapshot.get("symbol") or row.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("scanner row has no symbol")
    phase = snapshot.get("phase")
    if phase not in _PHASE_TO_SESSION:
        detail = snapshot.get("data_error")
        raise UnmappedScannerSession(symbol, phase, None if detail is None else str(detail))
    session = _PHASE_TO_SESSION[str(phase)]
    as_of_raw = snapshot.get("as_of") or snapshot.get("last_ts") or meta.get("as_of")
    if not as_of_raw:
        raise UnmappedScannerSession(symbol, phase, "no as_of or last_ts on the snapshot")
    as_of = format_utc(str(as_of_raw), field="as_of_utc")
    price = _num(snapshot.get("price"))
    if price is not None and price < 0:
        price = None
    shares = _num(snapshot.get("float_shares"))
    if shares is not None and shares <= 0:
        shares = None
    gap = _num(snapshot.get("change_pct"))
    rvol = _num(snapshot.get("rel_volume"))
    if rvol is not None and rvol < 0:
        rvol = None
    baseline = snapshot.get("rel_volume_basis")
    baseline_text = baseline.strip() if isinstance(baseline, str) else ""
    if snapshot.get("premarket_volume_source") == "missing":
        premarket = None
    else:
        premarket = _num(snapshot.get("premarket_volume"))
        if premarket is not None and premarket < 0:
            premarket = None
    dollar = _first_number(snapshot, ("dollar_volume_20d", "avg_dollar_volume_20d"))
    spread = _spread_bps(snapshot, price)
    float_as_of = snapshot.get("float_as_of")
    float_as_of_text = float_as_of.strip() if isinstance(float_as_of, str) else None
    cik = snapshot.get("cik", row.get("cik"))
    source = snapshot.get("source") or row.get("source") or "scanner"
    if not isinstance(source, str) or not source.strip():
        source = "scanner"
    dataset_id = snapshot.get("dataset_id", row.get("dataset_id"))
    if isinstance(dataset_id, bool):
        dataset_id = None
    retrieved = retrieved_at or meta.get("scanned_at") or as_of
    identity_payload = dict(meta)
    identity_payload.update(row)
    identity = _scan_identity(identity_payload, scan_id, symbol=symbol, as_of=as_of)
    blockers = row.get("blockers") or []
    data_failure = bool(snapshot.get("data_error")) or (
        isinstance(blockers, (list, tuple)) and "data" in blockers
    )
    candidate = ScanCandidate(
        symbol=symbol,
        cik=None if cik is None else str(cik),
        as_of_utc=as_of,
        session=session,
        scan_id=identity,
        price=price,
        gap_pct=gap,
        float_shares=shares,
        float_as_of=float_as_of_text,
        float_source="missing" if shares is None else f"scanner.float_proxy:{source.strip()}",
        rvol=rvol,
        rvol_baseline=baseline_text,
        premarket_volume_cum=premarket,
        dollar_volume_20d=dollar,
        spread_bps=spread,
        status="degraded",
        missing_features=None,
        provenance=Provenance(source=source.strip(), retrieved_at=str(retrieved),
                              dataset_id=dataset_id),
    )
    rank_missing = any(name in (candidate.missing_features or ()) for name in _RANK_FIELDS)
    if data_failure or price is None:
        status = "rejected"
    elif rank_missing:
        status = "degraded"
    else:
        status = "matched"
    if status == candidate.status:
        return candidate
    return ScanCandidate(
        symbol=candidate.symbol,
        cik=candidate.cik,
        as_of_utc=candidate.as_of_utc,
        session=candidate.session,
        scan_id=candidate.scan_id,
        price=candidate.price,
        gap_pct=candidate.gap_pct,
        float_shares=candidate.float_shares,
        float_as_of=candidate.float_as_of,
        float_source=candidate.float_source,
        rvol=candidate.rvol,
        rvol_baseline=candidate.rvol_baseline,
        premarket_volume_cum=candidate.premarket_volume_cum,
        dollar_volume_20d=candidate.dollar_volume_20d,
        spread_bps=candidate.spread_bps,
        status=status,
        missing_features=candidate.missing_features,
        provenance=candidate.provenance,
    )


def adapt_scan(scan: Any, *, scan_id: str | None = None,
               ) -> tuple[list[ScanCandidate], list[dict]]:
    """Convert a scanner ``ScanResult`` into candidates.

    Returns ``(candidates, skipped)``. ``skipped`` holds rows whose phase
    cannot be mapped, each as ``{"symbol", "phase", "reason"}``. Those rows
    are omitted rather than given a guessed session.
    """
    payload = _mapping(scan)
    if "results" in payload and isinstance(payload["results"], list):
        rows = payload["results"]
        meta = payload
    else:
        rows = [payload]
        meta = payload
    derived = scan_id
    if derived is None and isinstance(meta.get("scanned_at"), str):
        version = meta.get("scanner_version") or "scanner"
        derived = f"{version}:{meta['scanned_at']}"
    candidates: list[ScanCandidate] = []
    skipped: list[dict] = []
    for row in rows:
        try:
            candidates.append(scan_candidate_from_scanner(
                row, scan_id=derived, scan_meta=meta if "results" in payload else None,
                retrieved_at=meta.get("scanned_at") if isinstance(meta.get("scanned_at"), str) else None,
            ))
        except UnmappedScannerSession as exc:
            skipped.append({
                "symbol": exc.symbol,
                "phase": exc.phase,
                "reason": str(exc),
            })
    return candidates, skipped
