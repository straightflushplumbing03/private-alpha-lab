"""Scanner configuration.

Settings follow the same environment-variable style as :mod:`pal.config`
(``PAL_SCAN_*``) and can also be overridden from a plain dictionary, which is
what the CLI's JSON file and the tests use. There is no trading switch here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, Mapping


def _parse_bool(raw: str) -> bool:
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"expected a boolean, got {raw!r}")


@dataclass(frozen=True)
class CheckSpec:
    """Enable flag, gate vs. score, and what to do when the input is missing.

    ``mode``
        ``required`` blocks eligibility unless the check passes or is skipped.
        ``preferred`` never blocks; it only affects the score.
    ``missing``
        ``fail`` records a failure when the measurement is absent.
        ``skip`` leaves the check out of the score and out of the gate.
    ``score_mode``
        ``gate`` — pass/fail moves the 0–100 filter score.
        ``bonus`` — a pass adds ``weight`` points and a miss adds nothing.
        ``info`` — reported only; the score does not move.
    """

    enabled: bool = True
    mode: str = "required"
    weight: float = 1.0
    missing: str = "fail"
    score_mode: str = "gate"


@dataclass(frozen=True)
class PriceSpec(CheckSpec):
    """Last price inside an inclusive band. Default $0.50–$5.00."""

    min_price: float = 0.50
    max_price: float = 5.00


@dataclass(frozen=True)
class FloatSpec(CheckSpec):
    """Shares-float under ``max_shares``.

    Preferred by default: a large float lowers the score and does not exclude
    the symbol. Missing float is skipped, not treated as zero.
    """

    mode: str = "preferred"
    missing: str = "skip"
    max_shares: float = 25_000_000


@dataclass(frozen=True)
class PremarketVolumeSpec(CheckSpec):
    """Premarket share volume. Default is strictly greater than 1,000,000."""

    min_shares: float = 1_000_000
    op: str = "gt"


@dataclass(frozen=True)
class RelVolumeSpec(CheckSpec):
    """Relative volume.

    Default baseline (``prior_session_average``)
        Numerator: share volume from 04:00 ET through the as-of bar on the
        scan trade date (premarket plus regular). This is not time-of-day
        adjusted: early in the day, 2x a full prior session is a high bar.
        Denominator: mean regular-session volume of up to
        ``lookback_sessions`` prior trade dates (the scan date is excluded).
        At least ``min_baseline_sessions`` prior sessions are required;
        otherwise the measurement is missing.

    ``trailing_bars``
        Last-bar volume divided by the trailing ``trailing_window``-bar mean,
        current bar included. With the default window of 20 this is the same
        definition as :func:`pal.features.rel_volume`.
    """

    min_multiple: float = 2.0
    op: str = "ge"
    baseline: str = "prior_session_average"
    lookback_sessions: int = 20
    min_baseline_sessions: int = 1
    numerator: str = "extended_to_date"
    denominator: str = "prior_regular"
    trailing_window: int = 20


@dataclass(frozen=True)
class MomentumSpec(CheckSpec):
    """Percent change from the prior regular-session close. Inclusive band."""

    min_pct: float = 10.0
    max_pct: float = 80.0


@dataclass(frozen=True)
class SpreadSpec(CheckSpec):
    """Bid/ask tightness. Preferred, and skipped when no quote is present.

    ``max_abs`` is dollars. ``max_pct`` is a fraction of the mid (0.02 = 2%).
    When both are set, ``combine="and"`` requires both and ``"or"`` requires
    either. Built-in data adapters do not supply quotes.
    """

    mode: str = "preferred"
    missing: str = "skip"
    max_abs: float | None = 0.05
    max_pct: float | None = 0.02
    combine: str = "and"


@dataclass(frozen=True)
class VwapReclaimSpec(CheckSpec):
    """Close crossed from below the session VWAP to at or above it.

    Uses :func:`pal.features.vwap_reclaim`. A cross that exists only because
    the UTC day rolled (the feature's deviation resets) is ignored. The cross
    must fall on the scan trade date and within the last ``lookback_bars``
    bars, and the latest close must still be at or above VWAP.
    """

    mode: str = "preferred"
    missing: str = "skip"
    weight: float = 5.0
    score_mode: str = "bonus"
    lookback_bars: int = 1


@dataclass(frozen=True)
class VwapRejectionSpec(CheckSpec):
    """Close crossed from above the session VWAP to at or below it.

    Same feature and seam rule as the reclaim signal. Informational by
    default: a long-momentum scan reports the rejection and does not treat
    "no rejection" as a scoring penalty. Set ``score_mode`` to ``bonus`` or
    ``gate``, or ``mode`` to ``required``, to make it count.
    """

    mode: str = "preferred"
    missing: str = "skip"
    weight: float = 5.0
    score_mode: str = "info"
    lookback_bars: int = 1


@dataclass(frozen=True)
class MovingAverageSpec(CheckSpec):
    """Price above each configured average, with optional short-over-long stack.

    Averages are causal (EMA uses ``adjust=False``). A period is ready only
    once that many bars exist, so a short frame cannot confirm a 20-period
    average. No moving-average feature is registered in :mod:`pal.features`;
    registering one would change discovery's default feature set, so the
    scanner computes the average on the bars it was given.
    """

    mode: str = "preferred"
    missing: str = "skip"
    weight: float = 5.0
    score_mode: str = "bonus"
    kind: str = "ema"
    periods: tuple[int, ...] = (9, 20)
    require_stack: bool = True


@dataclass(frozen=True)
class PreviousDayHighSpec(CheckSpec):
    """Latest price breaks the prior trade date's regular-session high.

    The break is strict: a print equal to the prior high is not a break.
    ``trigger="close"`` uses the last close. ``trigger="high"`` uses the
    scan day's high (premarket and regular; after-hours too when
    ``include_extended`` is set).
    """

    mode: str = "preferred"
    missing: str = "skip"
    weight: float = 5.0
    score_mode: str = "bonus"
    trigger: str = "close"
    include_extended: bool = False


@dataclass(frozen=True)
class OpeningRangeSpec(CheckSpec):
    """Break of the regular-session opening range.

    The range is the high and low of bars timestamped in
    ``[09:30 ET, 09:30 + window_minutes)``. A bar is inside the window when
    its timestamp falls there; this matches the platform's bar-start stamps.
    The signal stays ``pending`` until the window has elapsed. With
    ``hold=True`` (the default) the latest close must still be outside the
    range. ``pal.features.opening_range_breakout`` is a running session-high
    flag, not this window, so it is not used as the definition.
    """

    mode: str = "preferred"
    missing: str = "skip"
    weight: float = 5.0
    score_mode: str = "bonus"
    window_minutes: int = 15
    direction: str = "up"
    hold: bool = True


@dataclass(frozen=True)
class FreshnessSpec(CheckSpec):
    """Last bar is not older than ``max_bar_age_minutes`` relative to ``as_of``.

    When the caller does not pass ``as_of``, the scan is aligned to the last
    bar and this check is skipped rather than failed.
    """

    missing: str = "skip"
    max_bar_age_minutes: float = 15.0


@dataclass(frozen=True)
class ScannerConfig:
    """All scanner filters and signals, with research defaults applied."""

    price: PriceSpec = PriceSpec()
    float_shares: FloatSpec = FloatSpec()
    premarket_volume: PremarketVolumeSpec = PremarketVolumeSpec()
    rel_volume: RelVolumeSpec = RelVolumeSpec()
    momentum: MomentumSpec = MomentumSpec()
    spread: SpreadSpec = SpreadSpec()
    freshness: FreshnessSpec = FreshnessSpec()
    vwap_reclaim: VwapReclaimSpec = VwapReclaimSpec()
    vwap_rejection: VwapRejectionSpec = VwapRejectionSpec()
    moving_average: MovingAverageSpec = MovingAverageSpec()
    previous_day_high: PreviousDayHighSpec = PreviousDayHighSpec()
    opening_range: OpeningRangeSpec = OpeningRangeSpec()
    # When true, a symbol with any missing check input is not eligible.
    # Default false keeps today's behaviour: a preferred check with no data
    # (float, quotes) is reported as degraded and does not by itself exclude.
    strict_missing: bool = False

    def __post_init__(self) -> None:
        for spec in self._specs():
            _validate_common(spec)
        _validate_price(self.price)
        _validate_float(self.float_shares)
        _validate_op(self.premarket_volume.op, "premarket_volume")
        _validate_op(self.rel_volume.op, "rel_volume")
        _validate_rel(self.rel_volume)
        _validate_momentum(self.momentum)
        _validate_spread(self.spread)
        _validate_vwap(self.vwap_reclaim, "vwap_reclaim")
        _validate_vwap(self.vwap_rejection, "vwap_rejection")
        _validate_ma(self.moving_average)
        _validate_pdh(self.previous_day_high)
        _validate_orb(self.opening_range)
        if self.freshness.max_bar_age_minutes < 0:
            raise ValueError("freshness.max_bar_age_minutes must be >= 0")

    def _specs(self) -> list[CheckSpec]:
        return [value for f in fields(self)
                if isinstance(value := getattr(self, f.name), CheckSpec)]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, CheckSpec):
                out[f.name] = _spec_to_dict(value)
            else:
                out[f.name] = value
        return out

    @classmethod
    def preset(cls, name: str) -> ScannerConfig:
        """Named screens built from the current checks.

        ``equity-smallcap`` is strict: missing float or premarket volume
        makes the symbol ineligible. ``equity-liquid`` keeps price above $5
        and relative volume, and turns off the small-cap inputs. The older
        futures preset is not here; this scanner has no futures-only checks.
        """
        key = (name or "").strip().lower()
        if key == "default":
            return cls()
        off = {
            "spread": {"enabled": False},
            "freshness": {"enabled": False},
            "vwap_reclaim": {"enabled": False},
            "vwap_rejection": {"enabled": False},
            "moving_average": {"enabled": False},
            "previous_day_high": {"enabled": False},
            "opening_range": {"enabled": False},
        }
        if key == "equity-smallcap":
            return cls.from_mapping({
                "strict_missing": True,
                "float_shares": {"mode": "required", "missing": "fail"},
                **off,
            })
        if key == "equity-liquid":
            return cls.from_mapping({
                "price": {"min_price": 5.0, "max_price": 100_000.0},
                "float_shares": {"enabled": False},
                "premarket_volume": {"enabled": False},
                "momentum": {"enabled": False},
                **off,
            })
        known = ", ".join(sorted(PRESETS))
        raise KeyError(f"unknown scan preset: {name}. known: {known}")

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any] | None,
                     *, base: ScannerConfig | None = None) -> ScannerConfig:
        """Overlay ``mapping`` on ``base`` (default: built-in defaults).

        Unknown section or field names raise ``ValueError``. The key ``float``
        is accepted as an alias of ``float_shares``.
        """
        base = base or cls()
        if not mapping:
            return base
        data = dict(mapping)
        if "float" in data and "float_shares" not in data:
            data["float_shares"] = data.pop("float")
        elif "float" in data:
            raise ValueError("pass float shares as 'float_shares' or 'float', not both")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown scanner config section: {unknown}")
        kwargs = {}
        for f in fields(cls):
            current = getattr(base, f.name)
            if f.name not in data:
                kwargs[f.name] = current
                continue
            updates = data[f.name]
            if isinstance(current, bool):
                if isinstance(updates, bool):
                    kwargs[f.name] = updates
                elif isinstance(updates, str):
                    kwargs[f.name] = _parse_bool(updates)
                else:
                    raise TypeError(f"{f.name} must be a boolean")
                continue
            if updates is None:
                kwargs[f.name] = current
                continue
            if not isinstance(updates, dict):
                raise TypeError(f"{f.name} config must be a mapping")
            kwargs[f.name] = _merge_spec(current, updates)
        return cls(**kwargs)

    def overridden(self, mapping: Mapping[str, Any]) -> ScannerConfig:
        return type(self).from_mapping(mapping, base=self)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ScannerConfig:
        """Read ``PAL_SCAN_*`` variables. Unset variables keep their defaults."""
        env = os.environ if environ is None else environ
        return cls.from_mapping(_mapping_from_env(env))


def _specs_by_section() -> dict[str, CheckSpec]:
    return {f.name: getattr(ScannerConfig(), f.name) for f in fields(ScannerConfig)}


def _validate_common(spec: CheckSpec) -> None:
    if spec.mode not in {"required", "preferred"}:
        raise ValueError(f"mode must be 'required' or 'preferred', got {spec.mode!r}")
    if spec.missing not in {"fail", "skip"}:
        raise ValueError(f"missing must be 'fail' or 'skip', got {spec.missing!r}")
    if spec.score_mode not in {"gate", "bonus", "info"}:
        raise ValueError(
            f"score_mode must be 'gate', 'bonus' or 'info', got {spec.score_mode!r}"
        )
    if spec.weight < 0:
        raise ValueError("weight must be >= 0")


def _validate_price(spec: PriceSpec) -> None:
    if spec.min_price < 0 or spec.max_price < 0:
        raise ValueError("price bounds must be >= 0")
    if spec.min_price > spec.max_price:
        raise ValueError("price min_price cannot exceed max_price")


def _validate_float(spec: FloatSpec) -> None:
    if spec.max_shares <= 0:
        raise ValueError("float max_shares must be > 0")


def _validate_op(op: str, name: str) -> None:
    if op not in {"gt", "ge"}:
        raise ValueError(f"{name} op must be 'gt' or 'ge', got {op!r}")


def _validate_rel(spec: RelVolumeSpec) -> None:
    if spec.baseline not in {"prior_session_average", "trailing_bars"}:
        raise ValueError(
            "rel_volume.baseline must be 'prior_session_average' or 'trailing_bars'"
        )
    if spec.numerator not in {"extended_to_date", "regular_to_date"}:
        raise ValueError("rel_volume.numerator is not recognized")
    if spec.denominator not in {"prior_regular", "prior_extended"}:
        raise ValueError("rel_volume.denominator is not recognized")
    if spec.lookback_sessions < 1 or spec.trailing_window < 1:
        raise ValueError("rel_volume windows must be >= 1")
    if spec.min_baseline_sessions < 1:
        raise ValueError("rel_volume.min_baseline_sessions must be >= 1")
    if spec.min_baseline_sessions > spec.lookback_sessions:
        raise ValueError("rel_volume.min_baseline_sessions cannot exceed lookback_sessions")
    if spec.min_multiple < 0:
        raise ValueError("rel_volume.min_multiple must be >= 0")


def _validate_momentum(spec: MomentumSpec) -> None:
    if spec.min_pct > spec.max_pct:
        raise ValueError("momentum min_pct cannot exceed max_pct")


def _validate_spread(spec: SpreadSpec) -> None:
    if spec.combine not in {"and", "or"}:
        raise ValueError("spread.combine must be 'and' or 'or'")
    if spec.max_abs is not None and spec.max_abs < 0:
        raise ValueError("spread.max_abs must be >= 0")
    if spec.max_pct is not None and spec.max_pct < 0:
        raise ValueError("spread.max_pct must be >= 0")


def _validate_vwap(spec: VwapReclaimSpec | VwapRejectionSpec, name: str) -> None:
    if spec.lookback_bars < 1:
        raise ValueError(f"{name}.lookback_bars must be >= 1")


def _validate_ma(spec: MovingAverageSpec) -> None:
    if spec.kind not in {"ema", "sma"}:
        raise ValueError("moving_average.kind must be 'ema' or 'sma'")
    if not spec.periods:
        raise ValueError("moving_average.periods cannot be empty")
    if any(int(p) < 1 for p in spec.periods):
        raise ValueError("moving_average periods must be >= 1")


def _validate_pdh(spec: PreviousDayHighSpec) -> None:
    if spec.trigger not in {"close", "high"}:
        raise ValueError("previous_day_high.trigger must be 'close' or 'high'")


def _validate_orb(spec: OpeningRangeSpec) -> None:
    if spec.window_minutes < 1:
        raise ValueError("opening_range.window_minutes must be >= 1")
    if spec.direction not in {"up", "down", "either"}:
        raise ValueError("opening_range.direction must be 'up', 'down' or 'either'")


def _spec_to_dict(spec: CheckSpec) -> dict[str, Any]:
    out = {}
    for f in fields(spec):
        value = getattr(spec, f.name)
        if isinstance(value, tuple):
            value = list(value)
        out[f.name] = value
    return out


def _merge_spec(spec: CheckSpec, updates: Mapping[str, Any]) -> CheckSpec:
    current = {f.name: getattr(spec, f.name) for f in fields(spec)}
    unknown = sorted(set(updates) - set(current))
    if unknown:
        raise ValueError(f"unknown fields {unknown} on {type(spec).__name__}")
    merged = dict(current)
    for key, value in updates.items():
        merged[key] = _coerce(current[key], value, key)
    if "periods" in merged and not isinstance(merged["periods"], tuple):
        merged["periods"] = tuple(int(p) for p in merged["periods"])
    return type(spec)(**merged)


def _coerce(current: Any, value: Any, key: str) -> Any:
    if key in {"max_abs", "max_pct"} and value is None:
        return None
    if isinstance(current, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return _parse_bool(value)
        raise TypeError(f"{key} must be a boolean")
    if isinstance(current, int) and not isinstance(current, bool):
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, tuple):
        return tuple(int(v) for v in value)
    if isinstance(current, str):
        return str(value)
    if current is None:
        return value
    return value


# Environment variables that map onto a config section. Common check fields
# are filled in for every section by _mapping_from_env.
_ENV_FIELDS: dict[str, tuple[tuple[str, str, Any], ...]] = {
    "price": (
        ("PAL_SCAN_PRICE_MIN", "min_price", float),
        ("PAL_SCAN_PRICE_MAX", "max_price", float),
    ),
    "float_shares": (
        ("PAL_SCAN_FLOAT_MAX", "max_shares", float),
    ),
    "premarket_volume": (
        ("PAL_SCAN_PREMARKET_MIN", "min_shares", float),
        ("PAL_SCAN_PREMARKET_OP", "op", str),
    ),
    "rel_volume": (
        ("PAL_SCAN_RVOL_MIN", "min_multiple", float),
        ("PAL_SCAN_RVOL_OP", "op", str),
        ("PAL_SCAN_RVOL_BASELINE", "baseline", str),
        ("PAL_SCAN_RVOL_LOOKBACK", "lookback_sessions", int),
        ("PAL_SCAN_RVOL_MIN_SESSIONS", "min_baseline_sessions", int),
        ("PAL_SCAN_RVOL_NUMERATOR", "numerator", str),
        ("PAL_SCAN_RVOL_DENOMINATOR", "denominator", str),
        ("PAL_SCAN_RVOL_TRAILING_WINDOW", "trailing_window", int),
    ),
    "momentum": (
        ("PAL_SCAN_MOMENTUM_MIN", "min_pct", float),
        ("PAL_SCAN_MOMENTUM_MAX", "max_pct", float),
    ),
    "spread": (
        ("PAL_SCAN_SPREAD_ABS", "max_abs", float),
        ("PAL_SCAN_SPREAD_PCT", "max_pct", float),
        ("PAL_SCAN_SPREAD_COMBINE", "combine", str),
    ),
    "freshness": (
        ("PAL_SCAN_FRESHNESS_MINUTES", "max_bar_age_minutes", float),
    ),
    "vwap_reclaim": (
        ("PAL_SCAN_VWAP_RECLAIM_LOOKBACK", "lookback_bars", int),
    ),
    "vwap_rejection": (
        ("PAL_SCAN_VWAP_REJECTION_LOOKBACK", "lookback_bars", int),
    ),
    "moving_average": (
        ("PAL_SCAN_MA_KIND", "kind", str),
        ("PAL_SCAN_MA_PERIODS", "periods", "periods"),
        ("PAL_SCAN_MA_STACK", "require_stack", "bool"),
    ),
    "previous_day_high": (
        ("PAL_SCAN_PDH_TRIGGER", "trigger", str),
        ("PAL_SCAN_PDH_EXTENDED", "include_extended", "bool"),
    ),
    "opening_range": (
        ("PAL_SCAN_ORB_WINDOW", "window_minutes", int),
        ("PAL_SCAN_ORB_DIRECTION", "direction", str),
        ("PAL_SCAN_ORB_HOLD", "hold", "bool"),
    ),
}

_ENV_PREFIX = {
    "price": "PRICE",
    "float_shares": "FLOAT",
    "premarket_volume": "PREMARKET",
    "rel_volume": "RVOL",
    "momentum": "MOMENTUM",
    "spread": "SPREAD",
    "freshness": "FRESHNESS",
    "vwap_reclaim": "VWAP_RECLAIM",
    "vwap_rejection": "VWAP_REJECTION",
    "moving_average": "MA",
    "previous_day_high": "PDH",
    "opening_range": "ORB",
}


PRESETS = ("default", "equity-smallcap", "equity-liquid")


def _mapping_from_env(env: Mapping[str, str]) -> dict[str, Any]:
    mapping: dict[str, Any] = {}
    raw_strict = env.get("PAL_SCAN_STRICT_MISSING")
    if raw_strict is not None and str(raw_strict).strip() != "":
        mapping["strict_missing"] = _parse_bool(str(raw_strict))

    def put(section: str, key: str, value: Any) -> None:
        mapping.setdefault(section, {})[key] = value

    for section, prefix in _ENV_PREFIX.items():
        for suffix, field, kind in (
            ("ENABLED", "enabled", "bool"),
            ("MODE", "mode", str),
            ("WEIGHT", "weight", float),
            ("MISSING", "missing", str),
            ("SCORE_MODE", "score_mode", str),
        ):
            name = f"PAL_SCAN_{prefix}_{suffix}"
            if name in env and str(env[name]).strip() != "":
                raw = str(env[name])
                put(section, field, _parse_bool(raw) if kind == "bool" else kind(raw))
        for name, field, kind in _ENV_FIELDS.get(section, ()):
            if name not in env or str(env[name]).strip() == "":
                continue
            raw = str(env[name])
            if kind == "bool":
                put(section, field, _parse_bool(raw))
            elif kind == "periods":
                put(section, field, [int(part) for part in raw.split(",") if part.strip()])
            else:
                put(section, field, kind(raw))
    return mapping


def scan_env_names() -> tuple[str, ...]:
    """Every ``PAL_SCAN_*`` variable :meth:`ScannerConfig.from_env` reads."""
    names = ["PAL_SCAN_STRICT_MISSING"]
    for section, prefix in _ENV_PREFIX.items():
        for suffix in ("ENABLED", "MODE", "WEIGHT", "MISSING", "SCORE_MODE"):
            names.append(f"PAL_SCAN_{prefix}_{suffix}")
        for name, _field, _kind in _ENV_FIELDS.get(section, ()):
            names.append(name)
    return tuple(names)


def _assert_dataclass() -> None:
    # Imported so a typo that drops the dataclass decorator fails at import.
    if not is_dataclass(ScannerConfig):
        raise RuntimeError("ScannerConfig must stay a dataclass")


_assert_dataclass()
