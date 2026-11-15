"""LDMS A+ setup scoring engine.

A configurable 100-point model that scores a candidate setup from measurable
components. It is deliberately explicit about three things the brief demands:

* every point awarded is explained,
* points are never awarded for information that is missing (a missing input
  scores 0 and is recorded as missing, not silently treated as a pass),
* the weights are hypotheses, not proven values, and the total never triggers an
  order on its own.

The default weights and cutoffs are the table in ``docs/LDMS.md``. They can be
overridden so the score can be tested against a simpler unweighted rule set and
checked for over-fitting. ``pal.ranking.setups`` reads these constants; it does
not keep a second copy.

``relative_volume`` and ``relative_strength`` are correlated. This function
still reports both awards so an ablation can see each one. The per-symbol
ranker drops the smaller of the two when both are positive, so a setup total
does not count the pair twice.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Documented weights (sum = 100). Hypotheses, not proven optimal values.
# docs/LDMS.md is the spec. The previous constants in this file were
# 15/15/20/15/10/10/10/5 with an A+ cutoff of 85 and no A class.
DEFAULT_WEIGHTS = {
    "htf_alignment": 15,
    "liquidity_sweep": 15,
    "displacement_structure": 15,
    "fvg_ob_confluence": 15,
    "vwap_confirmation": 10,
    "relative_volume": 15,
    "relative_strength": 5,
    "verified_catalyst": 10,
}

# Documented classification thresholds.
A_PLUS = 90
A_CLASS = 80
WATCHLIST = 75

# The setup ranker counts only the higher award inside each group.
CORRELATED_GROUPS = (("relative_volume", "relative_strength"),)

if abs(sum(DEFAULT_WEIGHTS.values()) - 100) > 1e-9:
    raise RuntimeError("DEFAULT_WEIGHTS must sum to 100")
if not (A_PLUS >= A_CLASS >= WATCHLIST):
    raise RuntimeError("LDMS thresholds must satisfy A+ >= A >= watchlist")


@dataclass
class ComponentScore:
    name: str
    points: float
    max_points: float
    available: bool
    reason: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class SetupScore:
    components: list[ComponentScore] = field(default_factory=list)
    total: float = 0.0
    classification: str = "reject"
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "total": round(self.total, 2),
            "classification": self.classification,
            "components": [c.to_dict() for c in self.components],
            "missing": list(self.missing),
            "max_possible": sum(c.max_points for c in self.components),
            "explanation": self.explain(),
            "note": ("Scores are evidence summaries, not orders. A score never "
                     "triggers a trade and cannot bypass risk controls."),
        }

    def explain(self) -> str:
        parts = []
        for c in self.components:
            state = "missing" if not c.available else f"{c.points:g}/{c.max_points:g}"
            parts.append(f"{c.name}={state} ({c.reason})")
        return "; ".join(parts)


def _component(name: str, condition: bool | None, weight: float, reason: str,
               *, partial: float = 1.0) -> ComponentScore:
    """Award points when ``condition`` is True; 0 when False; 0+missing if None."""
    if condition is None:
        return ComponentScore(name, 0.0, weight, False, f"unavailable: {reason}")
    pts = weight * partial if condition else 0.0
    return ComponentScore(name, round(pts, 4), weight, True,
                          reason if condition else f"not met: {reason}")


def score_setup(*, htf_aligned: bool | None = None,
                sweep_quality: float | None = None,
                displacement_structure: bool | None = None,
                fvg_ob_confluence: bool | None = None,
                vwap_confirmed: bool | None = None,
                relative_volume: float | None = None,
                rvol_threshold: float = 1.2,
                relative_strength: float | None = None,
                rs_threshold: float = 0.0,
                catalyst_verified: bool | None = None,
                weights: dict | None = None) -> SetupScore:
    """Score a candidate setup. ``None`` means the input is unavailable.

    ``sweep_quality`` is a 0-1 measure (e.g. depth relative to ATR); it scales
    the sweep component rather than being a pass/fail.
    """
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    comps: list[ComponentScore] = []

    comps.append(_component("htf_alignment", htf_aligned, w["htf_alignment"],
                            "higher-timeframe trend agrees with direction"))
    if sweep_quality is None:
        comps.append(ComponentScore("liquidity_sweep", 0.0, w["liquidity_sweep"],
                                    False, "unavailable: sweep depth not measured"))
    else:
        q = max(0.0, min(1.0, float(sweep_quality)))
        comps.append(ComponentScore(
            "liquidity_sweep", round(w["liquidity_sweep"] * q, 4),
            w["liquidity_sweep"], True,
            f"sweep depth quality {q:.2f} of the available range"))
    comps.append(_component("displacement_structure", displacement_structure,
                            w["displacement_structure"],
                            "displacement followed by a structure break"))
    comps.append(_component("fvg_ob_confluence", fvg_ob_confluence,
                            w["fvg_ob_confluence"],
                            "a fair-value gap and an order block overlap"))
    comps.append(_component("vwap_confirmed", vwap_confirmed, w["vwap_confirmation"],
                            "price on the correct side of session VWAP"))
    if relative_volume is None:
        comps.append(ComponentScore("relative_volume", 0.0, w["relative_volume"],
                                    False, "unavailable: relative volume not present"))
    else:
        comps.append(_component("relative_volume",
                                float(relative_volume) >= rvol_threshold,
                                w["relative_volume"],
                                f"relative volume >= {rvol_threshold:g}"))
    if relative_strength is None:
        comps.append(ComponentScore("relative_strength", 0.0, w["relative_strength"],
                                    False, "unavailable: no benchmark series"))
    else:
        comps.append(_component("relative_strength",
                                float(relative_strength) >= rs_threshold,
                                w["relative_strength"],
                                "outperforming the benchmark"))
    comps.append(_component("verified_catalyst", catalyst_verified,
                            w["verified_catalyst"],
                            "a verified, non-promotional catalyst"))

    missing = [c.name for c in comps if not c.available]
    total = round(sum(c.points for c in comps), 4)
    # Both correlated components stay visible here. pal.ranking.setups is the
    # path that refuses to add them together.
    cls = classify_total(total, catalyst_awarded=catalyst_verified is True)
    return SetupScore(components=comps, total=total, classification=cls, missing=missing)


def classify_total(total: float, *, catalyst_awarded: bool) -> str:
    """Map a point total to A+, A, watchlist, or reject.

    A total at or above ``A_PLUS`` is not A+ unless the verified-catalyst
    award is real. Without that award the setup is capped at A. Missing
    catalyst points are already absent from ``total``; the cap also covers a
    total that still reaches the cutoff (the other weights sum to 90).
    """
    if total >= A_PLUS:
        cls = "A+"
    elif total >= A_CLASS:
        cls = "A"
    elif total >= WATCHLIST:
        cls = "watchlist"
    else:
        cls = "reject"
    if cls == "A+" and not catalyst_awarded:
        return "A"
    return cls


def unweighted_rule_set(**kwargs) -> SetupScore:
    """A simple equal-weight comparison rule set.

    The brief asks whether the weighted score beats a simpler rule set. This
    treats every available component as equal weight, so the two can be compared
    on identical inputs.
    """
    n = len(DEFAULT_WEIGHTS)
    equal = {k: 100.0 / n for k in DEFAULT_WEIGHTS}
    return score_setup(weights=equal, **kwargs)
