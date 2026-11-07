"""CSV / local-file adapter for user-supplied data.

Users can bring their own OHLCV (including intraday and premarket columns from
a licensed vendor) without the platform pretending it fetched them from a
public source. The provenance records the file and its hash.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from pal.data.base import MarketData, Provenance
from pal.data.quality import completeness, validate

_ALIASES = {
    "ts": {"ts", "timestamp", "datetime", "date", "time"},
    "open": {"open", "o"},
    "high": {"high", "h"},
    "low": {"low", "l"},
    "close": {"close", "c", "adj close", "adj_close"},
    "volume": {"volume", "vol", "v"},
    "vwap": {"vwap"},
    "transactions": {"transactions", "trades", "n"},
    "benchmark_close": {"benchmark_close", "benchmark", "spy_close", "index_close"},
    "sector_close": {"sector_close", "sector", "peer_close"},
    "float": {"float", "shares_float", "free_float"},
    "premarket_volume": {"premarket_volume", "premarket_vol", "pre_volume"},
}


@dataclass
class CsvAdapter:
    path: str
    name: str = "csv"
    interval: str = "1m"
    license: str = "user-supplied — license determined by the data owner"
    limitations: str = "User-supplied file; platform has not verified its origin."

    def fetch(self, symbol: str, *, interval: str | None = None,
              start: str | None = None, end: str | None = None) -> MarketData:
        interval = interval or self.interval
        p = Path(self.path)
        if not p.exists():
            raise FileNotFoundError(p)
        raw_bytes = p.read_bytes()
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        raw = pd.read_csv(p)
        frame = self._normalize(raw)

        if start:
            frame = frame[frame["ts"] >= pd.Timestamp(start, tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")]
        if end:
            frame = frame[frame["ts"] <= pd.Timestamp(end, tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")]
        frame = frame.reset_index(drop=True)
        if frame.empty:
            raise ValueError("no rows in requested range")

        rep = validate(frame, interval=interval)
        prov = Provenance(
            source=f"csv:{p.name}",
            symbol=symbol.upper(),
            asset_class="unknown",
            interval=interval,
            source_timestamp=frame["ts"].iloc[-1],
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=frame["ts"].iloc[0],
            coverage_end=frame["ts"].iloc[-1],
            requested_start=start, requested_end=end,
            row_count=len(frame),
            missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license=self.license,
            limitations=self.limitations,
            warnings="; ".join(rep.warnings),
            corporate_action="unknown (user-supplied)",
            version="csv-1",
            raw_hash=content_hash,
            content_hash=content_hash,
        )

        return MarketData(frame=frame, provenance=prov,
                          extras={"quality": rep.to_dict()})

    @staticmethod
    def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
        cols = {c.lower().strip(): c for c in raw.columns}
        mapping = {}
        for canonical, names in _ALIASES.items():
            for n in names:
                if n in cols:
                    mapping[cols[n]] = canonical
                    break
        raw = raw.rename(columns=mapping)
        for req in ("ts", "open", "high", "low", "close", "volume"):
            if req not in raw.columns:
                raise ValueError(f"CSV missing required column for '{req}'")
        out = pd.DataFrame()
        out["ts"] = pd.to_datetime(raw["ts"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        for col in ("open", "high", "low", "close", "volume"):
            out[col] = pd.to_numeric(raw[col], errors="coerce")
        for opt in ("vwap", "transactions", "benchmark_close", "sector_close",
                    "float", "premarket_volume"):
            if opt in raw.columns:
                out[opt] = pd.to_numeric(raw[opt], errors="coerce")
        return out
