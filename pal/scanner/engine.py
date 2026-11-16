"""Scan a symbol universe and rank the results.

The engine reads bars through :class:`~pal.data.service.MarketDataService` or
from frames the caller already holds. It does not fetch, and it does not
submit orders. Live trading stays off because this module has no path to a
broker: the research-only guard runs at the start of a scan and can only abort.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Mapping, Sequence

import pandas as pd

from pal.config import assert_research_only
from pal.data.service import MarketDataService
from pal.data.universe import Universe
from pal.scanner.checks import (
    CheckResult,
    eligibility_blockers,
    evaluate_checks,
    missing_inputs,
    score_checks,
)
from pal.scanner.config import ScannerConfig
from pal.scanner.session import parse_timestamp
from pal.scanner.snapshot import SymbolSnapshot, build_snapshot

SCANNER_VERSION = "1"

# Returned with every scan so a result cannot be read as an order or as a
# claim the free data feeds do not support.
LIMITATIONS = (
    "Research scan only. This module does not place orders or connect to a broker.",
    "Float, when a dataset has it, is the stored value. Yahoo float is the "
    "current figure applied to every bar, not a point-in-time share count.",
    "Bid/ask quotes are not provided by the synthetic, CSV, Stooq or Yahoo "
    "adapters. The spread check runs only when the frame itself carries "
    "bid/ask or a spread column.",
    "Default relative volume is session-to-date volume divided by the mean "
    "regular-session volume of prior sessions. It is not the bar-level "
    "rel_volume feature and it is not adjusted for time of day.",
    "The opening-range signal is the first N minutes of the regular session. "
    "pal.features.opening_range_breakout is a running session-high flag and "
    "is not this signal.",
    "Alpaca IEX quotes and Finnhub share counts run only when their credentials "
    "are set. A scan names any of those variables that are unset and continues. "
    "No brokerage credential is read.",
)


@dataclass
class SymbolResult:
    symbol: str
    eligible: bool
    score: float
    checks: list[CheckResult]
    snapshot: dict
    warnings: list[str]
    blockers: list[str]
    dataset_id: int | None = None
    rank: int | None = None
    degraded: bool = False
    missing_inputs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "symbol": self.symbol,
            "eligible": self.eligible,
            "degraded": self.degraded,
            "missing_inputs": list(self.missing_inputs),
            "score": self.score,
            "blockers": list(self.blockers),
            "dataset_id": self.dataset_id,
            "warnings": list(self.warnings),
            "checks": [c.to_dict() for c in self.checks],
            "snapshot": self.snapshot,
        }


@dataclass
class ScanResult:
    results: list[SymbolResult]
    config: dict
    universe_note: str
    as_of: str | None
    scanned_at: str
    n_symbols: int
    n_eligible: int
    n_degraded: int = 0
    status: str = "ok"
    limitations: tuple[str, ...] = field(default=LIMITATIONS)
    scanner_version: str = SCANNER_VERSION
    clock: dict = field(default_factory=dict)
    missing_credentials: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "scanner_version": self.scanner_version,
            "scanned_at": self.scanned_at,
            "as_of": self.as_of,
            "status": self.status,
            "n_symbols": self.n_symbols,
            "n_eligible": self.n_eligible,
            "n_degraded": self.n_degraded,
            "universe_note": self.universe_note,
            "limitations": list(self.limitations),
            "clock": self.clock,
            "missing_credentials": list(self.missing_credentials),
            "live_trading": False,
            "config": self.config,
            "results": [r.to_dict() for r in self.results],
        }


class ScannerEngine:
    """Rank a universe of US equity symbols against :class:`ScannerConfig`."""

    def __init__(self, config: ScannerConfig | None = None, *,
                 data: MarketDataService | None = None,
                 universe: Universe | None = None):
        self.config = config or ScannerConfig()
        self.data = data
        self.universe = universe

    def scan(self, frames: Mapping[str, pd.DataFrame] | None = None, *,
             dataset_ids: Sequence[int] | None = None,
             symbols: Sequence[str] | None = None,
             as_of: str | pd.Timestamp | None = None,
             universe_as_of: str | None = None,
             include_asset_classes: Sequence[str] = ("equity", "unknown"),
             ) -> ScanResult:
        """Scan ``frames`` or the bars already stored on the data service.

        Passing ``frames`` does not touch the database. Passing dataset ids or
        symbols loads stored bars through :meth:`MarketDataService.load_frame`.
        ``as_of`` drops every bar after that time before any measurement, so a
        historical scan cannot see the future. ``universe_as_of`` restricts
        the stored-data path to point-in-time membership when a universe is
        loaded.
        """
        assert_research_only()
        as_of_ts = None if as_of is None else parse_timestamp(as_of)
        loaded, note = self._resolve(
            frames=frames,
            dataset_ids=dataset_ids,
            symbols=symbols,
            universe_as_of=universe_as_of,
            include_asset_classes=tuple(include_asset_classes),
        )
        results = [
            self._evaluate(symbol, payload, as_of_ts)
            for symbol, payload in loaded
        ]
        results.sort(key=lambda row: (not row.eligible, -row.score, row.symbol))
        for index, row in enumerate(results, start=1):
            row.rank = index
        n_degraded = sum(1 for row in results if row.degraded)
        from pal.data.sessions import market_clock
        from pal.data.source_status import credential_report

        report = credential_report()
        return ScanResult(
            results=results,
            config=self.config.to_dict(),
            universe_note=note,
            as_of=None if as_of_ts is None else as_of_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            scanned_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            n_symbols=len(results),
            n_eligible=sum(1 for row in results if row.eligible),
            n_degraded=n_degraded,
            status="degraded" if n_degraded else "ok",
            clock=market_clock(),
            missing_credentials=list(report["optional_missing"]),
        )

    def _evaluate(self, symbol: str, payload: dict, as_of: pd.Timestamp | None
                  ) -> SymbolResult:
        snap: SymbolSnapshot = build_snapshot(
            symbol,
            payload.get("frame"),
            self.config,
            as_of=as_of,
            dataset_id=payload.get("dataset_id"),
            dataset_name=payload.get("dataset_name"),
            source=payload.get("source"),
        )
        from pal.scanner.reference import enrich_snapshot
        enrich_snapshot(snap)
        checks = evaluate_checks(snap, self.config)
        blockers = eligibility_blockers(checks)
        absent = missing_inputs(checks)
        if self.config.strict_missing:
            for name in absent:
                if name not in blockers:
                    blockers.append(name)
        return SymbolResult(
            symbol=snap.symbol,
            eligible=not blockers,
            degraded=bool(absent),
            missing_inputs=absent,
            score=score_checks(checks),
            checks=checks,
            snapshot=snap.to_dict(),
            warnings=list(snap.warnings),
            blockers=blockers,
            dataset_id=snap.dataset_id,
        )

    def _resolve(self, *, frames, dataset_ids, symbols, universe_as_of,
                 include_asset_classes: tuple[str, ...]):
        if frames is not None and (dataset_ids is not None or symbols is not None
                                   or universe_as_of is not None):
            raise ValueError(
                "pass either frames or a stored-data selection, not both"
            )
        if frames is not None:
            loaded = [
                (str(symbol).upper(), {"frame": frame, "source": _source_of(frame)})
                for symbol, frame in frames.items()
            ]
            note = (
                "Scan used caller-supplied frames. Point-in-time universe "
                "membership was not applied."
            )
            return loaded, note

        if self.data is None:
            raise ValueError("scan needs frames or a MarketDataService")

        named = symbols is not None or dataset_ids is not None
        symbol_set = None if symbols is None else {str(s).upper() for s in symbols}
        note = self._universe_note()
        if universe_as_of is not None:
            members = self._members(universe_as_of)
            if members is None:
                note += (
                    f" A universe as of {universe_as_of} was requested but no "
                    "membership is loaded, so no symbols were taken from it."
                )
                members = set()
            else:
                note += f" Membership filtered as of {universe_as_of}."
            symbol_set = members if symbol_set is None else (symbol_set & members)

        rows = self.data.list_datasets()
        if dataset_ids is not None:
            wanted = {int(i) for i in dataset_ids}
            rows = [row for row in rows if int(row["id"]) in wanted]
        if symbol_set is not None:
            rows = [row for row in rows if str(row["symbol"]).upper() in symbol_set]
        if not named:
            rows = [
                row for row in rows
                if (row.get("asset_class") or "unknown") in include_asset_classes
            ]
        chosen = _best_dataset_per_symbol(rows)
        loaded = []
        found = set()
        for row in chosen:
            symbol = str(row["symbol"]).upper()
            found.add(symbol)
            loaded.append((symbol, {
                "frame": self.data.load_frame(int(row["id"])),
                "dataset_id": int(row["id"]),
                "dataset_name": row.get("name"),
                "source": row.get("source"),
            }))
        if symbol_set is not None:
            for symbol in sorted(symbol_set - found):
                loaded.append((symbol, {"frame": None, "source": None}))
        return loaded, note

    def _universe_note(self) -> str:
        if self.universe is None:
            return (
                "No universe service was attached. Symbols are those with "
                "stored datasets, which is subject to survivorship bias."
            )
        return self.universe.coverage_note()

    def _members(self, as_of: str) -> set[str] | None:
        if self.universe is None or not self.universe.has_membership():
            return None
        return {symbol.upper() for symbol in self.universe.as_of(as_of)}


def _best_dataset_per_symbol(rows: list[dict]) -> list[dict]:
    best: dict[str, dict] = {}
    for row in rows:
        symbol = str(row["symbol"]).upper()
        current = best.get(symbol)
        if current is None or _newer(row, current):
            best[symbol] = row
    return list(best.values())


def _newer(candidate: dict, incumbent: dict) -> bool:
    left = candidate.get("coverage_end") or ""
    right = incumbent.get("coverage_end") or ""
    if left != right:
        return left > right
    return (candidate.get("row_count") or 0) > (incumbent.get("row_count") or 0)


def _source_of(frame: pd.DataFrame) -> str | None:
    source = frame.attrs.get("source") if hasattr(frame, "attrs") else None
    return str(source) if source else None
