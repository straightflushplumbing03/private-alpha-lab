"""Adversarial review of one stored experiment.

The critic can reject a result that looks profitable. It does not edit
``validated()`` and it does not lower a threshold. A rejection blocks promotion.
It does not by itself stop a validated candidate from entering the forward
paper window; that enrollment rule is separate and uses ``validated()`` only.
"""
from __future__ import annotations

from pal.quantum.lifecycle import passes_research_validation


def review_experiment(experiment: dict, *, session_count: int | None = None,
                      search_pbo: float | None = None,
                      global_dsr: float | None = None,
                      role: str = "engine") -> dict:
    reasons: list[str] = []
    validated = passes_research_validation(experiment)
    if not validated:
        reasons.append("does not pass the existing validated() rule")
    holdout = ((experiment.get("validation") or {}).get("holdout") or {})
    ho_exp = holdout.get("expectancy")
    if ho_exp is None or ho_exp <= 0:
        reasons.append("locked-holdout expectancy is not strictly positive")
    robust = ((experiment.get("validation") or {}).get("robustness") or {}).get("verdict")
    if robust not in {"robust", "moderate"}:
        reasons.append("robustness verdict is not robust or moderate")
    if global_dsr is None or global_dsr < 0.5:
        reasons.append("deflated Sharpe across the full search is below 0.5")
    if search_pbo is None or search_pbo > 0.20:
        reasons.append("search PBO is missing or above 0.20")
    if role not in {"baseline", "control"} and session_count is not None and session_count < 100:
        reasons.append("fewer than 100 sessions; this cannot support a multi-year claim")
    return {
        "strategy_key": experiment.get("strategy_key"),
        "run_id": experiment.get("run_id"),
        "verdict": "reject" if reasons else "survive",
        "rejects_promotion": bool(reasons),
        "research_validated": validated,
        "reasons": reasons,
        "robustness": robust,
        "holdout_expectancy": ho_exp,
        "global_dsr": global_dsr,
        "search_pbo": search_pbo,
    }
