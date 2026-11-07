"""Run a small end-to-end smoke test and print a machine-readable summary.

Used by CI and as a quick local sanity check. Exits non-zero on failure.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pal.api.services import ResearchService  # noqa: E402
from pal.db import Database  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pal-smoke-"))
    db = Database(tmp / "smoke.sqlite3")
    db.initialize()
    svc = ResearchService(db)

    ds = svc.fetch_dataset(adapter="synthetic", symbol="MNQ", interval="5m",
                           start="2024-01-01", end="2024-03-01")
    campaign = svc.run_campaign(dataset_id=ds["dataset_id"], include_generated=True)
    patterns = svc.discover_patterns(dataset_id=ds["dataset_id"], horizon=3)
    paper = svc.run_paper(dataset_id=ds["dataset_id"], strategy_key="fut_vwap_reversion")
    rank = svc.ranking()

    summary = {
        "dataset_rows": ds["provenance"]["row_count"],
        "source": ds["provenance"]["source"],
        "candidates_evaluated": campaign["n_candidates"],
        "experiments_stored": svc.experiments.counts()["total"],
        "single_features_found": len(patterns["single_features"]),
        "combinations_found": len(patterns["combinations"]),
        "paper_run": paper["run_id"],
        "paper_closed_trades": paper["closed_trades"],
        "ranked": len(rank["ranked"]),
        "validated": len(rank["validated"]),
        "live_trading": False,
    }
    print(json.dumps(summary, indent=2))
    assert summary["experiments_stored"] == summary["candidates_evaluated"]
    assert summary["live_trading"] is False
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
