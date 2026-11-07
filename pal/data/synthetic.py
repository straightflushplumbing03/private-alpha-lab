"""Deterministic synthetic market data adapter.

This is the only adapter that works without credentials or network access, so
it is the default. It is clearly labelled as synthetic in its provenance and
its ``limitations`` field so that no research result can be mistaken for a
finding on real market data.

The generator is seeded deterministically from the symbol, so the same request
always yields the same series (reproducible experiments).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pal.data.base import MarketData, Provenance
from pal.data.quality import completeness, validate

_INTERVAL_MINUTES = {
    "1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60, "1h": 60, "1d": 1440,
}

# Rough anchor prices so synthetic series look plausible per instrument.
_ANCHORS = {
    "MNQ": 20000.0, "MES": 5500.0, "NQ": 20000.0, "ES": 5500.0,
}


def _seed(symbol: str) -> int:
    return int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)


@dataclass
class SyntheticAdapter:
    """Generates reproducible pseudo-market data for tests and demos."""

    name: str = "synthetic"

    def fetch(self, symbol: str, *, interval: str = "1m", start: str = "2024-01-01",
              end: str = "2024-03-01") -> MarketData:
        minutes = _INTERVAL_MINUTES.get(interval, 1)
        rng = np.random.default_rng(_seed(symbol) + minutes)
        freq = f"{minutes}min" if minutes < 1440 else "1D"
        index = pd.date_range(start=start, end=end, freq=freq, tz="UTC")
        n = len(index)
        if n == 0:
            raise ValueError("empty date range")

        base = _ANCHORS.get(symbol.upper(), 2.50)
        drift = rng.normal(0.0, 0.0005, n)
        vol = np.abs(rng.normal(0.002, 0.001, n))
        returns = drift + vol * rng.standard_normal(n)
        close = base * np.exp(np.cumsum(returns))
        open_ = np.concatenate([[base], close[:-1]])
        span = np.abs(rng.normal(0.001, 0.0005, n)) * close
        high = np.maximum(open_, close) + span
        low = np.minimum(open_, close) - span
        low = np.clip(low, 0.01, None)
        # Volume with an intraday U-shape plus a few spikes (catalyst-like).
        tod = (index.hour + index.minute / 60.0)
        shape = 1.0 + 0.6 * np.exp(-((tod - 10.0) ** 2) / 6.0)
        volume = np.abs(rng.normal(50_000, 15_000, n)) * shape
        spikes = rng.random(n) < 0.01
        volume = np.where(spikes, volume * rng.uniform(4, 10, n), volume)
        typical = (high + low + close) / 3.0
        vwap = np.cumsum(typical * volume) / np.cumsum(volume)

        frame = pd.DataFrame({
            "ts": index.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
            "open": open_.round(4), "high": high.round(4),
            "low": low.round(4), "close": close.round(4),
            "volume": volume.round(0), "vwap": vwap.round(4),
        })
        # Equities get a synthetic benchmark and a small float so the
        # relative-strength and float-rotation features are exercisable.
        is_futures = symbol.upper() in _ANCHORS
        if not is_futures:
            bench = base * np.exp(np.cumsum(rng.normal(0.0, 0.0004, n)))
            frame["benchmark_close"] = bench.round(4)
            frame["sector_close"] = (bench * 1.02).round(4)
            frame["float"] = float(rng.integers(5_000_000, 25_000_000))

        is_futures = symbol.upper() in _ANCHORS
        # Synthetic series are a continuous 24/7 grid; they do not model session
        # gaps, so completeness is measured against that grid, not a calendar.
        rep = validate(frame, interval=interval)
        import hashlib as _hl
        normalized_hash = _hl.sha256(
            "\n".join(frame["ts"].astype(str) + frame["close"].astype(str))
            .encode()).hexdigest()
        prov = Provenance(
            source="synthetic",
            symbol=symbol.upper(),
            asset_class="futures" if is_futures else "equity",
            interval=interval,
            provider="synthetic",
            adapter_version="synthetic-1",
            source_timestamp=index[-1].isoformat(),
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=frame["ts"].iloc[0],
            coverage_end=frame["ts"].iloc[-1],
            requested_start=start, requested_end=end,
            session="synthetic_continuous",
            exchange_tz="UTC",
            row_count=len(frame),
            missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license="SYNTHETIC — no market data license applies",
            limitations=(
                "Generated series. NOT real market data. Prices, volumes and "
                "catalysts are synthetic, and the series is a continuous 24/7 "
                "grid that does not model exchange sessions or holidays. Valid "
                "only for testing the platform, never for a trading conclusion."
            ),
            warnings="; ".join(rep.warnings),
            corporate_action="none (synthetic)",
            normalized_hash=normalized_hash,
            version="synthetic-1",
        )

        return MarketData(frame=frame, provenance=prov,
                          extras={"quality": rep.to_dict()})

