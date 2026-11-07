"""Adapter registry and the market-data service.

The service fetches data, records provenance, validates quality and persists
everything to the database. Provenance and quality are stored alongside the
bars so that every downstream result can point back at exactly which data
produced it.
"""
from __future__ import annotations

import json
from typing import Any

from pal.data.base import MarketData
from pal.data.csv_adapter import CsvAdapter
from pal.data.stooq import StooqAdapter
from pal.data.synthetic import SyntheticAdapter
from pal.db import Database


def get_adapter(name: str, **kwargs):
    name = (name or "").lower()
    if name == "synthetic":
        return SyntheticAdapter()
    if name == "stooq":
        return StooqAdapter()
    if name == "csv":
        if "path" not in kwargs:
            raise ValueError("csv adapter requires a path")
        return CsvAdapter(path=kwargs["path"], interval=kwargs.get("interval", "1m"))
    raise ValueError(f"unknown data adapter: {name}")


class MarketDataService:
    def __init__(self, db: Database):
        self.db = db

    def fetch_and_store(self, adapter_name: str, symbol: str, *, interval: str,
                        start: str, end: str, dataset_name: str | None = None,
                        **adapter_kwargs: Any) -> tuple[int, MarketData]:
        adapter = get_adapter(adapter_name, **adapter_kwargs)
        md: MarketData = adapter.fetch(symbol, interval=interval, start=start, end=end)
        dataset_id = self.store(dataset_name or f"{adapter_name}:{symbol}:{interval}", md)
        return dataset_id, md

    def store(self, name: str, md: MarketData) -> int:
        prov = md.provenance
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO datasets
                   (name, symbol, asset_class, source, source_timestamp, coverage_start,
                    coverage_end, interval, row_count, missing_bars, completeness,
                    license, limitations, version, content_hash)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(name) DO UPDATE SET
                     source_timestamp=excluded.source_timestamp,
                     coverage_start=excluded.coverage_start,
                     coverage_end=excluded.coverage_end,
                     row_count=excluded.row_count,
                     missing_bars=excluded.missing_bars,
                     completeness=excluded.completeness,
                     content_hash=excluded.content_hash,
                     fetched_at=datetime('now')""",
                (name, prov.symbol, prov.asset_class, prov.source, prov.source_timestamp,
                 prov.coverage_start, prov.coverage_end, prov.interval, prov.row_count,
                 prov.missing_bars, prov.completeness, prov.license, prov.limitations,
                 prov.version, prov.content_hash),
            )
            row = conn.execute("SELECT id FROM datasets WHERE name=?", (name,)).fetchone()
            dataset_id = int(row["id"])
            conn.execute("DELETE FROM bars WHERE dataset_id=?", (dataset_id,))
            cols = ["ts", "open", "high", "low", "close", "volume"]
            if "vwap" in md.frame.columns:
                cols.append("vwap")
            if "transactions" in md.frame.columns:
                cols.append("transactions")
            rows = [tuple(r) for r in md.frame[cols].itertuples(index=False, name=None)]
            placeholders = ",".join("?" * (len(cols) + 1))
            conn.executemany(
                f"INSERT OR REPLACE INTO bars (dataset_id, {','.join(cols)}) "
                f"VALUES ({placeholders})",
                [(dataset_id, *r) for r in rows],
            )
        return dataset_id

    def load_frame(self, dataset_id: int):
        import pandas as pd

        rows = self.db.query(
            "SELECT ts, open, high, low, close, volume, vwap, transactions "
            "FROM bars WHERE dataset_id=? ORDER BY ts",
            (dataset_id,),
        )
        if not rows:
            return pd.DataFrame()
        return pd.DataFrame([dict(r) for r in rows])

    def list_datasets(self) -> list[dict]:
        rows = self.db.query(
            "SELECT id, name, symbol, asset_class, source, interval, row_count, "
            "missing_bars, completeness, license, limitations, coverage_start, "
            "coverage_end, fetched_at FROM datasets ORDER BY fetched_at DESC"
        )
        return [dict(r) for r in rows]

    def get_dataset(self, dataset_id: int) -> dict | None:
        row = self.db.query_one("SELECT * FROM datasets WHERE id=?", (dataset_id,))
        return dict(row) if row else None

    def coverage_summary(self) -> dict:
        rows = self.db.query(
            "SELECT asset_class, COUNT(*) AS n, SUM(row_count) AS rows, "
            "AVG(completeness) AS avg_completeness FROM datasets GROUP BY asset_class"
        )
        return {
            r["asset_class"]: {
                "datasets": r["n"],
                "rows": r["rows"] or 0,
                "avg_completeness": round(r["avg_completeness"] or 0.0, 4),
            }
            for r in rows
        }

    def connection_status(self) -> list[dict]:
        """Report each known source and whether it is currently usable."""
        status = []
        try:
            import requests  # noqa: F401
            http_ok = True
        except Exception:
            http_ok = False
        status.append({
            "source": "synthetic",
            "available": True,
            "requires_credentials": False,
            "note": "Always available; synthetic data only.",
        })
        status.append({
            "source": "csv",
            "available": True,
            "requires_credentials": False,
            "note": "User-supplied files.",
        })
        status.append({
            "source": "stooq",
            "available": http_ok,
            "requires_credentials": False,
            "note": "Daily equities; needs outbound HTTPS.",
        })
        return status
