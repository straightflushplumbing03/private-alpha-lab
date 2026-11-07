"""Stooq daily OHLCV adapter.

Stooq publishes free end-of-day data as CSV with no API key. Coverage is
daily only (no intraday), no float, no premarket volume and no news, so it is
unsuitable for the small-cap intraday universe and its limitations say so.
Intraday requests are refused rather than silently downgraded.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import pandas as pd

from pal.data.base import MarketData, Provenance
from pal.data.quality import completeness, validate

_BASE = "https://stooq.com/q/d/l/"


@dataclass
class StooqAdapter:
    name: str = "stooq"
    timeout: float = 20.0

    def fetch(self, symbol: str, *, interval: str = "1d", start: str = "2024-01-01",
              end: str = "2024-03-01") -> MarketData:
        if interval not in {"1d", "1day"}:
            raise ValueError(
                "stooq adapter provides daily bars only; intraday is not available "
                "from this source (do not fabricate intraday data)."
            )
        import requests

        # Stooq uses a lowercase ticker with a market suffix for US equities.
        ticker = symbol.lower()
        if not any(ticker.endswith(sfx) for sfx in (".us", ".uk", ".de")):
            ticker = f"{ticker}.us"
        params = {"s": ticker, "i": "d",
                  "d1": start.replace("-", ""), "d2": end.replace("-", "")}
        resp = requests.get(_BASE, params=params, timeout=self.timeout)
        resp.raise_for_status()
        text = resp.text
        if not text.strip() or "No data" in text or text.lstrip().startswith("<"):
            raise ValueError(f"stooq returned no usable data for {symbol}")
        raw = pd.read_csv(io.StringIO(text))
        if raw.empty:
            raise ValueError(f"stooq returned empty data for {symbol}")

        frame = pd.DataFrame({
            "ts": pd.to_datetime(raw["Date"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "open": raw["Open"].astype(float),
            "high": raw["High"].astype(float),
            "low": raw["Low"].astype(float),
            "close": raw["Close"].astype(float),
            "volume": raw["Volume"].astype(float),
        })
        rep = validate(frame, interval="1d")
        prov = Provenance(
            source="stooq",
            symbol=symbol.upper(),
            asset_class="equity",
            interval="1d",
            provider="stooq",
            adapter_version="stooq-1",
            source_timestamp=frame["ts"].iloc[-1],
            retrieved_at=pd.Timestamp.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            coverage_start=frame["ts"].iloc[0],
            coverage_end=frame["ts"].iloc[-1],
            requested_start=start, requested_end=end,
            session="equity_regular",
            exchange_tz="UTC (daily close)",
            row_count=len(frame),
            missing_bars=rep.missing_bars,
            completeness=completeness(len(frame), rep.missing_bars),
            license="Stooq free data — non-commercial research use; verify current terms",
            limitations=(
                "Daily bars only. No intraday, no premarket volume, no float, no "
                "corporate-action adjustment guarantee, no news. Not suitable for "
                "the small-cap intraday universe."
            ),
            warnings="; ".join(rep.warnings),
            corporate_action="unadjusted (source does not guarantee adjustment)",
            version="stooq-1",
        )

        return MarketData(frame=frame, provenance=prov,
                          extras={"quality": rep.to_dict()})
