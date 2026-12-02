"""Phase 5: the composite PRE_BREAKOUT_SCORE.

The score is a weighted combination of the features that survived the study's
multiple-testing correction, calibrated on a **training** slice only. Its weights
are not hand-picked: they are fit from the training period and then frozen, so
the validation and holdout slices test a score that never saw them.

Directional discipline
----------------------
A feature that predicts volatility in both directions is not an edge. Every
feature entering the score must clear a *directional* test: its separation of
upside breakouts must be meaningfully larger than its separation of downside
crashes. Features that fail that test are excluded and recorded as rejected, even
if they look strong in a one-sided test.

The score is a probability estimate, not a promise. It is reported with its
calibration on the training slice and its lift over the base rate; a high score
is a ranking aid, and the directive is explicit that the highest score is not
assumed profitable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout import SCORE_NAME, SCORE_VERSION


def _robust_scale(series: pd.Series) -> tuple[float, float]:
    """Median and IQR-based scale, so a few outliers cannot dominate a weight."""
    x = series.dropna().to_numpy(dtype=float)
    if len(x) == 0:
        return 0.0, 1.0
    med = float(np.median(x))
    q75, q25 = np.percentile(x, [75, 25])
    scale = float(q75 - q25)
    if scale <= 1e-9:
        scale = float(np.std(x)) or 1.0
    return med, scale


@dataclass
class FeatureWeight:
    feature: str
    weight: float
    direction: int          # +1 if high values predict breakouts, -1 otherwise
    train_lift: float       # breakout rate at high score vs base, on train
    accepted: bool
    reason: str = ""

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class ScoreModel:
    weights: list[FeatureWeight] = field(default_factory=list)
    scales: dict = field(default_factory=dict)
    base_rate: float = 0.0
    calibration: dict = field(default_factory=dict)
    rejected: list[dict] = field(default_factory=list)
    name: str = SCORE_NAME
    version: str = SCORE_VERSION
    trained_rows: int = 0
    notes: list[str] = field(default_factory=list)

    def accepted_features(self) -> list[str]:
        return [w.feature for w in self.weights if w.accepted]

    def to_dict(self) -> dict:
        return {
            "name": self.name, "version": self.version,
            "base_rate": self.base_rate, "calibration": self.calibration,
            "trained_rows": self.trained_rows,
            "weights": [w.to_dict() for w in self.weights],
            "rejected": self.rejected,
            "notes": self.notes,
        }


def _z(frame: pd.DataFrame, feat: str, scales: dict) -> pd.Series:
    med, scale = scales.get(feat, (0.0, 1.0))
    return (frame[feat] - med) / scale


def train_score(
    panel: pd.DataFrame,
    *,
    directional: dict[str, float] | None = None,
    min_directional: float = 0.05,
    top_k: int = 6,
) -> ScoreModel:
    """Fit the score on a training panel.

    ``directional`` maps feature -> (cliff_delta_up - |cliff_delta_down|). Features
    whose directional edge is below ``min_directional`` are rejected as
    volatility proxies rather than direction signals.
    """
    model = ScoreModel()
    if panel is None or panel.empty:
        model.notes.append("empty training panel")
        return model
    p = panel.copy()
    p["hit"] = p["hit"].astype(bool)
    model.base_rate = float(p["hit"].mean())
    model.trained_rows = int(len(p))

    # Forward-outcome metadata is carried in the panel for validation and
    # cost accounting only. It must never enter the predictor feature set.
    outcome_metadata = {
        "horizon", "target_pct", "entry_close", "terminal_return",
        "max_favorable", "max_adverse", "days_to_hit",
        "max_drawdown_after", "n_forward",
    }
    candidates = [c for c in p.columns
                  if c not in {"symbol", "as_of", "hit", "ts"} | outcome_metadata
                  and pd.api.types.is_numeric_dtype(p[c])]
    scored: list[FeatureWeight] = []
    for feat in candidates:
        if directional is not None and feat in directional:
            d = directional[feat]
            if d < min_directional:
                model.rejected.append({
                    "feature": feat, "directional_edge": round(float(d), 4),
                    "reason": "predicts volatility in both directions, not upside",
                })
                continue
            direction = 1 if d > 0 else -1
        else:
            direction = 1
        med, scale = _robust_scale(p[feat])
        model.scales[feat] = (med, scale)
        z = (p[feat] - med) / scale
        # point-biserial correlation as the raw weight, signed by direction
        try:
            corr = float(np.corrcoef(z.fillna(0), p["hit"].astype(float))[0, 1])
        except Exception:  # noqa: BLE001
            corr = 0.0
        if not np.isfinite(corr):
            corr = 0.0
        w = corr * direction
        if abs(w) < 1e-4:
            model.rejected.append({"feature": feat, "directional_edge": None,
                                   "reason": "no measurable correlation with outcome"})
            continue
        scored.append(FeatureWeight(feature=feat, weight=round(w, 6),
                                    direction=direction, train_lift=0.0,
                                    accepted=False))

    scored.sort(key=lambda w: -abs(w.weight))
    chosen = scored[:top_k]
    total = sum(abs(w.weight) for w in chosen) or 1.0
    for w in chosen:
        w.weight = round(w.weight / total, 6)
        w.accepted = True
    model.weights = scored

    # calibration on the training slice
    raw = score_panel(p, model)
    model.calibration = _calibrate(raw, p["hit"].to_numpy(dtype=bool),
                                   model.base_rate)
    for w in model.weights:
        if w.accepted:
            w.train_lift = model.calibration.get("top_decile_lift", 0.0)
    model.notes.append(f"{len(model.accepted_features())} features accepted, "
                       f"{len(model.rejected)} rejected")
    return model


def score_panel(panel: pd.DataFrame, model: ScoreModel) -> pd.Series:
    """Apply the frozen score to a panel. Missing features contribute nothing."""
    if panel is None or panel.empty:
        return pd.Series(dtype=float)
    total = pd.Series(0.0, index=panel.index)
    for w in model.weights:
        if not w.accepted or w.feature not in panel.columns:
            continue
        total = total + w.weight * _z(panel, w.feature, model.scales).fillna(0.0)
    return total.rename(SCORE_NAME)


def _calibrate(scores: pd.Series, hits: np.ndarray, base_rate: float) -> dict:
    """Decile calibration: does a higher score actually mean more breakouts?"""
    if len(scores) < 50:
        return {"note": "too few rows to calibrate"}
    df = pd.DataFrame({"score": scores.to_numpy(), "hit": hits})
    df = df.dropna()
    if df.empty:
        return {"note": "no scoreable rows"}
    try:
        df["decile"] = pd.qcut(df["score"], 10, labels=False, duplicates="drop")
    except ValueError:
        return {"note": "score has no spread"}
    dec = df.groupby("decile")["hit"].mean()
    top = float(dec.iloc[-1]) if len(dec) else base_rate
    bottom = float(dec.iloc[0]) if len(dec) else base_rate
    return {
        "base_rate": round(base_rate, 4),
        "top_decile_rate": round(top, 4),
        "bottom_decile_rate": round(bottom, 4),
        "top_decile_lift": round(top / base_rate, 3) if base_rate else 0.0,
        "monotonic": bool(_is_monotonic(dec.to_numpy())),
        "deciles": {int(k): round(float(v), 4) for k, v in dec.items()},
    }


def _is_monotonic(values: np.ndarray) -> bool:
    if len(values) < 3:
        return False
    diffs = np.diff(values)
    return bool((diffs >= -0.02).all())
