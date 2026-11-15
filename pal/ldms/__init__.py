"""LDMS — Liquidity-to-Displacement Master Strategy.

A research strategy family built on measurable liquidity, displacement, market
structure, imbalance and higher-timeframe context. Importing this package
registers the LDMS features and strategies with the platform.

Nothing in this package places an order. It produces signals, scores and
simulated risk decisions for historical research and paper trading only.
"""
from __future__ import annotations

# Importing features registers every ``ldms_*`` feature with the feature library.
from pal.ldms import features as _features  # noqa: F401

__all__ = [
    "concepts", "features", "strategies", "scoring", "risk", "selection",
    "mtf", "glossary", "service",
]
