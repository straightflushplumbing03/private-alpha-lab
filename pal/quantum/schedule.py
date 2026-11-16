"""Cron-friendly discovery run.

    python -m pal.quantum.schedule --dry-run
    python -m pal.quantum.schedule --dataset 3
    python -m pal.quantum.schedule --fetch --symbol QQQ --interval 5m

The process does not prompt and does not submit orders. ``--fetch`` uses the
free Yahoo adapter only. Paid adapters are refused.
"""
from __future__ import annotations

import argparse
import json
import sys

from pal.config import assert_research_only, load_settings
from pal.db import Database
from pal.quantum.service import QuantumService

_FREE_ADAPTERS = {"yfinance", "synthetic", "stooq", "csv"}


def run_scheduled(db: Database, args) -> dict:
    assert_research_only()
    svc = QuantumService(db)
    if args.dry_run:
        return {
            "live_trading": False,
            "dry_run": True,
            "dataset": args.dataset,
            "fetch": bool(args.fetch),
            "symbol": args.symbol,
            "interval": args.interval,
            "note": "Dry run. No search was started and no order was sent.",
        }
    dataset_id = args.dataset
    if args.fetch:
        if args.adapter not in _FREE_ADAPTERS:
            raise ValueError(
                f"{args.adapter} is not a free adapter. This schedule does not buy data."
            )
        from pal.api.services import ResearchService
        fetched = ResearchService(db).fetch_dataset(
            adapter=args.adapter, symbol=args.symbol, interval=args.interval,
            start=args.start, end=args.end,
            name=f"{args.adapter}:{args.symbol}:{args.interval}",
        )
        dataset_id = int(fetched["dataset_id"])
    if not dataset_id:
        return {
            "live_trading": False,
            "status": "idle",
            "note": "No dataset was named. Pass --dataset or --fetch. Nothing was searched.",
        }
    result = svc.discover(
        int(dataset_id), permutations=args.permutations, allow_large=True)
    svc.refresh_forward(dataset_id=int(dataset_id))
    result["live_trading"] = False
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pal.quantum.schedule")
    parser.add_argument("--dataset", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--permutations", type=int, default=5)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--adapter", default="yfinance")
    parser.add_argument("--symbol", default="QQQ")
    parser.add_argument("--interval", default="5m")
    parser.add_argument("--start", default="2026-09-01")
    parser.add_argument("--end", default="2026-11-17")
    args = parser.parse_args(argv)
    settings = load_settings()
    assert_research_only()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    try:
        out = run_scheduled(db, args)
    except Exception as exc:
        print(json.dumps({
            "live_trading": False,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }), file=sys.stderr)
        return 1
    # Drop the full trial payload if a caller forgot to remove it.
    out.pop("trials", None)
    print(json.dumps(out, default=str))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
