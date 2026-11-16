"""Adapter registry and the market-data service.

The service fetches data, records provenance, validates quality and persists
everything to the database. Provenance and quality are stored alongside the
bars so that every downstream result can point back at exactly which data
produced it.

Paid providers
--------------
Every adapter declares whether it is free or paid. The service consults a
:class:`~pal.data.budget.ProviderBudget` before any paid call, so an unapproved
paid fetch is refused before it leaves the process.
"""
from __future__ import annotations

import json
from typing import Any

from pal.data.alpaca_adapter import AlpacaIexAdapter, configured as alpaca_configured
from pal.data.base import MarketData
from pal.data.budget import PAID_PROVIDERS, ProviderBudget
from pal.data.csv_adapter import CsvAdapter
from pal.data.stooq import StooqAdapter
from pal.data.synthetic import SyntheticAdapter
from pal.data.yfinance_adapter import YfinanceAdapter
from pal.db import Database

FREE_ADAPTERS = {"synthetic", "csv", "stooq", "yfinance", "alpaca"}
PAID_ADAPTERS = {
    "alpha_vantage": "alpha_vantage",
    "polygon": "polygon",
    "finnhub": "finnhub",
    "databento": "databento",
    "massive": "massive",
}


def adapter_provider(name: str) -> str:
    return PAID_ADAPTERS.get(name, name)


def is_paid_adapter(name: str) -> bool:
    return name in PAID_ADAPTERS or adapter_provider(name) in PAID_PROVIDERS


def get_adapter(name: str, **kwargs):
    name = (name or "").lower()
    if name == "synthetic":
        return SyntheticAdapter()
    if name == "stooq":
        return StooqAdapter()
    if name == "yfinance":
        return YfinanceAdapter(
            include_float=bool(kwargs.get("include_float", False)),
            include_premarket=bool(kwargs.get("include_premarket", False)),
            benchmark=kwargs.get("benchmark"))
    if name == "csv":
        if "path" not in kwargs:
            raise ValueError("csv adapter requires a path")
        return CsvAdapter(path=kwargs["path"], interval=kwargs.get("interval", "1m"))
    if name == "alpaca":
        return AlpacaIexAdapter()
    if name in PAID_ADAPTERS:
        raise ValueError(
            f"the {name} adapter is a paid provider and is not implemented in this "
            "release. Implement it behind the provider budget guard and obtain "
            "explicit operator approval before enabling it."
        )
    raise ValueError(f"unknown data adapter: {name}")


class MarketDataService:
    def __init__(self, db: Database, *, budget: ProviderBudget | None = None):
        self.db = db
        self.budget = budget or ProviderBudget(db=db)

    def fetch_and_store(self, adapter_name: str, symbol: str, *, interval: str,
                        start: str, end: str, dataset_name: str | None = None,
                        est_cost_usd: float = 0.0,
                        **adapter_kwargs: Any) -> tuple[int, MarketData]:
        provider = adapter_provider(adapter_name)
        decision = self.budget.check(provider, est_cost_usd=est_cost_usd,
                                     allow_unlisted_paid=est_cost_usd > 0)
        if not decision.allowed:
            raise PermissionError(
                f"data fetch refused by provider budget: {decision.reason}")
        adapter = get_adapter(adapter_name, **adapter_kwargs)
        md: MarketData = adapter.fetch(symbol, interval=interval, start=start, end=end)
        if decision.paid:
            self.budget.record(provider, requests=1, rows=md.provenance.row_count,
                               est_cost_usd=est_cost_usd, endpoint=adapter_name,
                               note=f"{symbol} {interval} {start}..{end}")
        dataset_id = self.store(dataset_name or f"{adapter_name}:{symbol}:{interval}", md)
        return dataset_id, md


    def store(self, name: str, md: MarketData) -> int:
        prov = md.provenance
        quality = md.extras.get("quality", {})
        with self.db.connect() as conn:
            # Archive the provenance of the row we are about to overwrite so a
            # re-fetch of the same dataset name never erases the earlier record.
            prior = conn.execute(
                "SELECT version, provenance_json, content_hash FROM datasets "
                "WHERE name=?", (name,)).fetchone()
            if prior is not None:
                conn.execute(
                    "INSERT INTO dataset_versions "
                    "(dataset_id, version, provenance_json, content_hash) "
                    "SELECT id, ?, ?, ? FROM datasets WHERE name=?",
                    (prior["version"], prior["provenance_json"],
                     prior["content_hash"], name),
                )
            conn.execute(
                """INSERT INTO datasets
                   (name, symbol, asset_class, source, provider, adapter_version,
                    source_timestamp, retrieved_at, coverage_start, coverage_end,
                    requested_start, requested_end, interval, session, exchange_tz,
                    row_count, missing_bars, completeness, quality_json,
                    license, limitations, warnings, corporate_action,
                    raw_hash, normalized_hash, version, content_hash,
                    provenance_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(name) DO UPDATE SET
                     source=excluded.source,
                     provider=excluded.provider,
                     adapter_version=excluded.adapter_version,
                     source_timestamp=excluded.source_timestamp,
                     retrieved_at=excluded.retrieved_at,
                     coverage_start=excluded.coverage_start,
                     coverage_end=excluded.coverage_end,
                     requested_start=excluded.requested_start,
                     requested_end=excluded.requested_end,
                     session=excluded.session,
                     exchange_tz=excluded.exchange_tz,
                     row_count=excluded.row_count,
                     missing_bars=excluded.missing_bars,
                     completeness=excluded.completeness,
                     quality_json=excluded.quality_json,
                     warnings=excluded.warnings,
                     corporate_action=excluded.corporate_action,
                     raw_hash=excluded.raw_hash,
                     normalized_hash=excluded.normalized_hash,
                     content_hash=excluded.content_hash,
                     provenance_json=excluded.provenance_json,
                     fetched_at=datetime('now')""",
                (name, prov.symbol, prov.asset_class, prov.source, prov.provider,
                 prov.adapter_version, prov.source_timestamp, prov.retrieved_at,
                 prov.coverage_start, prov.coverage_end, prov.requested_start,
                 prov.requested_end, prov.interval, prov.session, prov.exchange_tz,
                 prov.row_count, prov.missing_bars, prov.completeness,
                 json.dumps(quality), prov.license, prov.limitations, prov.warnings,
                 prov.corporate_action, prov.raw_hash, prov.normalized_hash,
                 prov.version, prov.content_hash,
                 json.dumps(prov.to_dict(), sort_keys=True)),
            )
            row = conn.execute("SELECT id FROM datasets WHERE name=?", (name,)).fetchone()
            dataset_id = int(row["id"])
            conn.execute("DELETE FROM bars WHERE dataset_id=?", (dataset_id,))
            cols = ["ts", "open", "high", "low", "close", "volume"]
            for opt in ("vwap", "transactions", "benchmark_close", "sector_close",
                        "float", "premarket_volume"):
                if opt in md.frame.columns:
                    cols.append(opt)
            rows = [tuple(r) for r in md.frame[cols].itertuples(index=False, name=None)]
            placeholders = ",".join("?" * (len(cols) + 1))
            conn.executemany(
                f"INSERT OR REPLACE INTO bars (dataset_id, {','.join(cols)}) "
                f"VALUES ({placeholders})",
                [(dataset_id, *r) for r in rows],
            )
        return dataset_id

    def build_continuous_dataset(self, *, name: str, symbol: str,
                                 contracts: list[tuple[str, str]],
                                 method: str = "back_ratio",
                                 interval: str = "1d",
                                 source: str = "csv") -> dict:
        """Splice stored per-contract datasets into one continuous dataset.

        ``contracts`` is a list of ``(dataset_name, contract_label)`` in
        chronological order, where each dataset holds one individual contract's
        bars (e.g. from CSV files you supply). The result is stored under
        ``name`` with provenance that records the method, the source contracts
        and the measured roll artifact, so the construction is auditable and the
        originals are left untouched in their own datasets.

        This exists because the free price source returns only a pre-spliced
        continuous series. Building an honest continuous series requires the
        individual contracts, which must be supplied.
        """
        from pal.data.base import Provenance
        from pal.data.continuous import build_continuous

        frames, labels, ids = [], [], []
        for ds_name, label in contracts:
            row = self.db.query_one("SELECT id FROM datasets WHERE name=?", (ds_name,))
            if row is None:
                raise ValueError(f"contract dataset not found: {ds_name!r}")
            frame = self.load_frame(int(row["id"]))
            if frame.empty:
                raise ValueError(f"contract dataset {ds_name!r} has no bars")
            frames.append(frame)
            labels.append(label)
            ids.append(int(row["id"]))

        series = build_continuous(frames, contract_labels=labels, method=method)
        artifact = series.artifact_summary()

        first = self.get_dataset(ids[0]) or {}
        prov = Provenance(
            source="continuous_splice",
            symbol=symbol.upper(),
            asset_class="futures",
            interval=interval,
            provider=", ".join(f"dataset:{i}" for i in ids),
            adapter_version="continuous-1",
            coverage_start=str(series.frame["ts"].iloc[0]),
            coverage_end=str(series.frame["ts"].iloc[-1]),
            row_count=len(series.frame),
            completeness=1.0,
            license="Derived from the source contract datasets; see each one.",
            limitations=(
                f"Continuous series built by '{method}' from {len(labels)} "
                f"contracts ({', '.join(labels)}). Levels are synthetic for "
                "back-adjusted methods; only the within-contract price action is "
                "real. Roll artifact is recorded in extras. Verify roll dates "
                "against the exchange before execution."),
            corporate_action=f"roll_adjusted:{method}",
            version="continuous-1",
        )
        extras = {"quality": {}, "continuous": artifact,
                  "source_datasets": ids, "contracts": labels,
                  "session": first.get("session")}
        md = MarketData(frame=series.frame, provenance=prov, extras=extras)
        dataset_id = self.store(name, md)
        return {"dataset_id": dataset_id, "name": name, "method": method,
                "contracts": labels, "rolls": artifact["rolls"],
                "rows": len(series.frame)}


    def load_frame(self, dataset_id: int):
        import pandas as pd

        rows = self.db.query(
            "SELECT ts, open, high, low, close, volume, vwap, transactions, "
            "benchmark_close, sector_close, float, premarket_volume "
            "FROM bars WHERE dataset_id=? ORDER BY ts",
            (dataset_id,),
        )
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame([dict(r) for r in rows])
        # Drop auxiliary columns that are entirely null so feature functions
        # that probe for them behave as if the column were absent.
        for col in ("benchmark_close", "sector_close", "float", "premarket_volume",
                    "vwap", "transactions"):
            if col in df.columns and df[col].isna().all():
                df = df.drop(columns=[col])
        return df

    def list_datasets(self) -> list[dict]:
        rows = self.db.query(
            "SELECT id, name, symbol, asset_class, source, provider, adapter_version, "
            "interval, session, row_count, missing_bars, completeness, license, "
            "limitations, warnings, corporate_action, coverage_start, coverage_end, "
            "requested_start, requested_end, raw_hash, normalized_hash, "
            "retrieved_at, fetched_at FROM datasets ORDER BY fetched_at DESC"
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
        try:
            import yfinance  # noqa: F401
            yf_ok = True
        except Exception:
            yf_ok = False
        status.append({
            "source": "yfinance",
            "available": yf_ok and http_ok,
            "requires_credentials": False,
            "note": ("Free Yahoo data (equities + index futures, daily and "
                     "intraday, optional float/premarket). Unofficial, no SLA; "
                     "private research use only. Install with `pip install yfinance`."),
        })
        from pal.data.source_status import credential_report

        reported = {row["source"]: row for row in credential_report()["sources"]}
        alpaca = reported["alpaca"]
        status.append({
            "source": "alpaca",
            "available": http_ok and alpaca_configured(),
            "requires_credentials": True,
            "missing_credentials": list(alpaca["missing_credentials"]),
            "note": alpaca["note"],
        })
        finnhub = reported["finnhub_free"]
        status.append({
            "source": "finnhub_free",
            "available": http_ok and not finnhub["missing_credentials"],
            "requires_credentials": True,
            "missing_credentials": list(finnhub["missing_credentials"]),
            "note": finnhub["note"],
        })
        return status

