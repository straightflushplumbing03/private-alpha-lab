"""Ingestion orchestration and the manifest of every ingestion attempt.

Every write of external data into the platform goes through :class:`DataIngestor`
so that a single, append-only ``ingestion_runs`` record exists for each attempt.
The manifest is deliberately complete, not just for successes:

* a **failed** fetch is recorded with its error, so "we tried and the source had
  nothing" is distinguishable from "we never tried";
* a **successful** fetch records the dataset id, row count, coverage window and
  the content checksum, so a downstream result can be traced to the exact bytes.

The ingestor never invents data. When a source returns nothing it records the
failure and raises, so a caller cannot mistake an empty result for a real one.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone

from pal.data.edgar_universe import EdgarUniverseSource
from pal.data.security_master import SecurityMaster
from pal.data.service import MarketDataService
from pal.data.universe import Universe
from pal.db import Database


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class IngestionManifest:
    """Append-only record of ingestion attempts."""

    def __init__(self, db: Database):
        self.db = db

    @contextmanager
    def run(self, *, source: str, operation: str, request: dict | None = None):
        """Context manager that always writes a terminal status.

        On success the caller sets ``handle.rows_written`` etc.; on an exception
        the run is marked ``failed`` with the error text and the exception is
        re-raised, so a failure is recorded and never silently swallowed.
        """
        started = _now()
        self.db.execute(
            "INSERT INTO ingestion_runs (started_at, source, operation, request_json, "
            "status) VALUES (?,?,?,?, 'running')",
            (started, source, operation, json.dumps(request or {}, sort_keys=True)))
        row = self.db.query_one("SELECT MAX(id) AS id FROM ingestion_runs")
        handle = _RunHandle(self.db, int(row["id"]))
        try:
            yield handle
        except Exception as exc:  # noqa: BLE001 - recorded then re-raised
            handle.fail(f"{type(exc).__name__}: {exc}")
            raise
        else:
            handle.finish()

    def recent(self, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def failures(self, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM ingestion_runs WHERE status='failed' ORDER BY id DESC LIMIT ?",
            (limit,))
        return [dict(r) for r in rows]

    def summary(self) -> dict:
        rows = self.db.query(
            "SELECT status, COUNT(*) AS n FROM ingestion_runs GROUP BY status")
        by_status = {r["status"]: r["n"] for r in rows}
        by_source = self.db.query(
            "SELECT source, COUNT(*) AS n, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed "
            "FROM ingestion_runs GROUP BY source ORDER BY n DESC")
        return {"by_status": by_status,
                "by_source": [dict(r) for r in by_source],
                "total": sum(by_status.values())}


class _RunHandle:
    def __init__(self, db: Database, run_id: int):
        self.db = db
        self.run_id = run_id
        self.rows_written = 0
        self.dataset_id: int | None = None
        self.checksum: str | None = None
        self.coverage_start: str | None = None
        self.coverage_end: str | None = None
        self.notes: str | None = None
        self._terminal = False

    def _terminate(self, status: str, error: str | None = None) -> None:
        if self._terminal:
            return
        self._terminal = True
        self.db.execute(
            "UPDATE ingestion_runs SET finished_at=?, status=?, rows_written=?, "
            "dataset_id=?, checksum=?, coverage_start=?, coverage_end=?, error=?, "
            "notes=? WHERE id=?",
            (_now(), status, self.rows_written, self.dataset_id, self.checksum,
             self.coverage_start, self.coverage_end, error, self.notes, self.run_id))

    def finish(self) -> None:
        self._terminate("success")

    def fail(self, error: str) -> None:
        self._terminate("failed", error=error)


class DataIngestor:
    """High-level ingestion used by the CLI and the API."""

    def __init__(self, db: Database):
        self.db = db
        self.data = MarketDataService(db)
        self.universe = Universe(db)
        self.master = SecurityMaster(db)
        self.manifest = IngestionManifest(db)
        self.edgar = EdgarUniverseSource()

    # -- OHLCV -----------------------------------------------------------
    def ingest_ohlcv(self, *, adapter: str, symbol: str, interval: str,
                     start: str, end: str, name: str | None = None,
                     est_cost_usd: float = 0.0, **adapter_kwargs) -> dict:
        """Fetch and store one OHLCV series, recording the attempt."""
        request = {"adapter": adapter, "symbol": symbol, "interval": interval,
                   "start": start, "end": end, "name": name}
        with self.manifest.run(source=adapter, operation="ohlcv",
                               request=request) as run:
            dataset_id, md = self.data.fetch_and_store(
                adapter, symbol, interval=interval, start=start, end=end,
                dataset_name=name, est_cost_usd=est_cost_usd, **adapter_kwargs)
            prov = md.provenance
            run.dataset_id = dataset_id
            run.rows_written = prov.row_count
            run.checksum = prov.content_hash or prov.normalized_hash
            run.coverage_start = prov.coverage_start
            run.coverage_end = prov.coverage_end
            run.notes = f"{prov.asset_class} {prov.session}"
            return {"dataset_id": dataset_id,
                    "provenance": prov.to_dict(),
                    "quality": md.extras.get("quality", {}),
                    "run_id": run.run_id}

    def ingest_many(self, specs: list[dict]) -> dict:
        """Ingest a list of OHLCV specs; a failure in one does not stop the rest.

        Returns successes and failures separately so a partial batch is visible
        and the failed attempts remain in the manifest.
        """
        ok, failed = [], []
        for spec in specs:
            try:
                res = self.ingest_ohlcv(**spec)
                ok.append({"symbol": spec.get("symbol"), **res})
            except Exception as exc:  # noqa: BLE001 - per-item isolation
                failed.append({"symbol": spec.get("symbol"),
                               "error": f"{type(exc).__name__}: {exc}"})
        return {"requested": len(specs), "succeeded": len(ok),
                "failed": len(failed), "results": ok, "failures": failed}

    # -- universe --------------------------------------------------------
    def ingest_universe_csv(self, path: str) -> dict:
        with self.manifest.run(source="csv", operation="universe_csv",
                               request={"path": path}) as run:
            out = self.universe.load_csv(path)
            run.rows_written = out["inserted"]
            run.notes = f"inactive_rows={out['inactive_rows']}"
            return {**out, "run_id": run.run_id}

    def ingest_edgar_ciks(self, ciks: list[int]) -> dict:
        with self.manifest.run(source="sec_edgar", operation="edgar_ciks",
                               request={"ciks": ciks}) as run:
            entities = self.edgar.entities(ciks, progress=False)
            rows = self.edgar.membership_rows(entities)
            inserted = self.universe.add_many(rows)
            # Mirror the same identities into the security master so a symbol
            # resolves to the right company with its full ticker/name history.
            for e in entities:
                self.master.record_entity(
                    cik=e.cik, entity_name=e.name, exchange=e.exchange,
                    security_type="equity", ticker=e.ticker,
                    former_names=e.former_names,
                    effective_from=e.first_filing,
                    effective_to=None if e.is_current else e.last_filing,
                    source="sec_edgar")
            inactive = [e for e in entities if e.is_inactive]
            run.rows_written = inserted
            run.notes = (f"active={len(entities) - len(inactive)} "
                         f"inactive={len(inactive)}")
            return {
                "source": "sec_edgar",
                "entities": len(entities),
                "rows_inserted": inserted,
                "active_filers": len(entities) - len(inactive),
                "inactive_filers": len(inactive),
                "inactive_examples": [
                    {"cik": e.cik, "name": e.name,
                     "last_filing": e.last_filing, "former_names": len(e.former_names)}
                    for e in inactive[:10]
                ],
                "skipped_no_filing_date": len(entities) - len(rows),
                "run_id": run.run_id,
                "note": ("EDGAR covers delisted, bankrupt, acquired and renamed "
                         "companies. It provides identity and filing activity, NOT "
                         "prices: this platform does not fabricate OHLCV for names "
                         "without a price source."),
            }

    def ingest_edgar_ticker_map(self, *, as_of: str) -> dict:
        with self.manifest.run(source="sec_edgar", operation="edgar_ticker_map",
                               request={"as_of": as_of}) as run:
            out = self.edgar.load_ticker_map_into(self.master, as_of=as_of)
            run.rows_written = out["securities_written"]
            run.notes = "current identity snapshot"
            return {**out, "run_id": run.run_id}

    def ingest_edgar_index(self, year: int, quarter: int, *,
                           seed_membership: bool = False,
                           max_ciks: int = 0) -> dict:
        """Read a quarter's filer index; optionally seed point-in-time rows.

        Reading the index alone records coverage (how many filers, how many
        distinct CIKs, including companies that no longer exist). Seeding
        membership writes a filing-activity row per distinct CIK with the
        quarter's date as the effective date — useful as a coarse point-in-time
        grid, and honestly labelled as filing activity, not price coverage.
        """
        request = {"year": year, "quarter": quarter,
                   "seed_membership": seed_membership, "max_ciks": max_ciks}
        with self.manifest.run(source="sec_edgar", operation="edgar_index",
                               request=request) as run:
            filers = self.edgar.quarter_index(year, quarter)
            distinct = {}
            for f in filers:
                distinct.setdefault(f["cik"], f["date"])
            run.rows_written = len(filers)
            out = {"quarter": f"{year}Q{quarter}", "filers": len(filers),
                   "distinct_ciks": len(distinct)}
            if seed_membership:
                ciks = sorted(distinct)[:max_ciks] if max_ciks else sorted(distinct)
                rows = [{"symbol": f"CIK{cik:010d}", "effective_from": distinct[cik],
                         "effective_to": None, "reason": "sec_filer_quarter",
                         "source": "sec_edgar", "cik": cik,
                         "security_type": "equity"} for cik in ciks]
                out["membership_rows"] = self.universe.add_many(rows)
                out["seeded_ciks"] = len(ciks)
                run.rows_written = out["membership_rows"]
            run.notes = f"filers={len(filers)} distinct_ciks={len(distinct)}"
            return {**out, "run_id": run.run_id}

    # -- continuous futures ---------------------------------------------
    def build_continuous(self, *, name: str, symbol: str,
                         contracts: list[tuple[str, str]], method: str = "back_ratio",
                         interval: str = "1d") -> dict:
        request = {"name": name, "symbol": symbol,
                   "contracts": [f"{a}:{b}" for a, b in contracts],
                   "method": method, "interval": interval}
        with self.manifest.run(source="continuous_splice",
                               operation="continuous", request=request) as run:
            out = self.data.build_continuous_dataset(
                name=name, symbol=symbol, contracts=contracts, method=method,
                interval=interval)
            run.dataset_id = out["dataset_id"]
            run.rows_written = out["rows"]
            run.notes = f"{method} from {len(contracts)} contracts"
            return {**out, "run_id": run.run_id}
