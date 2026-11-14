"""Scanner / screener.

The scanner answers a different question from the ranking module: ranking
compares *strategies* against each other, whereas the scanner asks, for the
bars currently loaded, *which symbols match a set of screening criteria now*.
It is the front end of the research loop — it proposes candidates that a
campaign then tests — and it is deliberately explicit about criteria it could
not evaluate.

Honesty rule (the same one the coverage report follows): a criterion whose
input feature is unavailable must never silently pass. Every criterion is
evaluated into one of three states:

* ``pass``    — the feature was present and the comparison held;
* ``fail``    — the feature was present and the comparison did not hold;
* ``unknown`` — the feature was missing or null at the screened bar, so the
  criterion could not be evaluated.

A symbol is ``matched`` only when every *required* criterion passed. If any
required criterion is unknown the symbol is ``degraded`` (a candidate the
platform cannot vouch for) rather than matched, so a small-cap screen that
needs float can never be satisfied by a dataset that has no float column.

Criteria are declarative (feature, operator, value) and reuse the exact
operator semantics of ``pal.strategies.spec.Condition`` so a screen and a
strategy cannot drift apart.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from pal.features import compute, registry
from pal.strategies.spec import Condition

STATE_PASS = "pass"
STATE_FAIL = "fail"
STATE_UNKNOWN = "unknown"

STATUS_MATCHED = "matched"
STATUS_DEGRADED = "degraded"
STATUS_REJECTED = "rejected"

# Raw bar columns a criterion may reference directly (e.g. ``close`` for a price
# band). Any other non-registered name is treated as an unregistered feature.
_RAW_COLUMNS = {"ts", "open", "high", "low", "close", "volume", "vwap",
                "transactions", "benchmark_close", "sector_close", "float",
                "premarket_volume"}


@dataclass(frozen=True)
class Criterion:
    """One screening rule over a named feature.

    ``required`` marks a criterion that is essential to the hypothesis. A symbol
    whose *required* criterion is unknown is ``degraded`` (not matched). An
    optional criterion that is unknown is simply not judged.
    """

    feature: str
    op: str
    value: Any
    value2: Any = None
    label: str = ""
    required: bool = True

    def _condition(self) -> Condition:
        return Condition(self.feature, self.op, self.value, self.value2)

    def evaluate(self, features: pd.DataFrame, index: int = -1) -> tuple[str, Any]:
        """Evaluate at ``index`` (default: the last bar).

        Returns ``(state, observed_value)``. ``state`` is one of the three
        module constants; ``observed_value`` is the feature's value at the bar
        or ``None`` when unknown.
        """
        if self.feature not in features.columns:
            return STATE_UNKNOWN, None
        col = features[self.feature]
        if len(col) == 0:
            return STATE_UNKNOWN, None
        raw = col.iloc[index]
        if pd.isna(raw):
            return STATE_UNKNOWN, None
        row = features.iloc[[index]]
        mask = self._condition().mask(row)
        ok = bool(mask.iloc[0]) if len(mask) else False
        return (STATE_PASS if ok else STATE_FAIL), float(raw)

    def to_dict(self) -> dict:
        return {"feature": self.feature, "op": self.op, "value": self.value,
                "value2": self.value2, "label": self.label,
                "required": self.required}

    @classmethod
    def from_dict(cls, d: dict) -> "Criterion":
        return cls(feature=d["feature"], op=d["op"], value=d.get("value"),
                   value2=d.get("value2"), label=d.get("label", ""),
                   required=bool(d.get("required", True)))


@dataclass
class ScreenResult:
    """Outcome of screening one symbol at one bar."""

    symbol: str
    status: str
    as_of: str | None = None
    dataset_id: int | None = None
    close: float | None = None
    checks: list[dict] = field(default_factory=list)
    missing_features: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def matched(self) -> bool:
        return self.status == STATUS_MATCHED

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "status": self.status, "as_of": self.as_of,
                "dataset_id": self.dataset_id, "close": self.close,
                "checks": self.checks, "missing_features": self.missing_features,
                "reasons": self.reasons}


def _build_feature_frame(frame: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Compute registered features and carry through raw columns criteria need.

    Criteria may reference a registered feature (``rel_volume``) or a raw bar
    column (``close``). Both are valid; a name that is neither is left absent so
    the criterion reports ``unknown`` rather than failing silently.
    """
    registered = [n for n in names if n in registry()]
    feats = compute(frame, registered) if registered else pd.DataFrame(index=frame.index)
    for n in names:
        if n not in feats.columns and n in frame.columns:
            feats[n] = frame[n]
    return feats


def screen_frame(*, symbol: str, frame: pd.DataFrame, criteria: list[Criterion],
                 dataset_id: int | None = None, index: int = -1) -> ScreenResult:
    """Screen a single symbol's bars against ``criteria`` at one bar.

    Features are computed over the whole frame (they are causal, so the screened
    bar only depends on information at or before it). An empty frame yields a
    ``degraded`` result with every criterion unknown — never a silent pass.
    """
    names = sorted({c.feature for c in criteria})
    if frame is None or frame.empty:
        checks = [{"feature": c.feature, "label": c.label or c.feature,
                   "required": c.required, "state": STATE_UNKNOWN,
                   "value": None} for c in criteria]
        return ScreenResult(
            symbol=symbol, status=STATUS_DEGRADED, dataset_id=dataset_id,
            missing_features=sorted(names),
            checks=checks, reasons=["no bars loaded for this symbol"])

    features = _build_feature_frame(frame, names)
    as_of = str(frame["ts"].iloc[index])
    close = float(frame["close"].iloc[index])

    checks: list[dict] = []
    missing: list[str] = []
    failed_required: list[str] = []
    unknown_required: list[str] = []

    for crit in criteria:
        state, observed = crit.evaluate(features, index=index)
        checks.append({"feature": crit.feature, "label": crit.label or crit.feature,
                       "required": crit.required, "state": state,
                       "value": observed})
        if state == STATE_UNKNOWN:
            missing.append(crit.feature)
            if crit.required:
                unknown_required.append(crit.label or crit.feature)
        elif state == STATE_FAIL and crit.required:
            failed_required.append(crit.label or crit.feature)

    if unknown_required:
        status = STATUS_DEGRADED
        reasons = [f"required criteria could not be evaluated: {', '.join(unknown_required)}"]
    elif failed_required:
        status = STATUS_REJECTED
        reasons = [f"failed required criteria: {', '.join(failed_required)}"]
    else:
        status = STATUS_MATCHED
        reasons = ["all required criteria passed"]

    return ScreenResult(symbol=symbol, status=status, as_of=as_of,
                        dataset_id=dataset_id, close=close, checks=checks,
                        missing_features=sorted(set(missing)), reasons=reasons)


def scan(items: list[tuple[dict, pd.DataFrame]], criteria: list[Criterion],
         index: int = -1) -> dict:
    """Screen many symbols.

    ``items`` is a list of ``(dataset_dict, frame)`` pairs (the dataset dict
    supplies the symbol). Returns a report whose ``status`` is ``degraded`` when
    any criterion was unknown for any symbol or when a criterion names an
    unregistered feature, so an unevaluable screen can never be mistaken for a
    complete one.
    """
    unknown_features = sorted({c.feature for c in criteria
                               if c.feature not in registry()
                               and c.feature not in _RAW_COLUMNS})
    results = [
        screen_frame(symbol=(ds.get("symbol") or "").upper(), frame=frame,
                     criteria=criteria, dataset_id=ds.get("id"), index=index)
        for ds, frame in items
    ]

    matched = [r for r in results if r.status == STATUS_MATCHED]
    degraded = [r for r in results if r.status == STATUS_DEGRADED]
    rejected = [r for r in results if r.status == STATUS_REJECTED]

    missing_anywhere = sorted({f for r in results for f in r.missing_features})
    notes: list[str] = []
    if unknown_features:
        notes.append("criteria reference unregistered features: "
                     + ", ".join(unknown_features))
    if missing_anywhere:
        notes.append("some criteria were unknown for some symbols because the "
                     "feature was absent or null: " + ", ".join(missing_anywhere))
    if degraded:
        notes.append(f"{len(degraded)} symbol(s) could not be fully evaluated "
                     "(reported as degraded, not matched)")

    status = "ok" if (not unknown_features and not missing_anywhere) else "degraded"

    return {
        "status": status,
        "criteria": [c.to_dict() for c in criteria],
        "unregistered_features": unknown_features,
        "missing_features": missing_anywhere,
        "counts": {"screened": len(results), "matched": len(matched),
                   "degraded": len(degraded), "rejected": len(rejected)},
        "matched": [r.to_dict() for r in matched],
        "degraded": [r.to_dict() for r in degraded],
        "rejected": [r.to_dict() for r in rejected],
        "notes": notes,
    }


# -- presets -------------------------------------------------------------
# The research universes named in the platform brief. Criteria that depend on
# data the free sources do not provide (float, premarket) are kept required so
# a dataset lacking those columns reports degraded rather than matching.

def equity_smallcap_criteria() -> list[Criterion]:
    return [
        Criterion("close", "between", 0.50, 5.00, label="price $0.50-$5"),
        Criterion("float_proxy", "<", 25_000_000, label="float < 25M"),
        Criterion("rel_volume", ">=", 2.0, label="relative volume >= 2x"),
        Criterion("premarket_volume", ">=", 1_000_000, label="premarket volume >= 1M"),
    ]


def equity_liquid_criteria() -> list[Criterion]:
    return [
        Criterion("close", ">", 5.00, label="price > $5"),
        Criterion("rel_volume", ">=", 2.0, label="relative volume >= 2x"),
        Criterion("liquidity_20", ">", 5_000_000, label="20-bar dollar volume > $5M"),
    ]


def futures_index_criteria() -> list[Criterion]:
    return [
        Criterion("volatility_expansion", "==", 1, label="volatility expansion"),
        Criterion("liquidity_20", ">", 0, label="has traded liquidity"),
    ]


PRESETS = {
    "equity-smallcap": equity_smallcap_criteria,
    "equity-liquid": equity_liquid_criteria,
    "futures-index": futures_index_criteria,
}


def criteria_for_preset(name: str) -> list[Criterion]:
    if name not in PRESETS:
        raise KeyError(f"unknown scan preset: {name}")
    return PRESETS[name]()


__all__ = [
    "Criterion", "ScreenResult", "screen_frame", "scan", "PRESETS",
    "criteria_for_preset", "equity_smallcap_criteria", "equity_liquid_criteria",
    "futures_index_criteria", "STATE_PASS", "STATE_FAIL", "STATE_UNKNOWN",
    "STATUS_MATCHED", "STATUS_DEGRADED", "STATUS_REJECTED",
]
