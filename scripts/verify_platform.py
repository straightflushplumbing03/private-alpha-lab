"""End-to-end platform verification.

Runs the platform against real code paths and reports, honestly, what works and
what does not. It never fabricates a result: a capability that needs genuine
market data is reported as "implemented, unverified" when only synthetic data is
available.

Usage:
    python scripts/verify_platform.py [--json]

Exits non-zero if a hard invariant fails (e.g. a live-trading path appears, or
a paid provider is reachable without approval).
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pal.backtest.costs import EQUITY_DEFAULT, FUTURES_DEFAULT  # noqa: E402
from pal.config import assert_research_only, load_settings  # noqa: E402
from pal.data.alpaca_adapter import (  # noqa: E402
    DATA_HOST,
    FEED,
    TRADING_HOSTS,
    assert_market_data_url,
)
from pal.data.service import FREE_ADAPTERS, PAID_ADAPTERS, get_adapter  # noqa: E402
from pal.data.universe import Universe  # noqa: E402
from pal.db import Database  # noqa: E402
from pal.discovery.engine import DiscoveryEngine  # noqa: E402
from pal.experiments.store import ExperimentStore  # noqa: E402
from pal.paper.forward import ForwardObserver  # noqa: E402
from pal.paper.simulator import PaperTrader  # noqa: E402
from pal.ranking import rank_experiments, validated  # noqa: E402
from pal.strategies.library import by_asset_class  # noqa: E402
from pal.strategies.registry import StrategyRegistry  # noqa: E402


def _section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    report: dict = {}
    hard_fail = []

    # 1. Research-only guard.
    _section("research-only guard")
    try:
        assert_research_only()
        report["research_only_guard"] = "pass"
        print("assert_research_only(): pass (no broker SDK present)")
    except RuntimeError as exc:
        report["research_only_guard"] = f"FAIL: {exc}"
        hard_fail.append("research-only guard tripped")
        print(f"FAIL: {exc}")

    tmp = Path(tempfile.mkdtemp(prefix="pal-verify-"))
    db = Database(tmp / "verify.sqlite3")
    db.initialize()

    # 2. Data adapters and their real availability.
    _section("market data adapters")
    adapters = {}
    for name in sorted(FREE_ADAPTERS):
        try:
            get_adapter(name, **({"path": "x.csv"} if name == "csv" else {}))
            if name == "alpaca":
                adapters[name] = (
                    "available (free IEX quotes, trades, bars, snapshots; "
                    "credentials off by default)"
                )
            else:
                adapters[name] = "available"
        except Exception as exc:
            adapters[name] = f"unavailable: {exc}"
            if name == "alpaca":
                hard_fail.append("free Alpaca IEX adapter is not constructible")
    for name in sorted(PAID_ADAPTERS):
        try:
            get_adapter(name)
            adapters[name] = "REACHABLE (should be blocked)"
            hard_fail.append(f"paid adapter {name} reachable")
        except ValueError:
            adapters[name] = "blocked (paid, requires approval)"
    if "alpaca" in PAID_ADAPTERS:
        hard_fail.append("alpaca is classified as a paid adapter")
    # Market data only. The trading hosts and the alpaca SDK stay forbidden.
    try:
        assert_market_data_url(f"https://{DATA_HOST}/v2/stocks/bars")
        if FEED != "iex":
            hard_fail.append("Alpaca feed is not locked to free IEX")
        for host in TRADING_HOSTS:
            try:
                assert_market_data_url(f"https://{host}/v2/orders")
                hard_fail.append(f"Alpaca trading host was accepted: {host}")
            except ValueError:
                pass
    except ValueError as exc:
        hard_fail.append(f"Alpaca market-data URL was refused: {exc}")
    report["adapters"] = adapters
    print(json.dumps(adapters, indent=2))

    # 3. Equities and futures researched separately.
    _section("equities and futures campaigns (synthetic data)")
    results = {}
    for asset_class, symbol, interval, cost in (
        ("equity", "ABCD", "1m", EQUITY_DEFAULT),
        ("futures", "MNQ", "5m", FUTURES_DEFAULT),
    ):
        adapter = get_adapter("synthetic")
        md = adapter.fetch(symbol, interval=interval,
                           start="2024-01-01", end="2024-03-01")
        dataset_id, _ = _store(db, asset_class, symbol, md)
        engine = DiscoveryEngine(db, store=ExperimentStore(db),
                                 registry=StrategyRegistry(db))
        pool = list(by_asset_class(asset_class).values())
        out = engine.run_campaign(frame=md.frame, dataset_id=dataset_id, cost=cost,
                                  symbol=symbol, asset_class=asset_class,
                                  candidates=pool, walk_forward=True,
                                  sensitivity=False)
        results[asset_class] = {
            "symbol": symbol,
            "data_source": md.provenance.source,
            "data_is_real": md.provenance.source != "synthetic",
            "rows": md.provenance.row_count,
            "completeness": md.provenance.completeness,
            "candidates": out["n_candidates"],
            "completed": sum(1 for r in out["results"] if r["status"] == "completed"),
            "no_trades": sum(1 for r in out["results"] if r["status"] == "no_trades"),
            "failed": sum(1 for r in out["results"] if r["status"] == "failed"),
        }
    report["campaigns"] = results
    print(json.dumps(results, indent=2))

    # 4. Historical replay vs forward observation.
    _section("historical replay vs forward observation")
    md = get_adapter("synthetic").fetch("MNQ", interval="5m",
                                        start="2024-01-01", end="2024-02-01")
    dataset_id, _ = _store(db, "futures", "MNQ", md)
    spec = by_asset_class("futures")["fut_vwap_reversion"]
    replay = PaperTrader(db).run(spec=spec, frame=md.frame, symbol="MNQ",
                                 cost=FUTURES_DEFAULT, dataset_id=dataset_id)
    forward = ForwardObserver(db).observe(spec=spec, symbol="MNQ",
                                          feed=md.frame.to_dict("records"),
                                          cost=FUTURES_DEFAULT)
    report["paper"] = {
        "historical_replay": {"run_id": replay.run_id,
                              "closed_trades": replay.closed_trades,
                              "mode": "historical_replay"},
        "forward_observation": {"run_id": forward.run_id,
                                "signals": len(forward.observations),
                                "label": forward.label,
                                "mode": "forward_observation"},
    }
    print(json.dumps(report["paper"], indent=2))

    # 5. Ranking.
    _section("ranking")
    ranked = rank_experiments(ExperimentStore(db).list(limit=1000))
    report["ranking"] = {
        "ranked": len(ranked),
        "validated": len(validated(ranked)),
        "note": "validated requires OOS support and no disqualifying flag",
    }
    print(json.dumps(report["ranking"], indent=2))

    # 6. Provider budget.
    _section("provider budget")
    from pal.data.budget import ProviderBudget
    b = ProviderBudget(db=db)
    d = b.check("polygon", est_cost_usd=1.0)
    report["provider_budget"] = {
        "paid_allowed_by_default": d.allowed,
        "reason": d.reason,
        "spent_month_usd": b.spent(window="month"),
    }
    print(json.dumps(report["provider_budget"], indent=2))
    if d.allowed:
        hard_fail.append("paid provider allowed by default")

    # 7. Universe / survivorship.
    _section("universe (survivorship awareness)")
    u = Universe(db)
    report["universe"] = {"has_membership": u.has_membership(),
                          "note": u.coverage_note()}
    print(json.dumps(report["universe"], indent=2))

    # 8. Research integrity: no look-ahead leakage, futures P&L uses the
    #    contract multiplier, and the audit tables are append-only at the DB level.
    _section("research integrity")
    from pal.backtest.lookahead import audit_features
    from pal.data.futures import contract_for
    md = get_adapter("synthetic").fetch("MNQ", interval="5m",
                                        start="2024-01-01", end="2024-03-01")
    la = audit_features(md.frame)
    triggers = {r["name"] for r in db.query(
        "SELECT name FROM sqlite_master WHERE type='trigger'")}
    required_triggers = {"trades_no_delete", "provider_usage_no_delete",
                         "event_log_no_delete", "forward_observations_no_delete",
                         "dataset_versions_no_delete", "ldms_signals_no_delete",
                         "scans_no_delete", "scan_results_no_delete",
                         "screens_no_delete"}
    report["research_integrity"] = {
        "features_checked": la["features_checked"],
        "lookahead_clean": la["clean"],
        "mnq_multiplier": contract_for("MNQ").multiplier,
        "append_only_triggers_present": sorted(required_triggers & triggers),
    }
    print(json.dumps(report["research_integrity"], indent=2))
    if not la["clean"]:
        hard_fail.append(f"look-ahead leakage detected: {la['leaks']}")
    if not required_triggers <= triggers:
        hard_fail.append("append-only audit triggers missing")

    # 8b. Statistics backend: exact t-tails need scipy. Without it the platform
    #     still runs but small-sample p-values are normal-approximated, which is
    #     optimistic. Report which backend is live rather than assume.
    from pal import stats as _stats
    _section("statistics backend")
    report["stats_backend"] = {
        "backend": _stats.backend(),
        "exact_t_p_values": _stats.have_scipy(),
        "note": ("scipy present: p-values use the exact Student-t tail"
                 if _stats.have_scipy() else
                 "scipy absent: falling back to the normal approximation "
                 "(optimistic on small samples); install scipy for exact tails"),
    }
    print(json.dumps(report["stats_backend"], indent=2))

    # 9. HTTP security headers on the dashboard.
    _section("http security headers")
    from pal.api.app import create_app
    from pal.config import Settings
    app = create_app(db, Settings(data_dir=tmp, auth_required=False))
    app.config.update(TESTING=True)
    resp = app.test_client().get("/api/health")
    csp = resp.headers.get("Content-Security-Policy", "")
    headers_ok = ("script-src 'self'" in csp
                  and resp.headers.get("X-Content-Type-Options") == "nosniff"
                  and resp.headers.get("X-Frame-Options") == "DENY")
    report["security_headers"] = {
        "csp": csp,
        "x_content_type_options": resp.headers.get("X-Content-Type-Options"),
        "x_frame_options": resp.headers.get("X-Frame-Options"),
        "ok": headers_ok,
    }
    print(json.dumps(report["security_headers"], indent=2))
    if not headers_ok:
        hard_fail.append("security headers missing or relaxed")

    report["hard_failures"] = hard_fail
    report["live_trading"] = False

    if "--json" in sys.argv:
        print("\n" + json.dumps(report, indent=2))

    _section("summary")
    if hard_fail:
        print("HARD FAILURES:", hard_fail)
        return 1
    print("All hard invariants held. See the report for what is verified vs "
          "implemented-but-unverified.")
    return 0


def _store(db, asset_class, symbol, md):
    from pal.data.service import MarketDataService
    svc = MarketDataService(db)
    name = f"verify:{asset_class}:{symbol}"
    return svc.store(name, md), md


if __name__ == "__main__":
    raise SystemExit(main())
