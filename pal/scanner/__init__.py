"""Advanced US equities scanner for Private Alpha Lab.

Configurable filters for low-price, low-float, high-relative-volume momentum names.
Works with available free data adapters. Never enables live trading.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from pal.data.service import MarketDataService
from pal.features import compute as compute_features


@dataclass
class ScannerConfig:
    price_min: float = 0.50
    price_max: float = 5.00
    float_max: float = 25_000_000.0
    float_hard_max: float = 50_000_000.0
    premarket_volume_min: int = 1_000_000
    relative_volume_min: float = 2.0
    momentum_min: float = 0.10
    momentum_max: float = 0.80
    max_spread_pct: float = 0.02
    require_vwap_reclaim: bool = False
    require_ma_confirmation: bool = False
    require_pdh_break: bool = False
    require_pmh_break: bool = False
    require_orb: bool = False
    min_liquidity: float = 100_000.0  # dollar volume


@dataclass
class ScanResult:
    symbol: str
    price: float
    float_shares: float | None
    relative_volume: float | None
    momentum: float | None
    score: float
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


class EquityScanner:
    def __init__(self, data_service: MarketDataService | None = None):
        self.data = data_service or MarketDataService()

    def scan(self, symbols: list[str], config: ScannerConfig | None = None, as_of: str | None = None) -> list[ScanResult]:
        cfg = config or ScannerConfig()
        results = []
        for sym in symbols:
            result = self._evaluate_symbol(sym, cfg, as_of)
            if result:
                results.append(result)
        return sorted(results, key=lambda r: r.score, reverse=True)

    def _evaluate_symbol(self, symbol: str, cfg: ScannerConfig, as_of: str | None) -> ScanResult | None:
        # Fetch recent data using available adapters (yfinance preferred for live-ish)
        try:
            dataset_id, md = self.data.fetch_and_store(adapter_name="yfinance", symbol=symbol, interval="1d", start="2024-01-01", end=as_of or "2026-11-15")
            frame = md.frame if md else None
            if frame is None or frame.empty:
                return None
        except Exception:
            return None

        latest = frame.iloc[-1]
        price = float(latest.get("close", 0))
        if not (cfg.price_min <= price <= cfg.price_max):
            return None

        reasons = []
        missing = []
        score = 50.0  # base

        # Price range
        reasons.append(f"Price ${price:.2f} in range")

        # Float (current, not PIT — disclosed)
        float_shares = latest.get("float")
        if float_shares is not None and float_shares > 0:
            if float_shares <= cfg.float_max:
                score += 15
                reasons.append(f"Float {float_shares/1e6:.1f}M preferred")
            elif float_shares <= cfg.float_hard_max:
                score += 5
                reasons.append(f"Float {float_shares/1e6:.1f}M acceptable")
            else:
                missing.append("float too high")
        else:
            missing.append("float data")

        # Features
        feats = compute_features(frame, ["rel_volume", "momentum_5", "vwap_deviation", "opening_range_breakout"])
        last_feat = feats.iloc[-1]

        relvol = last_feat.get("rel_volume")
        if pd.notna(relvol) and relvol >= cfg.relative_volume_min:
            score += 15
            reasons.append(f"RelVol {relvol:.1f}x")
        else:
            missing.append("relative volume")

        mom = last_feat.get("momentum_5")
        if pd.notna(mom) and cfg.momentum_min <= abs(mom) <= cfg.momentum_max:
            score += 10
            reasons.append(f"Momentum {mom*100:.0f}%")
        else:
            missing.append("momentum range")

        # VWAP
        vwap_dev = last_feat.get("vwap_deviation")
        if cfg.require_vwap_reclaim and pd.notna(vwap_dev) and vwap_dev > 0:
            score += 10
            reasons.append("Above VWAP")
        elif cfg.require_vwap_reclaim:
            missing.append("VWAP reclaim")

        # ORB
        orb = last_feat.get("opening_range_breakout")
        if cfg.require_orb and orb == 1:
            score += 10
            reasons.append("Opening range breakout")
        elif cfg.require_orb:
            missing.append("ORB")

        # Liquidity proxy
        vol = latest.get("volume", 0)
        dollar_vol = price * vol
        if dollar_vol >= cfg.min_liquidity:
            score += 5
            reasons.append("Adequate liquidity")
        else:
            missing.append("liquidity")

        # Spread not available free; note as limitation
        missing.append("spread data (not free)")

        return ScanResult(
            symbol=symbol,
            price=price,
            float_shares=float_shares,
            relative_volume=relvol if pd.notna(relvol) else None,
            momentum=mom if pd.notna(mom) else None,
            score=min(100, score),
            reasons=reasons,
            missing=missing,
        )
