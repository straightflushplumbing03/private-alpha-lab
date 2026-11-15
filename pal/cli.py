"""Command-line interface.

Examples
--------
    python -m pal.cli init
    python -m pal.cli create-user --email me@example.com --password '...'
    python -m pal.cli fetch --adapter synthetic --symbol MNQ --interval 5m \
        --start 2024-01-01 --end 2024-06-01
    python -m pal.cli campaign --dataset 1
    python -m pal.cli patterns --dataset 1
    python -m pal.cli paper --dataset 1 --strategy fut_vwap_reversion
    python -m pal.cli rank
    python -m pal.cli backup
    python -m pal.cli serve
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys

from pal.api.services import ResearchService
from pal.config import assert_research_only, load_settings
from pal.db import Database
from pal.db.backup import backup as db_backup
from pal.db.backup import list_backups, verify_latest
from pal.security.auth import AuthService


def _db() -> Database:
    settings = load_settings()
    assert_research_only()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    return db


def cmd_init(args) -> int:
    settings = load_settings()
    assert_research_only()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    print(f"initialized database at {settings.resolved_db_path}")
    print(f"data dir: {settings.data_dir}")
    return 0


def cmd_create_user(args) -> int:
    db = _db()
    password = args.password
    if not password:
        password = getpass.getpass("password: ")
        confirm = getpass.getpass("confirm: ")
        if password != confirm:
            print("passwords do not match", file=sys.stderr)
            return 2
    auth = AuthService(db)
    try:
        uid = auth.create_user(args.email, password, role=args.role)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"created user id={uid} email={args.email} role={args.role}")
    return 0


def cmd_fetch(args) -> int:
    db = _db()
    svc = ResearchService(db)
    try:
        out = svc.ingest.ingest_ohlcv(
            adapter=args.adapter, symbol=args.symbol, interval=args.interval,
            start=args.start, end=args.end, name=getattr(args, "name", None),
            include_float=getattr(args, "float", False),
            include_premarket=getattr(args, "premarket", False),
            benchmark=getattr(args, "benchmark", None),
            **({"path": args.path} if getattr(args, "path", None) else {}))
    except Exception as exc:  # recorded in the manifest, surfaced here
        print(f"fetch failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


def cmd_campaign(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.run_campaign(dataset_id=args.dataset,
                           include_generated=not args.no_generated,
                           quantile=args.quantile)
    for r in out["results"]:
        if r.get("status") == "failed":
            print(f"{r['strategy_key'][:42]:42s} {'failed':14s} {r.get('error', '')[:60]}")
            continue
        m = r["in_sample"]
        oos = r["out_of_sample"]
        print(f"{r['strategy_key'][:42]:42s} {r['status']:14s} "
              f"trades={m['trades']:4d} oos={oos['trades']:4d} "
              f"exp={m['expectancy']:+.4f} dsr={r['deflated']['dsr']:.3f}")
    print(f"\n{out['n_candidates']} candidates evaluated; all records stored.")
    return 0



def cmd_experiment(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.run_single_experiment(dataset_id=args.dataset, strategy_key=args.strategy)
    print(json.dumps({k: out[k] for k in
                      ("run_id", "strategy_key", "status", "in_sample",
                       "out_of_sample", "deflated")}, indent=2))
    return 0


def cmd_patterns(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.discover_patterns(dataset_id=args.dataset, horizon=args.horizon,
                                quantile=args.quantile)
    print("Top single features:")
    for s in out["single_features"][:10]:
        print(f"  {s['feature']:22s} {s['condition']:>14s} n={s['n']:5d} "
              f"lift={s['lift']:+.5f} p_adj={s['p_adjusted']:.4f}")
    print("\nTop combinations:")
    for c in out["combinations"][:10]:
        print(f"  {str(c['features']):46s} n={c['n']:5d} "
              f"lift={c['lift']:+.5f} p_adj={c['p_adjusted']:.4f}")
    print("\nComparison:", json.dumps(out["comparison"], indent=2))
    return 0


def cmd_paper(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.run_paper(dataset_id=args.dataset, strategy_key=args.strategy)
    print(json.dumps({"run_id": out["run_id"], "closed_trades": out["closed_trades"],
                      "realized_pnl": out["realized_pnl"],
                      "orders": len(out["orders"])}, indent=2))
    return 0


def cmd_ldms(args) -> int:
    db = _db()
    svc = ResearchService(db)
    if args.run:
        if not args.dataset:
            print("--run requires --dataset", file=sys.stderr)
            return 2
        out = svc.ldms_run_campaign(
            dataset_id=args.dataset, asset_class=args.asset_class,
            families=args.family, include_ablations=args.ablations,
            notes="ldms cli campaign")
        if args.json:
            print(json.dumps(out, indent=2))
            return 0
        print(f"LDMS campaign: {out.get('n_candidates', 0)} candidates on dataset "
              f"{args.dataset} ({out.get('asset_class')})")
        for r in out.get("results", []):
            m = r.get("in_sample") or {}
            oos = r.get("out_of_sample") or {}
            print(f"  {r['strategy_key'][:52]:52s} status={r['status']:14s} "
                  f"is_trades={m.get('trades', 0):3d} oos_trades={oos.get('trades', 0):3d} "
                  f"robust={(r.get('robustness') or {}).get('verdict')}")
        return 0
    if args.journal:
        if not args.dataset:
            print("--journal requires --dataset", file=sys.stderr)
            return 2
        out = svc.ldms_journal_signals(dataset_id=args.dataset, families=args.family)
        if args.json:
            print(json.dumps(out, indent=2))
            return 0
        print(f"LDMS journal: recorded={out.get('recorded', 0)} "
              f"taken={out.get('taken', 0)} skipped={out.get('skipped', 0)}")
        for s in out.get("strategies", []):
            print(f"  {s['strategy_key'][:52]:52s} recorded={s['recorded']:4d} "
                  f"taken={s['taken']:4d} skipped={s['skipped']:4d}")
        print("Skipped setups are kept on purpose: they show why the risk rules "
              "rejected a setup.")
        return 0
    if args.glossary:
        from pal.ldms.glossary import glossary
        g = glossary()
        if args.json:
            print(json.dumps(g, indent=2))
            return 0
        print("Verified terms:")
        for k, v in g["verified"].items():
            print(f"  {k:18s} {v}")
        print("\nUnverified abbreviations (meaning not invented):")
        for k, v in g["unverified"].items():
            print(f"  {k:18s} {v}")
        return 0
    if args.variants:
        out = svc.ldms()["variants"]
        if args.json:
            print(json.dumps(out, indent=2))
            return 0
        print(f"LDMS variants: {out['count']}")
        for fam, label in out["families"].items():
            print(f"\n{label}")
            for v in out["variants"]:
                if v["family"] == fam:
                    print(f"  {v['key']:52s} {'L' if v['direction'] > 0 else 'S'} "
                          f"{v['entry_model']:12s} RR>={v['min_reward_risk']}")
        return 0
    if args.map or args.environment or args.score:
        if not args.dataset:
            print("--map/--environment/--score require --dataset", file=sys.stderr)
            return 2
        if args.map:
            out = svc.ldms(dataset_id=args.dataset)["live_map"]
        elif args.environment:
            out = svc.ldms(dataset_id=args.dataset)["environment"]
        else:
            out = svc.ldms(dataset_id=args.dataset)["score"]
        print(json.dumps(out, indent=2))
        return 0
    # default: status overview
    out = svc.ldms(dataset_id=args.dataset)
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print(f"LDMS status: {out['status']['mode']} (live_trading={out['status']['live_trading']})")
    print(f"variants: {out['variants']['count']}")
    print(f"experiments: {out['experiments']['total']} "
          f"(OOS-positive: {out['experiments']['out_of_sample_positive']})")
    print(f"paper runs: {out['paper']['count']}")
    if out["environment"].get("available"):
        print(f"environment: {out['environment']['environment']} -> "
              f"{out['environment']['decision']}")
    if out["score"].get("available"):
        print(f"latest setup score: {out['score']['total']} ({out['score']['classification']})")
    return 0


def cmd_scan(args) -> int:
    """Rank stored equities. Research only: this command does not place orders."""
    from pathlib import Path

    from pal.scanner import ScannerConfig

    db = _db()
    svc = ResearchService(db)
    if args.preset:
        try:
            config = ScannerConfig.preset(args.preset)
        except KeyError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        config = ScannerConfig.from_env()
    if args.config:
        config = config.overridden(
            json.loads(Path(args.config).read_text(encoding="utf-8"))
        )
    symbols = None
    if args.symbols:
        symbols = [part.strip() for part in args.symbols.split(",") if part.strip()]
    out = svc.scan_market(
        config=config,
        symbols=symbols,
        dataset_ids=args.dataset,
        as_of=args.as_of,
        universe_as_of=args.universe_as_of,
        save=bool(args.save),
        preset=args.preset,
    )
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print(out["universe_note"])
    saved = f"  saved {out['scan_id']}" if out.get("scan_id") else ""
    print(f"scanned {out['n_symbols']} symbols; eligible {out['n_eligible']}; "
          f"degraded {out['n_degraded']} ({out['status']}){saved}")
    for row in out["results"][: args.top]:
        flag = "eligible" if row["eligible"] else "excluded"
        if row.get("degraded"):
            flag += "+degraded"
        missing = ",".join(row.get("missing_inputs") or []) or "-"
        print(f"{row['rank']:3d}  {row['score']:8.2f}  {row['symbol']:<8}  "
              f"{flag:<18}  {missing}")
    return 0


def cmd_scan_history(args) -> int:
    """List saved scans. Research history only; nothing here is an order."""
    db = _db()
    svc = ResearchService(db)
    try:
        out = svc.scan_history(limit=args.limit, scan_id=args.scan_id)
    except KeyError:
        print("scan not found", file=sys.stderr)
        return 1
    if args.json or args.scan_id:
        print(json.dumps(out, indent=2))
        return 0
    for row in out["scans"]:
        print(f"{row['scan_id']}  {row['status']:<9}  "
              f"eligible={row['n_eligible']}/{row['n_symbols']}  "
              f"degraded={row['n_degraded']}  preset={row['preset'] or '-'}")
    return 0


def cmd_screen(args) -> int:
    """Screen loaded datasets against a universe preset or explicit criteria."""
    svc = ResearchService(_db())
    criteria = None
    if args.criteria:
        try:
            criteria = json.loads(args.criteria)
        except json.JSONDecodeError as exc:
            print(f"--criteria must be JSON: {exc}", file=sys.stderr)
            return 2
    if not args.preset and not criteria:
        print("screen needs --preset or --criteria", file=sys.stderr)
        return 2
    try:
        out = svc.screen(preset=args.preset, criteria=criteria,
                         symbols=args.symbol, dataset_ids=args.dataset,
                         record=not args.no_record, notes=args.notes)
    except (ValueError, KeyError) as exc:
        print(f"screen failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(out, indent=2))
        return 0

    c = out["counts"]
    print(f"screen status: {out['status']}  "
          f"(screened {c['screened']}, matched {c['matched']}, "
          f"degraded {c['degraded']}, rejected {c['rejected']})")
    if out.get("preset"):
        print(f"preset: {out['preset']}")
    if out["matched"]:
        print("\nmatched:")
        for r in out["matched"]:
            print(f"  {r['symbol']:10s} close={r['close']} as_of={r['as_of']}")
    if out["degraded"]:
        print("\ndegraded (cannot be fully evaluated — NOT a match):")
        for r in out["degraded"]:
            print(f"  {r['symbol']:10s} missing: {','.join(r['missing_features'])}")
    for note in out["notes"]:
        print(f"note: {note}")
    if out.get("scan_id"):
        print(f"\nrecorded as {out['scan_id']}")
    return 0


def cmd_screen_history(args) -> int:
    """Show recorded declarative screens. Research history only."""
    svc = ResearchService(_db())
    out = svc.screen_history(limit=args.limit)
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    if not out["scans"]:
        print("no screens recorded yet")
    for s in out["scans"]:
        counts = s.get("counts") or {}
        print(f"{s['created_at']}  {s['scan_id']}  preset={s.get('preset')}  "
              f"status={s['status']}  matched={counts.get('matched')}  "
              f"degraded={counts.get('degraded')}")
    print(f"\npresets: {', '.join(out['presets'])}")
    return 0


def cmd_pit(args) -> int:
    """List or build free point-in-time universe sources."""
    svc = ResearchService(_db())

    if args.list:
        for s in svc.pit_sources():
            lic = s["license"] or "NONE (not redistributable)"
            flag = "usable" if s["redistributable"] else "REFUSED by default"
            print(f"{s['key']:26s} [{flag}]  license={lic}")
            print(f"    {s['title']}")
            print(f"    {s['page']}")
            print(f"    coverage: {s['coverage']}")
            print(f"    limits:   {s['limitations']}")
        return 0

    try:
        out = svc.build_pit_universe(sources=args.source, cache_dir=args.cache_dir,
                                     export_csv=args.export_csv,
                                     allow_unlicensed=args.allow_unlicensed)
    except (ValueError, OSError) as exc:
        print(f"PIT build failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(out, indent=2))
        return 0

    for s in out["sources"]:
        print(f"{s['source']:26s} parsed={s['parsed_rows']:5d} license={s['license']}")
    for r in out["refused"]:
        print(f"refused {r['source']}: {r['reason']}")
    m = out["merge"]
    print(f"\nmerge: {m['windows_before']} source windows -> {m['windows_after']} "
          f"(collapsed {m['collapsed']}), inserted {m['inserted']}, "
          f"skipped {m['skipped_existing']}")
    if m["conflicts"]:
        print(f"source conflicts (end-date disagreements): {len(m['conflicts'])}")
    t = out["totals"]
    print(f"totals: rows={t['membership_rows']} symbols={t['distinct_symbols']} "
          f"delisted_rows={t['delisted_rows']} with_cik={t['rows_with_cik']}")
    print(f"ticker reuse: {out['ticker_reuse']['reused_symbols']} symbols span >1 window")
    for g in out["gaps"]:
        print(f"gap: {g}")
    if args.enrich_cik:
        try:
            e = svc.enrich_pit_cik()
        except Exception as exc:  # noqa: BLE001 - reported, not fatal
            print(f"CIK enrichment failed: {exc}", file=sys.stderr)
            return 1
        print(f"\nCIK enrichment: candidates={e['candidates']} enriched={e['enriched']} "
              f"unmatched={e['unmatched']}")
        print(f"note: {e['note']}")
    return 0



def cmd_rank(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.ranking(limit=args.limit)
    for r in out["ranked"]:
        print(f"{r['score']:6.2f}  {r['strategy_key'][:44]:44s} {','.join(r['flags'])}")
    print(f"\nvalidated (OOS-supported, no disqualifying flag): {len(out['validated'])}")
    return 0


def cmd_forward(args) -> int:
    db = _db()
    svc = ResearchService(db)
    out = svc.run_forward_observation(dataset_id=args.dataset, strategy_key=args.strategy)
    print(json.dumps({"run_id": out["run_id"], "mode": out["mode"],
                      "label": out["label"],
                      "hypothetical_pnl": out["hypothetical_pnl"],
                      "signals": len(out["observations"])}, indent=2))
    return 0


def cmd_history(args) -> int:
    db = _db()
    svc = ResearchService(db)
    counts = svc.experiments.counts()
    print("experiment counts:", json.dumps(counts, indent=2))
    print("search history (strategy, version, status, n):")
    for row in svc.search_history():
        print(f"  {row['strategy_key'][:40]:40s} v{row['strategy_version']:<3d} "
              f"{row['status']:12s} n={row['n']}")
    return 0


def cmd_invalidate(args) -> int:
    db = _db()
    svc = ResearchService(db)
    try:
        out = svc.invalidate_experiment(args.run_id, args.reason)
    except KeyError:
        print("experiment not found", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


def cmd_budget(args) -> int:
    db = _db()
    svc = ResearchService(db)
    print(json.dumps(svc.provider_budget(), indent=2))
    return 0



def cmd_backup(args) -> int:
    settings = load_settings()
    db = Database(settings.resolved_db_path)
    if not settings.resolved_db_path.exists():
        print("no database to back up", file=sys.stderr)
        return 1
    path = db_backup(settings.resolved_db_path, settings.backups_dir, keep=args.keep)
    print(f"backup written: {path}")
    for b in list_backups(settings.backups_dir):
        print(f"  {b['path']} ({b['size']} bytes, {b['modified']})")
    check = verify_latest(settings.backups_dir)
    print(f"verify: {'OK' if check['ok'] else 'FAILED'} "
          f"{check.get('integrity', check.get('error', ''))}")
    return 0 if check["ok"] else 1


def cmd_futures(args) -> int:
    """Show contract specifications and the roll schedule for a root."""
    from datetime import date
    from pal.data.futures import CONTRACTS, contract_for, roll_schedule

    if args.root:
        c = contract_for(args.root)
        if c is None:
            print(f"no contract spec recorded for {args.root}", file=sys.stderr)
            return 1
        out = {"contract": c.to_dict()}
        if args.start and args.end:
            out["roll_schedule"] = roll_schedule(
                c.root, date.fromisoformat(args.start), date.fromisoformat(args.end))
        print(json.dumps(out, indent=2))
        return 0
    print(json.dumps({k: v.to_dict() for k, v in CONTRACTS.items()}, indent=2))
    return 0


def cmd_lookahead(args) -> int:
    """Audit the feature library for look-ahead leakage on a real dataset."""
    from pal.backtest.lookahead import audit_features

    svc = ResearchService(_db())
    frame = svc.data.load_frame(args.dataset)
    report = audit_features(frame)
    print(json.dumps({k: report[k] for k in
                      ("features_checked", "clean", "features_skipped", "leaks")},
                     indent=2))
    return 0 if report["clean"] else 1


def cmd_universe(args) -> int:
    """Load, inspect or validate point-in-time universe membership."""
    svc = ResearchService(_db())
    universe = svc.universe

    if args.edgar:
        from pal.data.edgar_universe import EdgarError, EdgarUniverseSource
        ciks = [int(c) for c in args.edgar.split(",") if c.strip()]
        src = EdgarUniverseSource(cache_dir=args.cache_dir)
        try:
            out = src.load_into(universe, ciks, progress=True)
        except EdgarError as exc:
            print(f"edgar import failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2))
        print(f"note: {universe.coverage_note()}")
        return 0

    if args.edgar_index:
        year, quarter = (int(x) for x in args.edgar_index.split(":"))
        from pal.data.edgar_universe import EdgarError, EdgarUniverseSource
        src = EdgarUniverseSource(cache_dir=args.cache_dir)
        try:
            filers = src.quarter_index(year, quarter)
        except EdgarError as exc:
            print(f"edgar index failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"quarter": f"{year}Q{quarter}",
                          "filers": len(filers),
                          "distinct_ciks": len({f['cik'] for f in filers}),
                          "note": "Filer activity for the quarter, including "
                                  "companies that no longer exist. Fetch each "
                                  "CIK with --edgar to record point-in-time rows."},
                         indent=2))
        return 0

    if args.validate:
        report = universe.validate()
        print(json.dumps(report, indent=2))
        return 0 if report["clean"] else 1

    if args.coverage:
        print(json.dumps(universe.coverage_stats(), indent=2))
        return 0

    if args.export_csv:
        n = universe.export_csv(args.export_csv)
        print(json.dumps({"exported": n, "path": args.export_csv}, indent=2))
        return 0

    if args.csv:
        try:
            out = universe.load_csv(args.csv)
        except (ValueError, OSError) as exc:
            print(f"universe import failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2))
        print(f"note: {universe.coverage_note()}")
        return 0

    if args.as_of:
        members = universe.as_of(args.as_of)
        print(json.dumps({"as_of": args.as_of, "count": len(members),
                          "symbols": members}, indent=2))
        return 0

    print(universe.export())
    print(f"note: {universe.coverage_note()}")
    return 0


def cmd_continuous(args) -> int:
    """Splice stored per-contract datasets into a continuous futures series."""
    svc = ResearchService(_db())
    contracts = []
    for spec in args.contract:
        if ":" not in spec:
            print(f"contract spec must be DATASET:LABEL, got {spec!r}", file=sys.stderr)
            return 2
        ds_name, label = spec.split(":", 1)
        contracts.append((ds_name.strip(), label.strip()))
    try:
        out = svc.ingest.build_continuous(
            name=args.name, symbol=args.symbol, contracts=contracts,
            method=args.method, interval=args.interval)
    except ValueError as exc:
        print(f"continuous build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    print("note: back-adjusted levels are synthetic; originals are preserved in "
          "their own datasets and the roll artifact is recorded in provenance.")
    return 0


def cmd_identity(args) -> int:
    """Security master: build from EDGAR, inspect coverage, resolve a symbol."""
    svc = ResearchService(_db())
    if args.build_ticker_map:
        try:
            out = svc.ingest.ingest_edgar_ticker_map(as_of=args.as_of)
        except Exception as exc:
            print(f"identity build failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2))
        return 0
    if args.edgar_ciks:
        ciks = [int(c) for c in args.edgar_ciks.split(",") if c.strip()]
        try:
            out = svc.ingest.ingest_edgar_ciks(ciks)
        except Exception as exc:
            print(f"edgar import failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2))
        return 0
    if args.resolve:
        res = svc.resolve_symbol(args.resolve, args.as_of)
        print(json.dumps(res, indent=2) if res else "no binding for that symbol")
        return 0
    if args.cik:
        print(json.dumps({"cik": args.cik,
                          "symbols": svc.master.symbols_for(args.cik),
                          "names": svc.master.names_for(args.cik)}, indent=2))
        return 0
    print(json.dumps(svc.security_master_stats(), indent=2))
    return 0


def cmd_coverage(args) -> int:
    """Report what data is loaded and which capabilities the free sources cannot meet."""
    svc = ResearchService(_db())
    if args.text:
        print(svc.data_coverage_text())
        return 0
    print(json.dumps(svc.data_coverage(), indent=2))
    return 0


def cmd_ingest_history(args) -> int:
    """Show the ingestion manifest: what was attempted, succeeded and failed."""
    svc = ResearchService(_db())
    print(json.dumps(svc.ingestion_history(limit=args.limit), indent=2))
    return 0


def cmd_intraday_plan(args) -> int:
    """Show the session grid and free-source coverage for an intraday request."""
    svc = ResearchService(_db())
    print(json.dumps(svc.plan_intraday(
        symbol=args.symbol, asset_class=args.asset_class, interval=args.interval,
        start=args.start, end=args.end,
        extended_hours=getattr(args, "premarket", False)), indent=2))
    return 0


def cmd_catalysts(args) -> int:
    """Print catalysts for one or more tickers. Source errors are in the JSON."""
    from datetime import timedelta

    from pal.catalyst.engine import build_default_sources

    tickers = list(args.tickers or [])
    if args.ticker_csv:
        tickers.append(args.ticker_csv)
    if not tickers:
        print("error: pass --ticker or --tickers", file=sys.stderr)
        return 2
    if args.no_edgar and args.no_news and args.no_halts:
        print("error: every source was disabled", file=sys.stderr)
        return 2
    settings = load_settings()
    assert_research_only()
    sources = build_default_sources(settings)
    if args.no_edgar:
        sources = [s for s in sources if s.name != "sec_edgar"]
    if args.no_news:
        sources = [s for s in sources if not str(s.name).endswith("_news")]
    if args.no_halts:
        sources = [s for s in sources if s.name not in {"nasdaq_halts", "nyse_halts"}]
    freshness = timedelta(hours=settings.catalyst_freshness_hours)
    if args.freshness_hours is not None:
        freshness = timedelta(hours=args.freshness_hours)
    db = _db()
    # The service is the shared entry point. Sources are built here so the
    # disable flags stay a CLI concern and still go through ResearchService.
    try:
        out = ResearchService(db).catalysts_for(
            tickers, start=args.start, end=args.end, sources=sources,
            freshness_hours=(freshness.total_seconds() / 3600))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=2))
    if out["errors"] and not out["catalysts"]:
        return 1
    return 0


def cmd_verify(args) -> int:
    """Report platform readiness without claiming anything untested."""
    db = _db()
    svc = ResearchService(db)
    report = {
        "research_only_guard": "passed (assert_research_only() did not abort)",
        "live_trading": False,
        "datasets": len(svc.data.list_datasets()),
        "experiments": svc.experiments.counts(),
        "provider_budget": svc.provider_budget(),
        "universe_note": svc.universe_note(),
        "backup": verify_latest(load_settings().backups_dir),
    }
    print(json.dumps(report, indent=2))
    return 0



def cmd_seed(args) -> int:
    """Load demo datasets so the dashboard is not empty on first run."""
    db = _db()
    svc = ResearchService(db)
    plan = [
        ("synthetic", "MNQ", "5m", "2024-01-01", "2024-06-01"),
        ("synthetic", "ES", "5m", "2024-01-01", "2024-06-01"),
        ("synthetic", "ABCD", "1m", "2024-03-01", "2024-05-01"),
    ]
    for adapter, symbol, interval, start, end in plan:
        out = svc.fetch_dataset(adapter=adapter, symbol=symbol, interval=interval,
                                start=start, end=end)
        print(f"dataset {out['dataset_id']} {symbol} {interval} "
              f"rows={out['provenance']['row_count']}")
    return 0


def cmd_serve(args) -> int:
    from pal.api.app import create_app

    settings = load_settings()
    assert_research_only()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    app = create_app(db, settings)
    print(f"Private Alpha Lab on http://{settings.host}:{settings.port}")
    if settings.auth_required:
        auth = AuthService(db)
        if auth.user_count() == 0:
            print("WARNING: authentication is required but no users exist yet.")
            print("Create one with: python -m pal.cli create-user --email you@example.com")
    app.run(host=settings.host, port=settings.port, debug=settings.debug)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pal", description="Private Alpha Lab research CLI")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="initialize the database").set_defaults(func=cmd_init)

    cu = sub.add_parser("create-user", help="create a researcher account")
    cu.add_argument("--email", required=True)
    cu.add_argument("--password", default="")
    cu.add_argument("--role", default="researcher")
    cu.set_defaults(func=cmd_create_user)

    f = sub.add_parser("fetch", help="fetch and store a dataset")
    f.add_argument("--adapter", required=True,
                   choices=["synthetic", "stooq", "csv", "yfinance", "alpaca"])
    f.add_argument("--symbol", required=True)
    f.add_argument("--interval", default="1d")
    f.add_argument("--start", default="2024-01-01")
    f.add_argument("--end", default="2024-06-01")
    f.add_argument("--name", default=None, help="dataset name (default derived)")
    f.add_argument("--path", default=None,
                   help="csv adapter only: path to the OHLCV file to ingest")
    f.add_argument("--float", action="store_true",
                   help="yfinance only: attach current float")
    f.add_argument("--premarket", action="store_true",
                   help="yfinance only: include extended-hours bars")
    f.add_argument("--benchmark", default=None,
                   help="yfinance only: attach a benchmark close column")
    f.set_defaults(func=cmd_fetch)

    c = sub.add_parser("campaign", help="run a discovery campaign on a dataset")
    c.add_argument("--dataset", type=int, required=True)
    c.add_argument("--quantile", type=float, default=0.8)
    c.add_argument("--no-generated", action="store_true")
    c.set_defaults(func=cmd_campaign)

    e = sub.add_parser("experiment", help="run one strategy against a dataset")
    e.add_argument("--dataset", type=int, required=True)
    e.add_argument("--strategy", required=True)
    e.set_defaults(func=cmd_experiment)

    d = sub.add_parser("patterns", help="run pattern discovery on a dataset")
    d.add_argument("--dataset", type=int, required=True)
    d.add_argument("--horizon", type=int, default=5)
    d.add_argument("--quantile", type=float, default=0.8)
    d.set_defaults(func=cmd_patterns)

    pt = sub.add_parser("paper", help="run a paper-trading simulation")
    pt.add_argument("--dataset", type=int, required=True)
    pt.add_argument("--strategy", required=True)
    pt.set_defaults(func=cmd_paper)

    ld = sub.add_parser("ldms", help="LDMS strategy family: status, map, score, campaign")
    ld.add_argument("--dataset", type=int, help="dataset for the live map and score")
    ld.add_argument("--variants", action="store_true", help="list LDMS variants")
    ld.add_argument("--glossary", action="store_true", help="show the LDMS glossary")
    ld.add_argument("--map", action="store_true", help="show liquidity/FVG/OB map for a dataset")
    ld.add_argument("--environment", action="store_true", help="classify the market environment")
    ld.add_argument("--score", action="store_true", help="score the latest setup")
    ld.add_argument("--run", action="store_true", help="run an LDMS campaign on a dataset")
    ld.add_argument("--journal", action="store_true",
                    help="record every LDMS setup (taken and skipped) for a dataset")
    ld.add_argument("--family", action="append",
                    help="family to run (repeatable); default all three")
    ld.add_argument("--asset-class", help="override the dataset asset class")
    ld.add_argument("--ablations", action="store_true",
                    help="include the single-factor ablation variants")
    ld.add_argument("--json", action="store_true", help="print JSON")
    ld.set_defaults(func=cmd_ldms)

    fw = sub.add_parser("forward", help="run a forward paper observation")
    fw.add_argument("--dataset", type=int, required=True)
    fw.add_argument("--strategy", required=True)
    fw.set_defaults(func=cmd_forward)

    hi = sub.add_parser("history", help="show experiment counts and search history")
    hi.set_defaults(func=cmd_history)

    iv = sub.add_parser("invalidate", help="invalidate an experiment (keeps the record)")
    iv.add_argument("--run-id", required=True)
    iv.add_argument("--reason", required=True)
    iv.set_defaults(func=cmd_invalidate)

    bg = sub.add_parser("budget", help="show provider spend and caps")
    bg.set_defaults(func=cmd_budget)

    r = sub.add_parser("rank", help="rank stored experiments")
    r.add_argument("--limit", type=int, default=25)
    r.set_defaults(func=cmd_rank)

    sc = sub.add_parser(
        "scan",
        help="rank US equities with the research scanner (does not place orders)",
    )
    sc.add_argument("--symbols", help="comma-separated symbols to scan")
    sc.add_argument("--dataset", action="append", type=int,
                    help="dataset id to include (repeatable)")
    sc.add_argument("--as-of", dest="as_of",
                    help="UTC timestamp; bars after this are ignored")
    sc.add_argument("--universe-as-of", dest="universe_as_of",
                    help="restrict to point-in-time universe members on this date")
    sc.add_argument("--config", help="JSON file of scanner config overrides")
    sc.add_argument("--preset", choices=["equity-smallcap", "equity-liquid"],
                    help="named screen; ignores PAL_SCAN_* (strict small-cap, or liquid)")
    sc.add_argument("--save", action="store_true",
                    help="append this run to scan history")
    sc.add_argument("--json", action="store_true", help="print the full result as JSON")
    sc.add_argument("--top", type=int, default=50, help="rows to print in the text report")
    sc.set_defaults(func=cmd_scan)

    sh = sub.add_parser("scan-history", help="list saved scanner runs (append-only)")
    sh.add_argument("--limit", type=int, default=25)
    sh.add_argument("--scan-id", dest="scan_id", help="print one saved scan")
    sh.add_argument("--json", action="store_true")
    sh.set_defaults(func=cmd_scan_history)

    sr = sub.add_parser(
        "screen",
        help="screen loaded bars against declarative criteria (does not place orders)",
    )
    sr.add_argument("--preset", choices=["equity-smallcap", "equity-liquid",
                                         "futures-index"],
                    help="built-in universe preset")
    sr.add_argument("--criteria", help="explicit screening criteria as a JSON list")
    sr.add_argument("--symbol", action="append",
                    help="restrict the screen to a symbol (repeatable)")
    sr.add_argument("--dataset", action="append", type=int,
                    help="dataset id to screen (repeatable)")
    sr.add_argument("--notes", default="", help="free-text note stored with the screen")
    sr.add_argument("--no-record", dest="no_record", action="store_true",
                    help="do not write the screen to the append-only screen log")
    sr.add_argument("--json", action="store_true", help="print the full report as JSON")
    sr.set_defaults(func=cmd_screen)

    srh = sub.add_parser("screen-history", help="list recorded screens (append-only)")
    srh.add_argument("--limit", type=int, default=25)
    srh.add_argument("--json", action="store_true")
    srh.set_defaults(func=cmd_screen_history)

    pit = sub.add_parser("pit", help="list or build free point-in-time universe sources")
    pit.add_argument("--list", action="store_true",
                     help="list known sources, licences and coverage")
    pit.add_argument("--source", action="append",
                     help="source key to build (repeatable; default: all redistributable)")
    pit.add_argument("--cache-dir", dest="cache_dir",
                     help="cache directory for downloaded source files")
    pit.add_argument("--export-csv", dest="export_csv",
                     help="write the merged PIT universe to a CSV")
    pit.add_argument("--allow-unlicensed", dest="allow_unlicensed", action="store_true",
                     help="fetch sources with no licence (refused by default)")
    pit.add_argument("--enrich-cik", dest="enrich_cik", action="store_true",
                     help="attach SEC CIK to membership rows where known")
    pit.add_argument("--json", action="store_true", help="print the report as JSON")
    pit.set_defaults(func=cmd_pit)

    b = sub.add_parser("backup", help="back up the database")
    b.add_argument("--keep", type=int, default=10)
    b.set_defaults(func=cmd_backup)

    sub.add_parser("verify", help="report platform readiness").set_defaults(func=cmd_verify)

    fu = sub.add_parser("futures", help="show futures contract specs / roll schedule")
    fu.add_argument("--root", help="contract root, e.g. MNQ (omit to list all)")
    fu.add_argument("--start", help="roll-schedule start date (YYYY-MM-DD)")
    fu.add_argument("--end", help="roll-schedule end date (YYYY-MM-DD)")
    fu.set_defaults(func=cmd_futures)

    la = sub.add_parser("lookahead", help="audit features for look-ahead leakage")
    la.add_argument("--dataset", type=int, required=True, help="dataset id")
    la.set_defaults(func=cmd_lookahead)

    un = sub.add_parser("universe", help="load, validate or inspect point-in-time universe membership")
    un.add_argument("--csv", help="import membership from a CSV "
                                  "(columns: symbol,effective_from[,effective_to,reason,"
                                  "source,cik,exchange,entity_name,security_type])")
    un.add_argument("--as-of", dest="as_of", help="date to inspect membership for (YYYY-MM-DD)")
    un.add_argument("--edgar", help="comma-separated SEC CIKs to import from EDGAR "
                                    "(free; includes delisted/bankrupt/acquired)")
    un.add_argument("--edgar-index", dest="edgar_index",
                    help="list a quarter's EDGAR filers, e.g. 2023:1")
    un.add_argument("--cache-dir", dest="cache_dir",
                    help="disk cache directory for EDGAR responses")
    un.add_argument("--validate", action="store_true", help="validate stored membership rows")
    un.add_argument("--coverage", action="store_true",
                    help="report delisted/inactive coverage stats")
    un.add_argument("--export-csv", dest="export_csv",
                    help="export stored membership to a CSV")
    un.set_defaults(func=cmd_universe)

    co = sub.add_parser("continuous",
                        help="splice per-contract datasets into a continuous futures series")
    co.add_argument("--name", required=True, help="name for the stored continuous dataset")
    co.add_argument("--symbol", required=True, help="futures root, e.g. MNQ")
    co.add_argument("--contract", action="append", required=True,
                    metavar="DATASET:LABEL",
                    help="a stored contract dataset and its label, in chronological "
                         "order (repeatable), e.g. --contract mnq_z24:MNQZ24")
    co.add_argument("--method", default="back_ratio",
                    choices=["unadjusted", "back_ratio", "back_difference"])
    co.add_argument("--interval", default="1d")
    co.set_defaults(func=cmd_continuous)

    sub.add_parser("seed", help="load demo datasets").set_defaults(func=cmd_seed)
    sub.add_parser("serve", help="run the dashboard server").set_defaults(func=cmd_serve)

    idp = sub.add_parser("identity",
                         help="security master: build from EDGAR, inspect, resolve")
    idp.add_argument("--build-ticker-map", dest="build_ticker_map", action="store_true",
                     help="populate the security master from EDGAR's current "
                          "ticker/exchange map (free, no key)")
    idp.add_argument("--edgar-ciks", dest="edgar_ciks",
                     help="comma-separated SEC CIKs to import identity+activity from EDGAR")
    idp.add_argument("--resolve", help="resolve which security traded under a symbol")
    idp.add_argument("--cik", type=int, help="show the symbol/name history for a CIK")
    idp.add_argument("--as-of", dest="as_of",
                     default="2026-01-01",
                     help="reference date for --build-ticker-map / --resolve")
    idp.set_defaults(func=cmd_identity)

    cov = sub.add_parser("coverage",
                         help="report loaded data and unmet capabilities")
    cov.add_argument("--text", action="store_true", help="human-readable report")
    cov.set_defaults(func=cmd_coverage)

    ih = sub.add_parser("ingest-history",
                        help="show the ingestion manifest (attempts, successes, failures)")
    ih.add_argument("--limit", type=int, default=50)
    ih.set_defaults(func=cmd_ingest_history)

    ip = sub.add_parser("intraday-plan",
                        help="plan an intraday request: session grid + free-source cap")
    ip.add_argument("--symbol", required=True)
    ip.add_argument("--asset-class", dest="asset_class", default="equity",
                    choices=["equity", "futures"])
    ip.add_argument("--interval", default="5m")
    ip.add_argument("--start", default="2024-01-01")
    ip.add_argument("--end", default="2024-02-01")
    ip.add_argument("--premarket", action="store_true",
                    help="include extended-hours session windows")
    ip.set_defaults(func=cmd_intraday_plan)

    cat = sub.add_parser(
        "catalysts",
        help="detect offerings, dilution, halts and other catalysts for a ticker")
    cat.add_argument("--ticker", action="append", dest="tickers", default=[],
                     help="ticker (repeatable)")
    cat.add_argument("--tickers", dest="ticker_csv", default="",
                     help="comma-separated tickers")
    cat.add_argument("--start", default=None, help="window start (YYYY-MM-DD or ISO)")
    cat.add_argument("--end", default=None, help="window end, inclusive when a date")
    cat.add_argument("--freshness-hours", dest="freshness_hours", type=float, default=None,
                     help="events older than this are flagged stale (default 72)")
    cat.add_argument("--no-edgar", action="store_true", help="skip SEC filings")
    cat.add_argument("--no-news", action="store_true", help="skip yfinance headlines")
    cat.add_argument("--no-halts", action="store_true",
                     help="skip Nasdaq and NYSE halt feeds")
    cat.set_defaults(func=cmd_catalysts)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
