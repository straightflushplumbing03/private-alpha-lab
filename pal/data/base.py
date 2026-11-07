"""Market data adapter interfaces.

Every adapter returns a :class:`MarketData` object that carries both the
data and its provenance. The provenance record is mandatory: a dataset that
cannot state its source, coverage and limitations is not admissible.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Protocol

import pandas as pd

REQUIRED_COLUMNS = ["ts", "open", "high", "low", "close", "volume"]
OPTIONAL_COLUMNS = ["vwap", "transactions"]


@dataclass
class Provenance:
    """Where a dataset came from and what it cannot be trusted to do."""

    source: str
    symbol: str
    asset_class: str
    interval: str
    provider: str | None = None
    adapter_version: str | None = None
    source_timestamp: str | None = None
    retrieved_at: str | None = None
    coverage_start: str | None = None
    coverage_end: str | None = None
    requested_start: str | None = None
    requested_end: str | None = None
    session: str | None = None
    exchange_tz: str | None = None
    row_count: int = 0
    missing_bars: int = 0
    completeness: float = 0.0
    license: str = ""
    limitations: str = ""
    warnings: str = ""
    corporate_action: str = "unadjusted"
    raw_hash: str | None = None
    normalized_hash: str | None = None
    version: str = "1"
    content_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)



@dataclass
class MarketData:
    frame: pd.DataFrame
    provenance: Provenance
    extras: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        missing = [c for c in REQUIRED_COLUMNS if c not in self.frame.columns]
        if missing:
            raise ValueError(f"market data missing required columns: {missing}")


class DataAdapter(Protocol):
    """Interface every market data source must implement."""

    name: str

    def fetch(self, symbol: str, *, interval: str, start: str, end: str) -> MarketData:
        ...
