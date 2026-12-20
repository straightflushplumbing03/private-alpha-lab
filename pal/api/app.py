"""HTTP API and dashboard server (Flask).

Security posture
----------------
* Authentication is required by default (``PAL_AUTH_REQUIRED=true``).
* Sessions use opaque tokens stored hashed server-side; the cookie is
  ``HttpOnly`` and ``SameSite=Strict`` so cross-site POSTs cannot ride it.
* State-changing requests are checked against the request ``Origin``/``Host``.
* Secrets are read from the environment only; nothing secret is returned by
  any endpoint.
* If authentication is required but no user exists, protected endpoints fail
  closed with an instruction to create a user — they never fall open.
"""
from __future__ import annotations

from functools import wraps
from urllib.parse import urlparse

from flask import Flask, g, jsonify, request, send_from_directory

from pal.api.dashboard import DashboardService
from pal.api.services import ResearchService
from pal.bootstrap import bootstrap_user
from pal.config import Settings, assert_research_only
from pal.db import Database
from pal.logging_setup import configure as configure_logging
from pal.logging_setup import get_logger
from pal.security.auth import AuthService

COOKIE_NAME = "pal_session"


def create_app(db: Database, settings: Settings) -> Flask:
    assert_research_only()
    settings.ensure_dirs()
    configure_logging(settings.logs_dir)
    log = get_logger()

    web_dir = settings.data_dir / "web"
    static_dir = _static_dir()
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="/assets")
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

    auth = AuthService(
        db, ttl_seconds=settings.session_ttl_seconds,
        max_attempts=settings.login_max_attempts,
        lockout_seconds=settings.login_lockout_seconds,
    )
    dashboard = DashboardService(db)
    research = ResearchService(db)

    # Seed the operator account on a hosted deploy (no interactive shell).
    # No-op unless PAL_BOOTSTRAP_EMAIL and PAL_BOOTSTRAP_PASSWORD are set.
    boot = bootstrap_user(db)
    if boot.get("action") not in ("skipped", "exists"):
        log.warning("bootstrap: %s", boot)

    def _extract_token() -> str | None:
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        return request.cookies.get(COOKIE_NAME)

    def _origin_ok() -> bool:
        origin = request.headers.get("Origin")
        if not origin:
            return True
        allowed = {request.host}
        extra = {o.strip() for o in settings.allowed_origins.split(",") if o.strip()}
        allowed |= extra
        return urlparse(origin).netloc in allowed

    def require_auth(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not settings.auth_required:
                return fn(*args, **kwargs)
            result = auth.validate(_extract_token())
            if not result.ok:
                return jsonify({"error": "authentication required",
                                "detail": result.reason}), 401
            g.user = result
            return fn(*args, **kwargs)
        return wrapper

    def require_write(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not _origin_ok():
                return jsonify({"error": "cross-origin request rejected"}), 403
            return fn(*args, **kwargs)
        return wrapper

    @app.after_request
    def security_headers(resp):
        """Apply a restrictive security-header set to every response.

        ``style-src 'unsafe-inline'`` is required because the dashboard markup
        uses inline ``style`` attributes for layout; ``script-src 'self'`` is
        not relaxed — all JavaScript is served from ``/assets``.
        """
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'none'; object-src 'none'",
        )
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.is_secure or request.headers.get("X-Forwarded-Proto") == "https":
            resp.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    # -- health (unauthenticated, reveals nothing sensitive) ------------
    @app.get("/api/health")
    def health():
        return jsonify({
            "status": "ok",
            "auth_required": settings.auth_required,
            "users": auth.user_count(),
            "live_trading": False,
            "version": "0.1.0",
        })

    # -- auth ------------------------------------------------------------
    @app.post("/api/login")
    def login():
        if not _origin_ok():
            return jsonify({"error": "cross-origin request rejected"}), 403
        body = request.get_json(silent=True) or {}
        email = (body.get("email") or "").strip()
        password = body.get("password") or ""
        if not email or not password:
            return jsonify({"error": "email and password are required"}), 400
        result = auth.login(email, password)
        if not result.ok:
            log.info("login failed for %s", email)
            return jsonify({"error": result.reason}), 401
        resp = jsonify({"ok": True, "email": result.email, "role": result.role,
                        "token": result.token})
        resp.set_cookie(COOKIE_NAME, result.token, httponly=True, samesite="Strict",
                        secure=settings.secure_cookies,
                        max_age=settings.session_ttl_seconds)
        return resp

    @app.post("/api/logout")
    def logout():
        token = _extract_token()
        if token:
            auth.logout(token)
        resp = jsonify({"ok": True})
        resp.delete_cookie(COOKIE_NAME)
        return resp

    @app.get("/api/session")
    @require_auth
    def session():
        u = g.user
        return jsonify({"authenticated": True, "email": u.email, "role": u.role})

    # -- dashboard -------------------------------------------------------
    @app.get("/api/dashboard")
    @require_auth
    def dashboard_snapshot():
        return jsonify(dashboard.full_snapshot())

    @app.get("/api/dashboard/<section>")
    @require_auth
    def dashboard_section(section: str):
        fn = {
            "market": dashboard.market_overview,
            "discovery": dashboard.discovery_stats,
            "experiments": dashboard.active_experiments,
            "best": dashboard.best_strategies,
            "paper": dashboard.paper_performance,
            "risk": dashboard.risk_monitoring,
            "data": dashboard.data_status,
            "ldms": dashboard.ldms,
            "prebreakout": dashboard.prebreakout,
            "qqq_options": dashboard.qqq_options,
        }.get(section)
        if fn is None:
            return jsonify({"error": "unknown section"}), 404
        return jsonify(fn())

    # -- QQQ options research --------------------------------------------
    @app.get("/api/qqq-options")
    @require_auth
    def qqq_options_snapshot():
        return jsonify(dashboard.qqq_options())

    # -- pre-breakout research -------------------------------------------
    @app.get("/api/prebreakout")
    @require_auth
    def prebreakout_snapshot():
        return jsonify(dashboard.prebreakout())

    # -- LDMS ------------------------------------------------------------
    @app.get("/api/ldms")
    @require_auth
    def ldms_snapshot():
        dataset_id = request.args.get("dataset_id", type=int)
        return jsonify(research.ldms(dataset_id=dataset_id))

    @app.get("/api/ldms/glossary")
    @require_auth
    def ldms_glossary():
        return jsonify(research.ldms_glossary())

    @app.post("/api/ldms/run")
    @require_auth
    @require_write
    def ldms_run():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id"):
            return jsonify({"error": "dataset_id is required"}), 400
        out = research.ldms_run_campaign(
            dataset_id=int(body["dataset_id"]),
            asset_class=body.get("asset_class"),
            families=body.get("families"),
            include_ablations=bool(body.get("include_ablations", False)),
            notes=body.get("notes", "ldms api campaign"),
        )
        if "error" in out:
            return jsonify(out), 400
        return jsonify({"n_candidates": out.get("n_candidates"),
                        "results": [{"strategy_key": r["strategy_key"],
                                     "status": r["status"],
                                     "in_sample_trades": (r.get("in_sample") or {}).get("trades", 0),
                                     "oos_trades": (r.get("out_of_sample") or {}).get("trades", 0),
                                     "robustness": (r.get("robustness") or {}).get("verdict")}
                                    for r in out.get("results", [])]})

    @app.post("/api/ldms/journal")
    @require_auth
    @require_write
    def ldms_journal():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id"):
            return jsonify({"error": "dataset_id is required"}), 400
        out = research.ldms_journal_signals(dataset_id=int(body["dataset_id"]),
                                            families=body.get("families"))
        if "error" in out:
            return jsonify(out), 400
        return jsonify(out)

    @app.get("/api/ldms/journal")
    @require_auth
    def ldms_journal_list():
        return jsonify(research.ldms_journal_list(
            limit=request.args.get("limit", default=100, type=int),
            strategy_key=request.args.get("strategy_key")))

    @app.post("/api/ldms/paper")
    @require_auth
    @require_write
    def ldms_paper():
        """Paper-trade one LDMS variant. Simulation only — no live orders."""
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id") or not body.get("strategy_key"):
            return jsonify({"error": "dataset_id and strategy_key are required"}), 400
        out = research.ldms_paper_trade(dataset_id=int(body["dataset_id"]),
                                        strategy_key=str(body["strategy_key"]),
                                        starting_equity=float(body.get("starting_equity", 100_000.0)))
        if "error" in out:
            return jsonify(out), 400
        return jsonify(out)

    # -- data ------------------------------------------------------------
    @app.get("/api/datasets")
    @require_auth
    def datasets():
        return jsonify({"datasets": dashboard.data.list_datasets(),
                        "connections": dashboard.data.connection_status()})

    @app.post("/api/datasets/fetch")
    @require_auth
    @require_write
    def fetch_dataset():
        body = request.get_json(silent=True) or {}
        required = ("adapter", "symbol", "interval", "start", "end")
        missing = [k for k in required if not body.get(k)]
        if missing:
            return jsonify({"error": f"missing fields: {missing}"}), 400
        try:
            out = research.fetch_dataset(
                adapter=body["adapter"], symbol=body["symbol"],
                interval=body["interval"], start=body["start"], end=body["end"],
                name=body.get("name"))
        except Exception as exc:  # surface a clean error, log the detail
            log.warning("dataset fetch failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    # -- strategies / experiments ---------------------------------------
    @app.get("/api/strategies")
    @require_auth
    def strategies():
        return jsonify({"strategies": research.strategies(),
                        "versions": research.registry.list_all()})

    @app.get("/api/experiments")
    @require_auth
    def experiments():
        return jsonify({"experiments": dashboard.active_experiments(limit=200),
                        "stats": dashboard.discovery_stats()})

    @app.post("/api/campaigns/run")
    @require_auth
    @require_write
    def run_campaign():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id"):
            return jsonify({"error": "dataset_id is required"}), 400
        try:
            out = research.run_campaign(
                dataset_id=int(body["dataset_id"]),
                include_generated=bool(body.get("include_generated", True)),
                quantile=float(body.get("quantile", 0.8)),
                notes=body.get("notes", ""))
        except Exception as exc:
            log.warning("campaign failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    @app.post("/api/experiments/run")
    @require_auth
    @require_write
    def run_experiment():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id") or not body.get("strategy_key"):
            return jsonify({"error": "dataset_id and strategy_key are required"}), 400
        try:
            out = research.run_single_experiment(
                dataset_id=int(body["dataset_id"]),
                strategy_key=body["strategy_key"],
                strategy_version=body.get("strategy_version"))
        except Exception as exc:
            log.warning("experiment failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    @app.post("/api/patterns/discover")
    @require_auth
    @require_write
    def discover_patterns():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id"):
            return jsonify({"error": "dataset_id is required"}), 400
        try:
            out = research.discover_patterns(
                dataset_id=int(body["dataset_id"]),
                horizon=int(body.get("horizon", 5)),
                quantile=float(body.get("quantile", 0.8)))
        except Exception as exc:
            log.warning("pattern discovery failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    # -- paper -----------------------------------------------------------
    @app.get("/api/paper/runs")
    @require_auth
    def paper_runs():
        return jsonify({"runs": research.paper.list_runs(),
                        "performance": research.paper.performance(),
                        "exposure": research.exposure()})

    @app.get("/api/paper/runs/<run_id>")
    @require_auth
    def paper_run_detail(run_id: str):
        detail = research.paper.run_detail(run_id)
        if not detail:
            return jsonify({"error": "not found"}), 404
        return jsonify(detail)

    @app.post("/api/paper/run")
    @require_auth
    @require_write
    def paper_run():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id") or not body.get("strategy_key"):
            return jsonify({"error": "dataset_id and strategy_key are required"}), 400
        try:
            out = research.run_paper(dataset_id=int(body["dataset_id"]),
                                     strategy_key=body["strategy_key"])
        except Exception as exc:
            log.warning("paper run failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    # -- forward observation (distinct from historical replay) -----------
    @app.get("/api/paper/forward")
    @require_auth
    def forward_list():
        return jsonify(research.forward_observations())

    @app.post("/api/paper/forward")
    @require_auth
    @require_write
    def forward_run():
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id") or not body.get("strategy_key"):
            return jsonify({"error": "dataset_id and strategy_key are required"}), 400
        try:
            out = research.run_forward_observation(
                dataset_id=int(body["dataset_id"]),
                strategy_key=body["strategy_key"])
        except Exception as exc:
            log.warning("forward observation failed: %s", exc)
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    # -- experiments lifecycle / search history --------------------------
    @app.get("/api/experiments/history")
    @require_auth
    def experiment_history():
        return jsonify({"search_history": research.search_history(),
                        "counts": research.experiments.counts()})

    @app.post("/api/experiments/<run_id>/invalidate")
    @require_auth
    @require_write
    def invalidate_experiment(run_id: str):
        body = request.get_json(silent=True) or {}
        reason = (body.get("reason") or "").strip()
        if not reason:
            return jsonify({"error": "a reason is required to invalidate"}), 400
        try:
            return jsonify(research.invalidate_experiment(run_id, reason))
        except KeyError:
            return jsonify({"error": "experiment not found"}), 404

    # -- provider budget -------------------------------------------------
    @app.get("/api/providers/budget")
    @require_auth
    def provider_budget():
        return jsonify(research.provider_budget())

    # -- catalysts ------------------------------------------------------
    @app.get("/api/catalysts")
    @require_auth
    def catalysts():
        raw = (request.args.get("tickers") or request.args.get("ticker") or "").strip()
        if not raw:
            return jsonify({"error": "ticker or tickers is required"}), 400
        try:
            out = research.catalysts_for(
                raw, start=request.args.get("start") or None,
                end=request.args.get("end") or None,
                freshness_hours=request.args.get("freshness_hours", type=float))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(out)

    # -- universe --------------------------------------------------------
    @app.get("/api/universe")
    @require_auth
    def universe():
        return jsonify({"note": research.universe_note(),
                        "symbols": research.universe.all_symbols()})


    # -- ranking ---------------------------------------------------------
    @app.get("/api/ranking")
    @require_auth
    def ranking():
        return jsonify(research.ranking())

    # -- futures contract specs ------------------------------------------
    @app.get("/api/futures")
    @require_auth
    def futures():
        from pal.data.futures import CONTRACTS
        return jsonify({"contracts": {k: v.to_dict() for k, v in CONTRACTS.items()},
                        "note": ("Standard CME contract specs recorded for "
                                 "reproducible futures P&L. Verify against the "
                                 "exchange rulebook before relying on them.")})

    # -- PAL Quantum / edge discovery ------------------------------------
    @app.get("/api/quantum")
    @require_auth
    def quantum_snapshot():
        from pal.quantum.service import QuantumService
        return jsonify(QuantumService(db).snapshot())

    @app.get("/api/quantum/top")
    @require_auth
    def quantum_top():
        from pal.quantum.service import QuantumService
        return jsonify(QuantumService(db).top(
            search_id=request.args.get("search_id")))

    @app.post("/api/quantum/discover")
    @require_auth
    @require_write
    def quantum_discover():
        from pal.quantum.service import QuantumService
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id"):
            return jsonify({"error": "dataset_id is required"}), 400
        out = QuantumService(db).discover(
            int(body["dataset_id"]),
            permutations=int(body.get("permutations", 2)),
            max_hypotheses=body.get("max_hypotheses"),
        )
        if not out.get("ok", True) or out.get("error"):
            return jsonify(out), 400
        return jsonify(out)

    @app.post("/api/quantum/paper")
    @require_auth
    @require_write
    def quantum_paper():
        """Replay one stored discovery on historical bars. Simulation only."""
        from pal.quantum.discover import evaluate_saved
        from pal.quantum.service import QuantumService, _parse_key
        body = request.get_json(silent=True) or {}
        if not body.get("dataset_id") or not body.get("hypothesis_key"):
            return jsonify({"error": "dataset_id and hypothesis_key are required"}), 400
        svc = QuantumService(db)
        parsed = _parse_key(str(body["hypothesis_key"]))
        stored = db.query_one(
            "SELECT horizon_bars FROM quantum_trials WHERE hypothesis_key=? "
            "ORDER BY id DESC LIMIT 1",
            (body["hypothesis_key"],),
        )
        if parsed is None or stored is None or not stored["horizon_bars"]:
            return jsonify({"error": "unknown discovery hypothesis"}), 400
        frame = svc.data.load_frame(int(body["dataset_id"]))
        if frame is None or frame.empty:
            return jsonify({"error": "dataset is empty"}), 400
        stats = evaluate_saved(
            frame, parsed["expression"], parsed["side"], int(stored["horizon_bars"]))
        return jsonify({
            "live_trading": False,
            "simulated": True,
            "mode": "historical_replay",
            "hypothesis_key": body["hypothesis_key"],
            **stats,
        })

    @app.get("/api/quantum/lifecycle")
    @require_auth
    def quantum_lifecycle():
        from pal.quantum.service import QuantumService
        return jsonify({
            "live_trading": False,
            "window_completion_validates": False,
            "rows": QuantumService(db).book.list_rows(),
        })

    # -- UI --------------------------------------------------------------
    @app.get("/")
    def index():
        return send_from_directory(str(static_dir), "index.html")

    @app.get("/quantum")
    def quantum_page():
        return send_from_directory(str(static_dir), "quantum.html")

    @app.get("/qqq")
    def qqq_page():
        return send_from_directory(str(static_dir), "quantum.html")

    @app.get("/login")
    def login_page():
        return send_from_directory(str(static_dir), "login.html")

    return app


def _static_dir():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "web"
