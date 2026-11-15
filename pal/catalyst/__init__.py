"""Catalyst detection for Private Alpha Lab.

Free sources only: SEC EDGAR filings (primary, acceptance timestamps), recent
Yahoo headlines via ``yfinance`` (secondary), and the public Nasdaq Trader halt
RSS plus the NYSE trade-halts JSON. Every source is injectable so tests never
touch the network.

See ``pal/catalyst/README.md`` for sources, classification rules, and limits.
The entry point is :func:`pal.catalyst.engine.get_catalysts`.
"""
from __future__ import annotations

from pal.catalyst.engine import build_default_sources, get_catalysts
from pal.catalyst.model import Catalyst, CatalystResult

__all__ = [
    "Catalyst",
    "CatalystResult",
    "build_default_sources",
    "get_catalysts",
]
