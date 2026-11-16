"""Program catalogue.

Edge Discovery is the core. The hand-written QQQ hypotheses remain available
as a library. They are not fused into a book unless a discovery search passes
them on their own.
"""
from __future__ import annotations

from pal.quantum.strategies import all_hypotheses

PROGRAMS = {
    "edge_discovery": {
        "name": "PAL Edge Discovery",
        "role": "core",
        "fuses_into_quantum": True,
        "summary": (
            "Generates feature, threshold, and pair conditions and tests each "
            "one, long and short, at 5, 15, and 30 minute horizons and a "
            "one-session horizon. Every attempt is stored. Benjamini-Hochberg, "
            "deflated Sharpe, a shuffled-label baseline, a chronological split, "
            "and walk-forward are applied to the trials that were actually tested."
        ),
    },
    "qqq_library": {
        "name": "QQQ hand-registered library",
        "role": "library",
        "fuses_into_quantum": False,
        "summary": (
            "Pre-written QQQ, VIX, gap, session, divergence, and rotation "
            "hypotheses. They are not combined by the Quantum layer unless an "
            "independent discovery search validates the same claim."
        ),
    },
    "forward_paper": {
        "name": "Forward paper evaluation",
        "role": "evaluation",
        "fuses_into_quantum": False,
        "summary": (
            "A candidate that passes the discovery screen can enter a 60 to 90 "
            "trading-day forward paper window. Finishing the window is a "
            "milestone. It does not validate and it does not promote."
        ),
    },
}


def hypotheses() -> list[dict]:
    return [h.to_dict() for h in all_hypotheses()]


def program(key: str) -> dict | None:
    row = PROGRAMS.get(key)
    return dict(row) if row else None
