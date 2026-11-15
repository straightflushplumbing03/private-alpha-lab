"""LDMS adaptive strategy selection.

Classifies the current environment from causal inputs and decides which of the
three LDMS families (reversal, continuation, compression/expansion) fits, or
returns NO TRADE. The decision always carries its reasons.

Environment labels follow the research plan: bullish trend, bearish trend,
sideways/consolidating, high volatility, low volatility, momentum expansion and
unclear. The classification uses only information available at the decision bar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.ldms import concepts as C

ENVIRONMENTS = ("bullish_trend", "bearish_trend", "sideways", "high_volatility",
                "low_volatility", "momentum_expansion", "unclear")

# Which LDMS family each environment favours. This is a starting hypothesis.
PREFERENCE = {
    "bullish_trend": ("ldms_continuation", "ldms_sweep_reversal"),
    "bearish_trend": ("ldms_continuation", "ldms_sweep_reversal"),
    "sideways": ("ldms_sweep_reversal", "ldms_compression_expansion"),
    "high_volatility": ("ldms_sweep_reversal", "ldms_compression_expansion"),
    "low_volatility": ("ldms_compression_expansion",),
    "momentum_expansion": ("ldms_continuation", "ldms_compression_expansion"),
    "unclear": (),
}


def classify_environment(frame: pd.DataFrame, *, index: int = -1,
                         window: int = 50) -> dict:
    """Classify the environment at ``index`` using only prior bars."""
    i = index if index >= 0 else len(frame) - 1
    if i < window:
        return {"environment": "unclear", "index": i,
                "reason": "not enough history", "evidence": {}}
    sub = frame.iloc[: i + 1]
    close = sub["close"].astype(float)
    ret = close.pct_change()
    vol = float(ret.rolling(window).std().iloc[-1])
    vol_med = float(ret.rolling(window).std().expanding().median().iloc[-1])
    sma = float(close.rolling(window).mean().iloc[-1])
    std = float(close.rolling(window).std().iloc[-1])
    z = (float(close.iloc[-1]) - sma) / std if std > 0 else 0.0
    atr_now = float(C.atr(sub).iloc[-1])
    atr_med = float(C.atr(sub).rolling(window).median().iloc[-1])
    range_now = float((sub["high"].iloc[-1] - sub["low"].iloc[-1]))
    expanding = atr_med > 0 and range_now > 1.5 * atr_now

    evidence = {"zscore": round(z, 3), "vol": round(vol, 6),
                "vol_median": round(vol_med, 6), "atr": round(atr_now, 6),
                "range_expanding": bool(expanding)}

    if expanding and abs(z) > 1.0:
        env = "momentum_expansion"
    elif z > 1.0:
        env = "bullish_trend"
    elif z < -1.0:
        env = "bearish_trend"
    elif vol > vol_med * 1.5:
        env = "high_volatility"
    elif vol < vol_med * 0.5:
        env = "low_volatility"
    elif abs(z) <= 1.0:
        env = "sideways"
    else:
        env = "unclear"
    return {"environment": env, "index": i, "evidence": evidence,
            "reason": f"z={z:.2f}, vol/median={vol / vol_med if vol_med else float('nan'):.2f}"}


def select_strategy(environment: str, *, scores: dict | None = None) -> dict:
    """Pick an LDMS family for the environment, or NO TRADE, with reasons.

    ``scores`` optionally maps family -> latest setup score; a family is only
    chosen when its score clears the watchlist threshold. With no scores the
    preference order is returned as a hypothesis, not a recommendation.
    """
    prefs = PREFERENCE.get(environment, ())
    if not prefs:
        return {"decision": "NO_TRADE", "environment": environment,
                "reasons": [f"environment '{environment}' has no favourable LDMS family"],
                "note": "NO TRADE is a legitimate output."}
    if scores:
        for fam in prefs:
            s = scores.get(fam)
            if s is not None and s >= 75:
                return {"decision": fam, "environment": environment,
                        "reasons": [f"environment favours {fam}",
                                    f"setup score {s:.1f} >= 75"],
                        "note": "Selection is a hypothesis for testing, not an order."}
        return {"decision": "NO_TRADE", "environment": environment,
                "reasons": [f"no favourable family cleared the score threshold "
                            f"({', '.join(prefs)})"],
                "note": "NO TRADE is a legitimate output."}
    return {"decision": prefs[0], "environment": environment,
            "reasons": [f"environment favours {prefs[0]} (preference order {prefs})"],
            "note": "No scores supplied; this is the preference hypothesis only."}


def select_for_frame(frame: pd.DataFrame, *, index: int = -1,
                     scores: dict | None = None) -> dict:
    """Classify the environment and select a family in one call."""
    env = classify_environment(frame, index=index)
    decision = select_strategy(env["environment"], scores=scores)
    return {**decision, "classification": env}
