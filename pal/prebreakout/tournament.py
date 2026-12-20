"""Phase 5/6: strategy tournament.

Several candidate strategies are compared on the same frozen splits so the
comparison is fair. Each candidate is a rule that turns the footprint into a
long list, and each is scored on the same validation gauntlet. The tournament
reports every candidate, including the ones it rejects, and does not crown a
winner if none clears the bar.

Candidates
----------
* ``single_<feature>`` — one feature above its training 90th percentile.
* ``combo_quiet_lowdist`` — quiet accumulation high with volume-distribution
  shift low (the conditional the exploratory pass found interesting).
* ``score`` — the fitted composite PRE_BREAKOUT_SCORE.
* ``benchmark_relvol20`` — plain relative volume, a conventional proxy, as the
  bar any real edge must clear.

The tournament deliberately includes weak and wrong candidates. A test suite
where everything passes is not a test.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout.score import ScoreModel, score_panel, train_score
from pal.prebreakout.validation import (
    ValidationReport,
    _slice_panel,
    _top_quantile_eval,
    chronological_slices,
    validate,
)


@dataclass
class Candidate:
    key: str
    description: str
    scores: pd.Series | None = None
    report: ValidationReport | None = None
    train_lift: float = 0.0
    verdict: str = "untested"

    def to_dict(self) -> dict:
        return {
            "key": self.key, "description": self.description,
            "verdict": self.verdict, "train_lift": self.train_lift,
            "report": self.report.to_dict() if self.report else None,
        }


@dataclass
class Tournament:
    candidates: list[Candidate] = field(default_factory=list)
    winner: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"winner": self.winner, "notes": self.notes,
                "candidates": [c.to_dict() for c in self.candidates]}


def _feature_score(panel: pd.DataFrame, feat: str) -> pd.Series:
    if feat not in panel.columns:
        return pd.Series(np.nan, index=panel.index)
    return panel[feat].astype(float)


def _combo_quiet_lowdist(panel: pd.DataFrame, scales: dict | None = None) -> pd.Series:
    qa = panel.get("quiet_accumulation")
    vd = panel.get("volume_distribution_shift")
    if qa is None or vd is None:
        return pd.Series(np.nan, index=panel.index)
    return qa.rank(pct=True) + (1.0 - vd.rank(pct=True))


def run_tournament(panel: pd.DataFrame, *, directional: dict[str, float] | None = None,
                   min_lift: float = 1.25, n_trials: int = 20) -> Tournament:
    """Compare all candidate strategies on chronological splits."""
    tour = Tournament()
    if panel is None or panel.empty:
        tour.notes.append("empty panel")
        return tour
    panel = panel.copy()
    panel["hit"] = panel["hit"].astype(bool)

    bounds = chronological_slices(panel["as_of"])
    if not bounds:
        tour.notes.append("too few dates to split")
        return tour
    train = _slice_panel(panel, bounds["train"])

    # Fit the composite score on train only.
    model = train_score(train, directional=directional)

    candidates: list[tuple[str, str, pd.Series]] = []
    for feat in ("quiet_accumulation", "recovery_after_weakness",
                 "rel_volume_5d", "volatility_squeeze", "dollar_volume_accel"):
        if feat in panel.columns:
            candidates.append((f"single_{feat}",
                               f"single feature: {feat}",
                               _feature_score(panel, feat)))
    candidates.append(("combo_quiet_lowdist",
                       "quiet accumulation high with volume-distribution shift low",
                       _combo_quiet_lowdist(panel)))
    candidates.append(("score", "fitted composite PRE_BREAKOUT_SCORE",
                       score_panel(panel, model)))
    if "rel_volume_20d" in panel.columns:
        candidates.append(("benchmark_relvol20",
                           "conventional benchmark: 20-day relative volume",
                           _feature_score(panel, "rel_volume_20d")))

    for key, desc, scores in candidates:
        cand = Candidate(key=key, description=desc, scores=scores)
        if scores is None or scores.isna().all():
            cand.verdict = "rejected"
            tour.candidates.append(cand)
            continue
        if key == "score":
            rep = validate(panel, model, min_lift=min_lift, n_trials=n_trials)
        else:
            rep = validate(panel, scores=scores, min_lift=min_lift, n_trials=n_trials)
        cand.report = rep
        cand.verdict = rep.verdict
        cand.train_lift = _top_quantile_eval(
            train, scores.loc[train.index], "train").lift
        tour.candidates.append(cand)

    validated = [c for c in tour.candidates if c.verdict == "validated"]
    if validated:
        validated.sort(key=lambda c: -(c.report.slices[-1].lift
                                       if c.report and c.report.slices else 0))
        tour.winner = validated[0].key
        tour.notes.append(f"{len(validated)} candidate(s) validated; "
                          f"winner {tour.winner}")
    else:
        tour.notes.append("no candidate survived validation; no winner declared")
    return tour
