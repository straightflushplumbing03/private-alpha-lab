"""Per-symbol A+ setup ranking.

Strategy ranking of stored experiments stays in :mod:`pal.ranking` and is
unchanged. A setup rank takes one :class:`~pal.contracts.ScanCandidate`,
the :class:`~pal.contracts.CatalystEvent` rows for that symbol, and the LDMS
component scores, and returns one :class:`~pal.contracts.RankedSetup`.

Hard gates run first. A failed gate classifies the setup as ``reject`` no
matter what the components score. The component points are still recorded so
the rejection can be audited.

Weights, the A+ / A / watchlist cutoffs, and the correlated-input groups come
from :mod:`pal.ldms.scoring`. They are not copied here.

Two inputs that describe the same evidence are not both added into the total:

* ``ScanCandidate.rvol`` is not a scored component. Volume points come only
  from the LDMS ``relative_volume`` component. The candidate's relative
  volume stays on the candidate as a measurement.
* When ``relative_volume`` and ``relative_strength`` both award points, only
  the higher award is kept. :func:`pal.ldms.scoring.score_setup` still lists
  both, because that report is the per-component explanation an ablation
  compares. This ranker is the total that must not count the pair twice.

An A+ classification requires a verified, non-promotional catalyst that is
usable at the candidate's as-of time. Anything else caps the setup at A,
even when the point total reaches the A+ cutoff. A missing component scores
zero and is listed in ``missing``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from pal.config import assert_research_only
from pal.contracts import (
    CatalystEvent,
    InputsRef,
    RankedSetup,
    ScanCandidate,
    ScoreComponent,
    adapt_scan,
)
from pal.ldms.scoring import CORRELATED_GROUPS, DEFAULT_WEIGHTS, classify_total


@dataclass(frozen=True)
class SetupRankConfig:
    """Universe gates for one setup rank.

    Score weights and class cutoffs are not fields. They are read from
    :mod:`pal.ldms.scoring` when the setup is ranked.

    Defaults follow the research universe in the README and the scanner's
    spread percent: price $0.50–$5 inclusive, float under 25 million,
    premarket volume at least 1 million shares, spread at most 200 bps
    (the scanner's ``max_pct`` of 0.02). ``min_dollar_volume_20d`` is off
    until a floor is configured: the README states no dollar-volume number,
    and a made-up floor would reject every name. When a floor is set, a
    missing dollar volume fails the liquidity gate instead of passing.
    """

    min_price: float = 0.50
    max_price: float = 5.0
    max_float_shares: float = 25_000_000
    max_spread_bps: float = 200.0
    min_premarket_volume: float = 1_000_000
    min_dollar_volume_20d: float | None = None

    def __post_init__(self) -> None:
        if self.min_price < 0 or self.max_price < self.min_price:
            raise ValueError("price band is invalid")
        if self.max_float_shares <= 0:
            raise ValueError("max_float_shares must be > 0")
        if self.max_spread_bps < 0:
            raise ValueError("max_spread_bps must be >= 0")
        if self.min_premarket_volume < 0:
            raise ValueError("min_premarket_volume must be >= 0")
        if self.min_dollar_volume_20d is not None and self.min_dollar_volume_20d < 0:
            raise ValueError("min_dollar_volume_20d must be >= 0")


def _weights() -> dict[str, float]:
    return dict(DEFAULT_WEIGHTS)


# score_setup names the VWAP component "vwap_confirmed" and the weight key
# "vwap_confirmation". They are one component. The ranker stores the weight key.
_COMPONENT_ALIASES = {"vwap_confirmed": "vwap_confirmation"}


def _event(value: CatalystEvent) -> CatalystEvent:
    if not isinstance(value, CatalystEvent):
        raise TypeError(
            "catalyst events must be CatalystEvent instances "
            "(a dict is not treated as a missing catalyst)"
        )
    return value


def qualifying_catalysts(events: Sequence[CatalystEvent] | None, *,
                         symbol: str, as_of: str) -> list[CatalystEvent]:
    """Verified, non-promotional events for ``symbol`` that are usable at ``as_of``."""
    if not events:
        return []
    out = []
    for event in events:
        row = _event(event)
        if row.symbol.upper() != symbol.upper():
            continue
        if row.verified and not row.promotional and row.usable_at(as_of):
            out.append(row)
    return out


def catalyst_inputs(events: Sequence[CatalystEvent] | None, *,
                    symbol: str | None, as_of: str | None,
                    ) -> tuple[bool | None, list[str]]:
    """The LDMS ``catalyst_verified`` flag and the event ids that earned it.

    ``events is None`` means the input was not supplied, so the flag is
    ``None`` and the component stays missing. A sequence means the events
    were supplied: the flag is true only for a qualifying event. An empty
    sequence is a real, negative observation, not a missing input.
    """
    if events is None:
        return None, []
    for event in events:
        _event(event)
    if not symbol or not as_of:
        return False, []
    rows = qualifying_catalysts(events, symbol=symbol, as_of=as_of)
    return bool(rows), [row.event_id for row in rows]


def _hard_gates(candidate: ScanCandidate, config: SetupRankConfig) -> list[str]:
    failed: list[str] = []
    price = candidate.price
    if price is None or price < config.min_price or price > config.max_price:
        failed.append("price")
    shares = candidate.float_shares
    if shares is None or shares >= config.max_float_shares:
        failed.append("float")
    spread = candidate.spread_bps
    if spread is None or spread > config.max_spread_bps:
        failed.append("spread")
    if not _liquid(candidate, config):
        failed.append("liquidity")
    return failed


def _liquid(candidate: ScanCandidate, config: SetupRankConfig) -> bool:
    premarket = candidate.premarket_volume_cum
    if premarket is None or premarket < config.min_premarket_volume:
        return False
    floor = config.min_dollar_volume_20d
    if floor is None:
        return True
    dollar = candidate.dollar_volume_20d
    return dollar is not None and dollar >= floor


def _index_components(ldms_scores) -> dict[str, dict]:
    if ldms_scores is None:
        return {}
    rows = _component_rows(ldms_scores)
    indexed = {}
    for row in rows:
        name = row.get("name")
        if isinstance(name, str) and name:
            canonical = _COMPONENT_ALIASES.get(name, name)
            if canonical in indexed and name != canonical:
                continue
            indexed[canonical] = row
    return indexed


def _component_rows(ldms_scores) -> list[dict]:
    if hasattr(ldms_scores, "components") and not isinstance(ldms_scores, (dict, list, tuple)):
        return [_row_from_component(item) for item in ldms_scores.components]
    if isinstance(ldms_scores, Mapping):
        if "components" in ldms_scores and isinstance(ldms_scores["components"], list):
            return [_row_from_component(item) for item in ldms_scores["components"]]
        rows = []
        for name, value in ldms_scores.items():
            if name in {"total", "classification", "missing", "explanation", "note",
                        "max_possible", "inputs", "available", "dataset_id"}:
                continue
            row = _row_from_component(value)
            row.setdefault("name", name)
            rows.append(row)
        return rows
    if isinstance(ldms_scores, (list, tuple)):
        return [_row_from_component(item) for item in ldms_scores]
    raise TypeError("LDMS component scores must be a SetupScore, a list, or a mapping")


def _row_from_component(value) -> dict:
    if isinstance(value, ScoreComponent):
        return value.to_dict()
    if hasattr(value, "to_dict") and not isinstance(value, dict):
        payload = value.to_dict()
        if isinstance(payload, dict):
            if "max" not in payload and "max_points" in payload:
                payload = dict(payload)
                payload["max"] = payload["max_points"]
            return payload
    if isinstance(value, Mapping):
        row = dict(value)
        if "max" not in row and "max_points" in row:
            row["max"] = row["max_points"]
        return row
    raise TypeError("an LDMS component must be a ScoreComponent, a mapping, or to_dict()")


def _measured_components(ldms_scores, weights: Mapping[str, float]) -> list[ScoreComponent]:
    provided = _index_components(ldms_scores)
    components: list[ScoreComponent] = []
    for name, weight in weights.items():
        if name == "verified_catalyst":
            continue
        row = provided.get(name)
        if row is None or row.get("available") is False or row.get("available") is None:
            reason = "unavailable: not supplied"
            if row is not None and row.get("reason"):
                reason = str(row["reason"])
            components.append(ScoreComponent(name, 0.0, float(weight), False, reason))
            continue
        points = row.get("points", 0.0)
        try:
            awarded = float(points)
        except (TypeError, ValueError):
            awarded = 0.0
        if awarded < 0:
            awarded = 0.0
        if awarded > float(weight):
            awarded = float(weight)
        reason = str(row.get("reason") or "measured")
        components.append(ScoreComponent(name, awarded, float(weight), True, reason))
    return components


def _catalyst_component(events, *, symbol: str, as_of: str, weight: float,
                        ) -> tuple[ScoreComponent, bool, list[str]]:
    if events is None:
        return (
            ScoreComponent(
                "verified_catalyst", 0.0, weight, False,
                "unavailable: no catalyst events were supplied",
            ),
            False,
            [],
        )
    for event in events:
        _event(event)
    qualifying = qualifying_catalysts(events, symbol=symbol, as_of=as_of)
    examined = [event.event_id for event in events if event.symbol.upper() == symbol.upper()]
    if qualifying:
        ids = [event.event_id for event in qualifying]
        return (
            ScoreComponent(
                "verified_catalyst", weight, weight, True,
                "verified non-promotional catalyst usable at as_of (" + ", ".join(ids) + ")",
            ),
            True,
            examined,
        )
    return (
        ScoreComponent(
            "verified_catalyst", 0.0, weight, True,
            "not met: " + _catalyst_gap(events, symbol=symbol, as_of=as_of),
        ),
        False,
        examined,
    )


def _catalyst_gap(events: Sequence[CatalystEvent], *, symbol: str, as_of: str) -> str:
    own = [event for event in events if event.symbol.upper() == symbol.upper()]
    if not own:
        return "no catalyst event for this symbol"
    parts = []
    for event in own:
        if not event.verified:
            parts.append(f"{event.event_id} unverified")
        elif event.promotional:
            parts.append(f"{event.event_id} promotional")
        elif not event.usable_at(as_of):
            parts.append(f"{event.event_id} not usable at as_of")
        else:
            parts.append(f"{event.event_id} not counted")
    return "; ".join(parts)


def _drop_correlated(components: list[ScoreComponent]) -> list[ScoreComponent]:
    """Keep the higher positive award in each correlated group and zero the rest."""
    by_name = {item.name: item for item in components}
    for group in CORRELATED_GROUPS:
        positive = [
            by_name[name] for name in group
            if name in by_name and by_name[name].available and by_name[name].points > 0
        ]
        if len(positive) < 2:
            continue
        keep = positive[0]
        for item in positive[1:]:
            if item.points > keep.points:
                keep = item
        for item in positive:
            if item.name == keep.name:
                continue
            by_name[item.name] = ScoreComponent(
                item.name, 0.0, item.max, True,
                f"not counted: correlated with {keep.name}; {item.reason}",
            )
    return [by_name[item.name] for item in components]


def _signal_id(ldms_scores, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    if isinstance(ldms_scores, Mapping):
        value = ldms_scores.get("ldms_signal_id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def rank_setup(candidate: ScanCandidate,
               catalysts: Sequence[CatalystEvent] | None,
               ldms_scores,
               *,
               config: SetupRankConfig | None = None,
               ldms_signal_id: str | None = None,
               as_of: str | None = None) -> RankedSetup:
    """Rank one symbol. Research only: the result does not place an order."""
    assert_research_only()
    if not isinstance(candidate, ScanCandidate):
        raise TypeError("candidate must be a ScanCandidate")
    config = config or SetupRankConfig()
    weights = _weights()
    moment = as_of or candidate.as_of_utc
    gates = _hard_gates(candidate, config)
    components = _measured_components(ldms_scores, weights)
    catalyst, awarded, event_ids = _catalyst_component(
        catalysts, symbol=candidate.symbol, as_of=moment,
        weight=float(weights["verified_catalyst"]))
    components.append(catalyst)
    components = _drop_correlated(components)
    # The candidate's rvol is intentionally not appended. See the module docstring.
    total = round(sum(item.points for item in components), 4)
    classification = classify_total(total, catalyst_awarded=awarded)
    if gates:
        classification = "reject"
    missing = [item.name for item in components if not item.available]
    missing.extend(candidate.missing_features or ())
    return RankedSetup(
        symbol=candidate.symbol,
        as_of=moment,
        total=total,
        classification=classification,
        components=tuple(components),
        missing=tuple(missing),
        hard_gates_failed=tuple(gates),
        inputs_ref=InputsRef(
            scan_id=candidate.scan_id,
            catalyst_event_ids=tuple(event_ids),
            ldms_signal_id=_signal_id(ldms_scores, ldms_signal_id),
        ),
    )


_CLASS_ORDER = {"A+": 0, "A": 1, "watchlist": 2, "reject": 3}


def rank_scan(scan, *, catalysts: Sequence[CatalystEvent] | None = None,
              ldms_by_symbol: Mapping[str, object] | None = None,
              config: SetupRankConfig | None = None,
              ) -> tuple[list[RankedSetup], list[dict]]:
    """Adapt a scanner payload and rank each mapped symbol.

    Symbols whose session cannot be mapped are returned in ``skipped``, not
    given a guessed session. Ranked rows are ordered by class, then total.
    """
    assert_research_only()
    candidates, skipped = adapt_scan(scan)
    scores = {str(symbol).upper(): value for symbol, value in (ldms_by_symbol or {}).items()}
    ranked = [
        rank_setup(candidate, catalysts, scores.get(candidate.symbol), config=config)
        for candidate in candidates
    ]
    ranked.sort(key=lambda row: (_CLASS_ORDER[row.classification], -row.total, row.symbol))
    return ranked, skipped
