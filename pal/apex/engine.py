"""APEX V2: a research-only early-breakout layer over the PAL equity scanner.

This module consumes caller-supplied OHLCV frames and the existing scanner's
causal snapshots. It never downloads data, places orders, or reads broker
credentials. Missing inputs are reported as missing, never silently treated as
zero or as a passing condition.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import pandas as pd

from pal.config import assert_research_only
from pal.scanner import ScannerConfig, ScannerEngine


APEX_VERSION = "2.0"
WEIGHTS = {
    "price_band": 5.0,
    "float": 15.0,
    "relative_volume": 20.0,
    "premarket_volume": 15.0,
    "momentum": 10.0,
    "vwap": 10.0,
    "trend": 10.0,
    "consolidation": 5.0,
    "resistance": 5.0,
    "catalyst": 3.0,
    "insider_buying": 2.0,
}


@dataclass
class ApexSymbol:
    symbol: str
    score: float
    grade: str
    candidate: bool
    scanner_eligible: bool
    confidence: float
    components: dict
    missing_inputs: list[str] = field(default_factory=list)
    scanner_result: dict = field(default_factory=dict)
    rank: int | None = None

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "symbol": self.symbol,
            "score": round(self.score, 2),
            "grade": self.grade,
            "candidate": self.candidate,
            "scanner_eligible": self.scanner_eligible,
            "confidence": round(self.confidence, 1),
            "components": self.components,
            "missing_inputs": list(self.missing_inputs),
            "scanner_result": self.scanner_result,
        }


@dataclass
class ApexScan:
    results: list[ApexSymbol]
    scanned_at: str
    as_of: str | None
    scanner_count: int
    candidate_count: int
    version: str = APEX_VERSION
    live_trading: bool = False
    limitations: tuple[str, ...] = (
        "Research screening only; no broker connection, order routing, or live orders.",
        "Only caller-supplied frames are evaluated. This engine does not fetch market data.",
        "Float and premarket volume depend on the underlying scanner snapshot and its data source.",
        "Catalyst and insider-buying points require caller-supplied metadata; no news or insider feed is implied.",
        "A high score is a ranking signal, not a probability of profit or a guarantee of a breakout.",
    )

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "scanned_at": self.scanned_at,
            "as_of": self.as_of,
            "scanner_count": self.scanner_count,
            "candidate_count": self.candidate_count,
            "live_trading": False,
            "limitations": list(self.limitations),
            "results": [r.to_dict() for r in self.results],
        }


def _number(value):
    try:
        n = float(value)
        return n if pd.notna(n) else None
    except (TypeError, ValueError):
        return None


def _prepare_frame(frame: pd.DataFrame | None, as_of) -> pd.DataFrame | None:
    if frame is None or frame.empty:
        return None
    work = frame.copy()
    if "ts" not in work.columns:
        return None
    work["_ts_utc"] = pd.to_datetime(work["ts"], utc=True, errors="coerce")
    work = work.dropna(subset=["_ts_utc"]).sort_values("_ts_utc")
    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        cutoff = cutoff.tz_localize("UTC") if cutoff.tzinfo is None else cutoff.tz_convert("UTC")
        work = work[work["_ts_utc"] <= cutoff]
    required = {"high", "low", "close", "volume"}
    if work.empty or not required.issubset(work.columns):
        return None
    for col in ("high", "low", "close", "volume"):
        work[col] = pd.to_numeric(work[col], errors="coerce")
    return work.dropna(subset=["high", "low", "close", "volume"])


def score_apex_snapshot(
    symbol: str,
    snapshot: dict,
    frame: pd.DataFrame | None,
    *,
    metadata: dict | None = None,
    as_of=None,
    scanner_eligible: bool = False,
) -> ApexSymbol:
    """Score one existing PAL scanner snapshot plus optional causal bar data."""
    meta = metadata or {}
    work = _prepare_frame(frame, as_of)
    components: dict[str, dict] = {}
    missing: list[str] = []

    def add(name: str, value, points: float | None, detail: str):
        if value is None:
            missing.append(name)
            components[name] = {"points": None, "max_points": WEIGHTS[name],
                                "status": "missing", "detail": detail}
        else:
            components[name] = {"points": float(points or 0),
                                "max_points": WEIGHTS[name],
                                "status": "measured", "value": value,
                                "detail": detail}

    price = _number(snapshot.get("price"))
    add("price_band", price,
        WEIGHTS["price_band"] if price is not None and 0.50 <= price <= 5.00 else 0,
        "$0.50-$5.00 preferred price band")

    float_shares = _number(snapshot.get("float_shares"))
    float_points = (15 if float_shares is not None and float_shares < 25_000_000
                    else 7.5 if float_shares is not None and float_shares < 50_000_000
                    else 0)
    add("float", float_shares, float_points, "Under 25M shares receives full points")

    rvol = _number(snapshot.get("rel_volume"))
    rvol_points = 20 if rvol is not None and rvol >= 2 else 10 if rvol is not None and rvol >= 1.5 else 0
    add("relative_volume", rvol, rvol_points, "Session-to-date relative volume; 2x target")

    pmv = _number(snapshot.get("premarket_volume"))
    pmv_points = 15 if pmv is not None and pmv >= 1_000_000 else 8 if pmv is not None and pmv >= 500_000 else 0
    add("premarket_volume", pmv, pmv_points, "At least 1M premarket shares receives full points")

    change = _number(snapshot.get("change_pct"))
    change_points = 10 if change is not None and 10 <= change <= 80 else 5 if change is not None and 5 <= change < 10 else 0
    add("momentum", change, change_points, "Positive move from prior regular-session close; avoid extreme extension")

    vwap = _number(snapshot.get("vwap"))
    vwap_points = 10 if price is not None and vwap is not None and price > vwap else 0
    add("vwap", vwap, vwap_points, "Last price above session VWAP")

    ma = snapshot.get("ma_values") or {}
    ma_kind = str(snapshot.get("ma_kind") or "ema").lower()
    ma9 = _number(ma.get(f"{ma_kind}_9", ma.get("9")))
    ma20 = _number(ma.get(f"{ma_kind}_20", ma.get("20")))
    if price is None or ma9 is None or ma20 is None:
        add("trend", None, None, "EMA 9/20 and last price required")
    else:
        trend_points = 10 if price > ma9 > ma20 else 5 if price > ma20 else 0
        add("trend", {"ema9": ma9, "ema20": ma20}, trend_points,
            "Bullish EMA 9/20 alignment")

    consolidation_value = None
    consolidation_points = 0
    resistance_value = None
    resistance_points = 0
    if work is not None and len(work) >= 3:
        last_close = float(work["close"].iloc[-1])
        recent = work.tail(10)
        width = float((recent["high"].max() - recent["low"].min()) / last_close * 100) if last_close > 0 else None
        consolidation_value = width
        consolidation_points = 5 if width is not None and width <= 5 else 0
        prior = work.iloc[:-1].tail(20)
        if not prior.empty and last_close > 0:
            resistance = float(prior["high"].max())
            distance = (resistance - last_close) / resistance * 100 if resistance > 0 else None
            resistance_value = {"prior_high": resistance, "distance_pct": distance}
            resistance_points = 5 if distance is not None and (distance < 0 or distance <= 3) else 0
    add("consolidation", consolidation_value, consolidation_points,
        "Last 10-bar high-low range at or below 5%")
    add("resistance", resistance_value, resistance_points,
        "Within 3% of, or above, prior 20-bar resistance")

    catalyst = meta.get("catalyst")
    add("catalyst", catalyst, 3 if catalyst is True else 0 if catalyst is False else None,
        "Caller-supplied timestamped catalyst flag")
    insider = meta.get("insider_buying")
    add("insider_buying", insider, 2 if insider is True else 0 if insider is False else None,
        "Caller-supplied verified insider-buying flag")

    total = sum(float(c["points"] or 0) for c in components.values()
                if c["status"] == "measured")
    measured_weight = sum(c["max_points"] for c in components.values()
                          if c["status"] == "measured")
    confidence = measured_weight
    grade = "ELITE" if total >= 90 else "A+" if total >= 80 else "WATCH" if total >= 70 else "NO SETUP"
    candidate = bool(scanner_eligible and total >= 70 and confidence >= 70)

    return ApexSymbol(
        symbol=symbol.upper(), score=total, grade=grade, candidate=candidate,
        scanner_eligible=scanner_eligible, confidence=confidence,
        components=components, missing_inputs=missing,
        scanner_result={k: snapshot.get(k) for k in (
            "price", "float_shares", "float_source", "rel_volume",
            "premarket_volume", "change_pct", "vwap", "ma_values",
            "prior_day_high", "orb_high", "source", "dataset_id",
            "warnings", "data_error"
        )},
    )


class ApexV2Engine:
    """APEX ranking layer over PAL's existing equity scanner."""

    def __init__(self, scanner_config: ScannerConfig | None = None):
        self.scanner = ScannerEngine(scanner_config or ScannerConfig())

    def scan(self, frames: Mapping[str, pd.DataFrame], *,
             metadata: Mapping[str, dict] | None = None,
             as_of=None) -> ApexScan:
        assert_research_only()
        scan = self.scanner.scan(frames=frames, as_of=as_of)
        by_symbol = {str(k).upper(): v for k, v in frames.items()}
        meta = {str(k).upper(): v for k, v in (metadata or {}).items()}
        results = []
        for row in scan.results:
            results.append(score_apex_snapshot(
                row.symbol, row.snapshot, by_symbol.get(row.symbol),
                metadata=meta.get(row.symbol), as_of=as_of,
                scanner_eligible=row.eligible,
            ))
        results.sort(key=lambda r: (not r.candidate, -r.score, -r.confidence, r.symbol))
        for index, row in enumerate(results, 1):
            row.rank = index
        return ApexScan(
            results=results,
            scanned_at=scan.scanned_at,
            as_of=scan.as_of,
            scanner_count=scan.n_symbols,
            candidate_count=sum(1 for r in results if r.candidate),
        )
