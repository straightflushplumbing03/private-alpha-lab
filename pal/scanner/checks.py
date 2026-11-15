"""Filter and signal checks.

A check is a pure function of a :class:`~pal.scanner.snapshot.SymbolSnapshot`
and its spec. Filters decide who is in the universe. Signals describe what
price just did. Both return the same result shape so the engine can rank
them and explain every pass and failure.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pal.scanner.config import CheckSpec, ScannerConfig
from pal.scanner.snapshot import SymbolSnapshot


@dataclass(frozen=True)
class CheckResult:
    name: str
    kind: str  # "filter" or "signal"
    enabled: bool
    mode: str
    status: str  # pass | fail | skip | pending | disabled
    score_mode: str
    weight: float
    reason: str
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "enabled": self.enabled,
            "mode": self.mode,
            "status": self.status,
            "score_mode": self.score_mode,
            "weight": self.weight,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass(frozen=True)
class Check:
    """One named filter or signal: its spec plus the function that evaluates it."""

    name: str
    kind: str
    spec: CheckSpec
    evaluate: Callable[[SymbolSnapshot, CheckSpec], CheckResult]


def build_checks(config: ScannerConfig) -> list[Check]:
    """The scan's check list, in report order."""
    return [
        Check("price", "filter", config.price, _price),
        Check("float", "filter", config.float_shares, _float_shares),
        Check("premarket_volume", "filter", config.premarket_volume, _premarket),
        Check("rel_volume", "filter", config.rel_volume, _rel_volume),
        Check("momentum", "filter", config.momentum, _momentum),
        Check("spread", "filter", config.spread, _spread),
        Check("freshness", "filter", config.freshness, _freshness),
        Check("vwap_reclaim", "signal", config.vwap_reclaim, _vwap_reclaim),
        Check("vwap_rejection", "signal", config.vwap_rejection, _vwap_rejection),
        Check("moving_average", "signal", config.moving_average, _moving_average),
        Check("previous_day_high", "signal", config.previous_day_high, _previous_day_high),
        Check("opening_range", "signal", config.opening_range, _opening_range),
    ]


def evaluate_checks(snapshot: SymbolSnapshot, config: ScannerConfig) -> list[CheckResult]:
    if snapshot.data_error:
        return [CheckResult(
            name="data",
            kind="filter",
            enabled=True,
            mode="required",
            status="fail",
            score_mode="gate",
            weight=1.0,
            reason=snapshot.data_error,
            details={"missing": True},
        )]
    results = []
    for check in build_checks(config):
        if not check.spec.enabled:
            results.append(CheckResult(
                name=check.name,
                kind=check.kind,
                enabled=False,
                mode=check.spec.mode,
                status="disabled",
                score_mode=check.spec.score_mode,
                weight=check.spec.weight,
                reason="disabled",
                details={},
            ))
            continue
        results.append(check.evaluate(snapshot, check.spec))
    return results


def score_checks(results: list[CheckResult]) -> float:
    """0–100 over gate checks that passed or failed, plus bonus points.

    Skipped, pending, disabled and informational checks do not move the score.
    A bonus signal adds its weight when it passes and adds nothing when it
    does not, so a missing confirmation does not punish an otherwise clean name.
    """
    gate = [c for c in results if c.score_mode == "gate" and c.status in {"pass", "fail"}]
    if gate:
        denom = sum(c.weight for c in gate)
        numer = sum(c.weight for c in gate if c.status == "pass")
        base = (100.0 * numer / denom) if denom else 0.0
    else:
        base = 0.0
    bonus = sum(c.weight for c in results if c.score_mode == "bonus" and c.status == "pass")
    return round(base + bonus, 6)


def missing_inputs(results: list[CheckResult]) -> list[str]:
    """Enabled checks whose input was absent.

    A check that does not apply (freshness with no ``as_of``) is not missing.
    Disabled checks are not listed. The caller decides whether a missing input
    blocks eligibility; by default it does not.
    """
    names: list[str] = []
    for check in results:
        if not check.enabled:
            continue
        details = check.details or {}
        if details.get("not_applicable"):
            continue
        if details.get("missing"):
            names.append(check.name)
    return names


def eligibility_blockers(results: list[CheckResult]) -> list[str]:
    """Required checks that are not a pass and not an explicit skip."""
    blocked = []
    for check in results:
        if not check.enabled or check.mode != "required":
            continue
        if check.status in {"pass", "skip", "disabled"}:
            continue
        blocked.append(check.name)
    return blocked


def _done(name: str, kind: str, spec: CheckSpec, *, status: str, reason: str,
          details: dict[str, Any] | None = None) -> CheckResult:
    return CheckResult(
        name=name,
        kind=kind,
        enabled=True,
        mode=spec.mode,
        status=status,
        score_mode=spec.score_mode,
        weight=float(spec.weight),
        reason=reason,
        details=details or {},
    )


def _missing(name: str, kind: str, spec: CheckSpec, reason: str,
             details: dict[str, Any] | None = None) -> CheckResult:
    status = "fail" if spec.missing == "fail" else "skip"
    payload = {"missing": True}
    if details:
        payload.update(details)
    return _done(name, kind, spec, status=status, reason=reason, details=payload)


def _compare(value: float, threshold: float, op: str) -> bool:
    if op == "gt":
        return value > threshold
    if op == "ge":
        return value >= threshold
    raise ValueError(f"unknown comparison {op!r}")


def _price(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.price is None:
        return _missing("price", "filter", spec, "last price is missing")
    ok = spec.min_price <= snap.price <= spec.max_price
    return _done(
        "price", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"price {snap.price:.4f} is inside [{spec.min_price:.4f}, {spec.max_price:.4f}]"
            if ok else
            f"price {snap.price:.4f} is outside [{spec.min_price:.4f}, {spec.max_price:.4f}]"
        ),
        details={"price": snap.price, "min": spec.min_price, "max": spec.max_price},
    )


def _float_shares(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.float_shares is None:
        return _missing(
            "float", "filter", spec,
            "float is not in the data (missing float is not treated as zero)",
        )
    ok = snap.float_shares < spec.max_shares
    return _done(
        "float", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"float {snap.float_shares:.0f} is under {spec.max_shares:.0f}"
            if ok else
            f"float {snap.float_shares:.0f} is not under {spec.max_shares:.0f}"
        ),
        details={"float_shares": snap.float_shares, "max_shares": spec.max_shares},
    )


def _premarket(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.premarket_volume is None:
        return _missing(
            "premarket_volume", "filter", spec,
            "premarket volume is not in the data (no premarket bars and no column)",
        )
    ok = _compare(snap.premarket_volume, spec.min_shares, spec.op)
    op = ">" if spec.op == "gt" else ">="
    return _done(
        "premarket_volume", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"premarket volume {snap.premarket_volume:.0f} {op} {spec.min_shares:.0f} "
            f"(source: {snap.premarket_volume_source})"
            if ok else
            f"premarket volume {snap.premarket_volume:.0f} is not {op} {spec.min_shares:.0f} "
            f"(source: {snap.premarket_volume_source})"
        ),
        details={
            "premarket_volume": snap.premarket_volume,
            "min_shares": spec.min_shares,
            "op": spec.op,
            "source": snap.premarket_volume_source,
        },
    )


def _rel_volume(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.rel_volume is None:
        return _missing(
            "rel_volume", "filter", spec,
            snap.rel_volume_basis or "relative volume baseline is not available",
            {"basis": snap.rel_volume_basis},
        )
    ok = _compare(snap.rel_volume, spec.min_multiple, spec.op)
    op = ">" if spec.op == "gt" else ">="
    return _done(
        "rel_volume", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"relative volume {snap.rel_volume:.4f} {op} {spec.min_multiple:.4f} "
            f"({snap.rel_volume_basis})"
            if ok else
            f"relative volume {snap.rel_volume:.4f} is not {op} {spec.min_multiple:.4f} "
            f"({snap.rel_volume_basis})"
        ),
        details={
            "rel_volume": snap.rel_volume,
            "min_multiple": spec.min_multiple,
            "op": spec.op,
            "basis": snap.rel_volume_basis,
            "session_volume": snap.session_volume,
            "baseline_volume": snap.baseline_volume,
            "baseline_sessions": snap.baseline_sessions,
            "bar_rel_volume": snap.bar_rel_volume,
        },
    )


def _momentum(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.change_pct is None:
        return _missing(
            "momentum", "filter", spec,
            "percent change needs a prior regular-session close and a last price",
        )
    ok = spec.min_pct <= snap.change_pct <= spec.max_pct
    return _done(
        "momentum", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"change vs prior close {snap.prior_close:.4f} ({snap.prior_close_date}) "
            f"is {snap.change_pct:+.4f}%, inside [{spec.min_pct:g}%, {spec.max_pct:g}%]"
            if ok else
            f"change vs prior close {snap.prior_close:.4f} ({snap.prior_close_date}) "
            f"is {snap.change_pct:+.4f}%, outside [{spec.min_pct:g}%, {spec.max_pct:g}%]"
        ),
        details={
            "change_pct": snap.change_pct,
            "prior_close": snap.prior_close,
            "prior_close_date": snap.prior_close_date,
            "min_pct": spec.min_pct,
            "max_pct": spec.max_pct,
        },
    )


def _spread(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.spread_source in {"missing", "invalid"} or snap.spread_abs is None:
        reason = ("bid/ask is invalid" if snap.spread_source == "invalid"
                  else "no bid/ask or spread on the last bar")
        return _missing("spread", "filter", spec, reason, {"source": snap.spread_source})
    if spec.max_abs is None and spec.max_pct is None:
        return _done(
            "spread", "filter", spec, status="fail",
            reason="no spread limit is configured",
            details={"spread_abs": snap.spread_abs, "spread_pct": snap.spread_pct},
        )
    abs_ok = True if spec.max_abs is None else snap.spread_abs <= spec.max_abs
    if spec.max_pct is None:
        pct_ok = True
        pct_known = True
    elif snap.spread_pct is None:
        pct_ok = False
        pct_known = False
    else:
        pct_ok = snap.spread_pct <= spec.max_pct
        pct_known = True
    ok = (abs_ok and pct_ok) if spec.combine == "and" else (abs_ok or pct_ok)
    parts = []
    if spec.max_abs is not None:
        parts.append(
            f"${snap.spread_abs:.4f} {'<=' if abs_ok else '>'} ${spec.max_abs:.4f}"
        )
    if spec.max_pct is not None:
        if pct_known and snap.spread_pct is not None:
            parts.append(
                f"{snap.spread_pct * 100:.4f}% {'<=' if pct_ok else '>'} "
                f"{spec.max_pct * 100:.4f}% of mid"
            )
        else:
            parts.append("spread percent unavailable")
    joiner = " and " if spec.combine == "and" else " or "
    reason = ("spread " if ok else "spread fails: ") + joiner.join(parts)
    return _done(
        "spread", "filter", spec,
        status="pass" if ok else "fail",
        reason=reason,
        details={
            "spread_abs": snap.spread_abs,
            "spread_pct": snap.spread_pct,
            "bid": snap.bid,
            "ask": snap.ask,
            "max_abs": spec.max_abs,
            "max_pct": spec.max_pct,
            "combine": spec.combine,
            "source": snap.spread_source,
        },
    )


def _freshness(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.as_of is None:
        return _missing(
            "freshness", "filter", spec,
            "no as_of was supplied; the scan is aligned to the last bar",
            {"not_applicable": True},
        )
    if snap.bar_age_minutes is None or snap.last_ts is None:
        return _missing("freshness", "filter", spec, "last bar time is missing")
    ok = snap.bar_age_minutes <= spec.max_bar_age_minutes
    return _done(
        "freshness", "filter", spec,
        status="pass" if ok else "fail",
        reason=(
            f"last bar {snap.last_ts} is {snap.bar_age_minutes:.2f}m old, "
            f"within {spec.max_bar_age_minutes:g}m of {snap.as_of}"
            if ok else
            f"last bar {snap.last_ts} is {snap.bar_age_minutes:.2f}m old, "
            f"staler than {spec.max_bar_age_minutes:g}m before {snap.as_of}"
        ),
        details={
            "bar_age_minutes": snap.bar_age_minutes,
            "max_bar_age_minutes": spec.max_bar_age_minutes,
            "last_ts": snap.last_ts,
            "as_of": snap.as_of,
        },
    )


def _cross_status(bars_since: int | None, deviation: float | None, *,
                  lookback: int, still_on_side: bool, label: str,
                  side_text: str) -> tuple[str, str]:
    if deviation is None:
        return "missing", f"session VWAP {label} is not available"
    if bars_since is None:
        return "fail", f"no VWAP {label} on the scan trade date"
    if bars_since >= lookback:
        return (
            "fail",
            f"last VWAP {label} was {bars_since} bars ago (lookback {lookback})",
        )
    if not still_on_side:
        return (
            "fail",
            f"VWAP {label} {bars_since} bars ago, but the close is no longer {side_text}",
        )
    return (
        "pass",
        f"VWAP {label} {bars_since} bars ago and the close is still {side_text} "
        f"(lookback {lookback})",
    )


def _vwap_reclaim(snap: SymbolSnapshot, spec) -> CheckResult:
    status, reason = _cross_status(
        snap.vwap_reclaim_bars_since, snap.vwap_deviation,
        lookback=spec.lookback_bars,
        still_on_side=snap.vwap_deviation is not None and snap.vwap_deviation >= 0,
        label="reclaim", side_text="at or above VWAP",
    )
    if status == "missing":
        return _missing("vwap_reclaim", "signal", spec, reason)
    return _done(
        "vwap_reclaim", "signal", spec, status=status, reason=reason,
        details={
            "bars_since": snap.vwap_reclaim_bars_since,
            "vwap_deviation": snap.vwap_deviation,
            "vwap": snap.vwap,
            "lookback_bars": spec.lookback_bars,
            "feature_flag": snap.feature_vwap_reclaim,
        },
    )


def _vwap_rejection(snap: SymbolSnapshot, spec) -> CheckResult:
    status, reason = _cross_status(
        snap.vwap_rejection_bars_since, snap.vwap_deviation,
        lookback=spec.lookback_bars,
        still_on_side=snap.vwap_deviation is not None and snap.vwap_deviation <= 0,
        label="rejection", side_text="at or below VWAP",
    )
    if status == "missing":
        return _missing("vwap_rejection", "signal", spec, reason)
    return _done(
        "vwap_rejection", "signal", spec, status=status, reason=reason,
        details={
            "bars_since": snap.vwap_rejection_bars_since,
            "vwap_deviation": snap.vwap_deviation,
            "vwap": snap.vwap,
            "lookback_bars": spec.lookback_bars,
            "feature_flag": snap.feature_vwap_rejection,
        },
    )


def _moving_average(snap: SymbolSnapshot, spec) -> CheckResult:
    if not snap.ma_ready or snap.price is None:
        return _missing(
            "moving_average", "signal", spec,
            snap.ma_detail or "moving averages are not ready",
            {"ma_values": snap.ma_values},
        )
    above = {name: snap.price > value for name, value in snap.ma_values.items()}
    ordered = list(snap.ma_values.items())
    stacked = all(ordered[i][1] > ordered[i + 1][1] for i in range(len(ordered) - 1))
    price_ok = all(above.values())
    stack_ok = stacked or not spec.require_stack
    ok = price_ok and stack_ok
    if ok:
        reason = (
            f"close {snap.price:.4f} is above {', '.join(snap.ma_values)} "
            + ("and the averages are stacked" if spec.require_stack else "")
        )
    elif not price_ok:
        below = [name for name, flag in above.items() if not flag]
        reason = f"close {snap.price:.4f} is not above {', '.join(below)}"
    else:
        reason = "averages are not stacked short above long"
    return _done(
        "moving_average", "signal", spec,
        status="pass" if ok else "fail",
        reason=reason.strip(),
        details={
            "price": snap.price,
            "ma_values": snap.ma_values,
            "price_above": above,
            "stacked": stacked,
            "require_stack": spec.require_stack,
            "kind": snap.ma_kind,
        },
    )


def _previous_day_high(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.prior_day_high is None:
        when = f" ({snap.prior_day_date})" if snap.prior_day_date else ""
        return _missing(
            "previous_day_high", "signal", spec,
            f"no prior-session high is available{when}",
        )
    trigger_value = snap.price if spec.trigger == "close" else snap.session_high
    if trigger_value is None:
        return _missing("previous_day_high", "signal", spec, f"last {spec.trigger} is missing")
    ok = trigger_value > snap.prior_day_high
    label = "close" if spec.trigger == "close" else "session high"
    return _done(
        "previous_day_high", "signal", spec,
        status="pass" if ok else "fail",
        reason=(
            f"{label} {trigger_value:.4f} broke prior high "
            f"{snap.prior_day_high:.4f} from {snap.prior_day_date}"
            if ok else
            f"{label} {trigger_value:.4f} did not break prior high "
            f"{snap.prior_day_high:.4f} from {snap.prior_day_date}"
        ),
        details={
            "trigger": spec.trigger,
            "trigger_value": trigger_value,
            "prior_day_high": snap.prior_day_high,
            "prior_day_date": snap.prior_day_date,
        },
    )


def _opening_range(snap: SymbolSnapshot, spec) -> CheckResult:
    if snap.orb_state == "pending":
        return _done(
            "opening_range", "signal", spec, status="pending",
            reason=snap.orb_detail or "opening range is not complete",
            details={"state": "pending", "window_minutes": spec.window_minutes},
        )
    if snap.orb_state != "ready":
        return _missing(
            "opening_range", "signal", spec,
            snap.orb_detail or "opening range is not available",
            {"window_minutes": spec.window_minutes},
        )
    up = snap.orb_hold_up if spec.hold else snap.orb_ever_up
    down = snap.orb_hold_down if spec.hold else snap.orb_ever_down
    if spec.direction == "up":
        ok = bool(up)
    elif spec.direction == "down":
        ok = bool(down)
    else:
        ok = bool(up) or bool(down)
    hold = "still outside" if spec.hold else "traded outside"
    return _done(
        "opening_range", "signal", spec,
        status="pass" if ok else "fail",
        reason=(
            f"{spec.direction} break of the {spec.window_minutes}m opening range "
            f"({snap.orb_detail}); close {hold} the range"
            if ok else
            f"no {spec.direction} break of the {spec.window_minutes}m opening range "
            f"({snap.orb_detail})"
        ),
        details={
            "window_minutes": spec.window_minutes,
            "direction": spec.direction,
            "hold": spec.hold,
            "orb_high": snap.orb_high,
            "orb_low": snap.orb_low,
            "hold_up": snap.orb_hold_up,
            "hold_down": snap.orb_hold_down,
            "ever_up": snap.orb_ever_up,
            "ever_down": snap.orb_ever_down,
        },
    )
