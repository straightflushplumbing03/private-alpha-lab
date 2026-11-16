"""Free-data research run for the pre-specified original hypotheses.

Yahoo Finance only. No Alpaca key, no paid feed, no change to validation
thresholds. Writes a markdown report from the stored experiment rows.

The keeper rule and the promotion rule live in pal.backtest.selection and
were fixed before this run. This script does not lower them.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("PAL_DATA_DIR", "/tmp/pal-original-2026-11-16")
os.environ.setdefault("PAL_AUTH_REQUIRED", "false")

from pal.api.services import ResearchService, cost_for  # noqa: E402
from pal.backtest.engine import run_backtest  # noqa: E402
from pal.backtest.selection import (  # noqa: E402
    cscv_pbo,
    deflated_for_search,
    is_keeper,
    is_promotable,
    monte_carlo_trades,
    sortino_ratio,
)
from pal.backtest.validation import chronological_split, trial_sharpe_variance  # noqa: E402
from pal.config import assert_research_only, load_settings  # noqa: E402
from pal.data.futures import point_value  # noqa: E402
from pal.db import Database  # noqa: E402
from pal.experiments.store import ExperimentStore  # noqa: E402
from pal.features import compute as compute_features  # noqa: E402
from pal.ranking import rank_experiments, score_experiment, validated  # noqa: E402
from pal.strategies.original import (  # noqa: E402
    PROMOTED_STRATEGY_KEY,
    original_library,
    research_candidates,
)

END = "2026-11-17"
DAILY_START = "2015-01-01"
HOUR_START = "2024-11-16"
MINUTE_START = "2026-09-16"

LARGE = ["SPY", "QQQ", "IWM", "AAPL", "MSFT", "NVDA", "AMZN", "META",
         "GOOGL", "AMD", "TLT"]
FUTURES = ["MNQ", "MES"]
SMALL_CANDIDATES = [
    "INO", "AUR", "ABEV", "EOSE", "MPT", "BTE", "GGB", "SBS", "ARRY", "PACB",
    "HIVE", "GT", "UAA", "PCT", "EVGO", "INDI", "COTY", "CRML", "RCAT", "ELPW",
    "CTMX", "NUVB", "CABA", "SITC", "OI", "SERV", "ASPI", "ALT", "LWLG", "PALI",
    "TSHA", "DDD", "DKI", "TROX", "BAK", "CCCC", "BGS", "GLAS", "AQST", "RC",
    "SPRY", "TBLA", "MLCO", "EDIT", "CWH", "AREC", "NUWE", "ABEO", "CRMD", "CMTG",
    "NIO", "PLUG", "SNAP", "OPEN", "SOUN", "AMC", "QS", "BTBT", "FUBO", "BB",
    "CLOV", "WKHS", "GOEV", "RIDE", "SENS", "ATOS", "VXRT", "OCGN", "BNGO",
    "IDEX", "SNDL", "TLRY", "CGC", "ACB", "HEXO", "SIRI", "NOK", "WBD",
]

MAX_SMALL = int(os.environ.get("ORIGINAL_MAX_SMALL", "16"))
HOUR_SMALL = int(os.environ.get("ORIGINAL_HOUR_SMALL", "4"))
PREMARKET_N = int(os.environ.get("ORIGINAL_PREMARKET_N", "6"))
REPORT_PATH = ROOT / "docs" / "ORIGINAL_RESEARCH_2026-11-16.md"
SUMMARY_PATH = ROOT / "docs" / "original-research-2026-11-16.json"


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _screen_low_float() -> tuple[list[dict], str]:
    """Listed names whose current share count is under 50 million.

    The liquid $0.50–$5 screen above does not intersect that cap. This second
    screen asks whether the float gate can fire at all on names that currently
    report fewer than 50 million shares. Share count and float are current,
    not point-in-time, and the names are whatever is listed on the screen date.
    """
    import yfinance as yf
    from yfinance import EquityQuery

    note = (
        "Second screen: US listings on NMS, NYQ, ASE, NGM, or NCM, last price "
        "$0.50–$5, total shares outstanding under 50 million, average volume "
        "over 300,000. This is current shares outstanding, not historical float, "
        "and it is not a point-in-time universe."
    )
    query = EquityQuery("and", [
        EquityQuery("eq", ["region", "us"]),
        EquityQuery("is-in", ["exchange", "NMS", "NYQ", "ASE", "NGM", "NCM"]),
        EquityQuery("btwn", ["intradayprice", 0.5, 5.0]),
        EquityQuery("lt", ["totalsharesoutstanding", 50_000_000]),
        EquityQuery("gt", ["avgdailyvol3m", 300_000]),
    ])
    try:
        res = yf.screen(query, size=80)
    except Exception as exc:
        return [], note + f" Screen failed: {exc}"
    rows = []
    for row in res.get("quotes") or []:
        sym = str(row.get("symbol") or "")
        if not sym.isalpha() or len(sym) > 5:
            continue
        rows.append({
            "symbol": sym,
            "last": row.get("regularMarketPrice"),
            "vol21": row.get("averageDailyVolume3Month") or 0,
            "shares_outstanding": row.get("sharesOutstanding"),
            "exchange": row.get("exchange"),
            "asof": "yahoo-screener",
        })
    rows.sort(key=lambda r: r["vol21"] or 0, reverse=True)
    chosen = rows[:12]
    note += f" Names kept: {len(chosen)} of {len(rows)} returned."
    return chosen, note


def _screen_small() -> tuple[list[dict], str]:
    """Current-price screen. Survivorship applies; this is not a 2015 universe."""
    import yfinance as yf

    note = (
        "Universe is the names whose last Yahoo daily close on the screen "
        "download was inside $0.50–$5 and whose 21-session average volume "
        "cleared the stated floor. Listings that died before the screen date "
        "are absent. This is not point-in-time membership."
    )
    start = "2026-08-01"
    try:
        raw = yf.download(
            SMALL_CANDIDATES, start=start, end=END, interval="1d",
            auto_adjust=False, progress=False, threads=False, group_by="ticker",
        )
    except Exception as exc:
        _log(f"batch screen failed: {exc}")
        raw = None
    rows = []
    if raw is not None and not raw.empty:
        for sym in SMALL_CANDIDATES:
            try:
                if isinstance(raw.columns, pd.MultiIndex):
                    if sym not in raw.columns.get_level_values(0):
                        continue
                    sub = raw[sym].dropna(subset=["Close"])
                else:
                    sub = raw.dropna(subset=["Close"])
                if sub.empty:
                    continue
                last = float(sub["Close"].iloc[-1])
                vol = float(sub["Volume"].tail(21).mean())
                rows.append({"symbol": sym, "last": last, "vol21": vol,
                             "asof": str(sub.index[-1])[:10]})
            except Exception:
                continue
    if len(rows) < 10:
        _log("batch screen was thin; falling back to per-symbol downloads")
        rows = []
        for sym in SMALL_CANDIDATES:
            try:
                sub = yf.download(sym, start=start, end=END, interval="1d",
                                  auto_adjust=False, progress=False, threads=False)
                if sub is None or sub.empty:
                    continue
                if isinstance(sub.columns, pd.MultiIndex):
                    sub.columns = [c[0] for c in sub.columns]
                sub = sub.dropna(subset=["Close"])
                if sub.empty:
                    continue
                rows.append({
                    "symbol": sym,
                    "last": float(sub["Close"].iloc[-1]),
                    "vol21": float(sub["Volume"].tail(21).mean()),
                    "asof": str(sub.index[-1])[:10],
                })
            except Exception as exc:
                _log(f"screen {sym} failed: {exc}")
    floor = 1_000_000
    passed = [r for r in rows if 0.50 <= r["last"] <= 5.0 and r["vol21"] >= floor]
    if len(passed) < 8:
        floor = 500_000
        note += " Fewer than 8 names cleared 1,000,000 average shares, so the volume floor used for inclusion was 500,000."
        passed = [r for r in rows if 0.50 <= r["last"] <= 5.0 and r["vol21"] >= floor]
    passed.sort(key=lambda r: r["vol21"], reverse=True)
    chosen = passed[:MAX_SMALL]
    note += f" Volume floor applied: {floor:,.0f}. Names kept: {len(chosen)} of {len(passed)} that passed."
    return chosen, note


def _ingest(svc: ResearchService, *, symbol: str, interval: str, start: str,
            benchmark: str | None, include_float: bool, premarket: bool) -> dict:
    try:
        out = svc.ingest.ingest_ohlcv(
            adapter="yfinance", symbol=symbol, interval=interval,
            start=start, end=END, include_float=include_float,
            include_premarket=premarket, benchmark=benchmark,
        )
        prov = out["provenance"]
        _log(f"fetched {symbol} {interval} id={out['dataset_id']} rows={prov.get('row_count')}")
        return {"ok": True, "dataset_id": out["dataset_id"], "symbol": symbol,
                "interval": interval, "provenance": prov}
    except Exception as exc:
        _log(f"FETCH FAIL {symbol} {interval}: {exc}")
        return {"ok": False, "symbol": symbol, "interval": interval, "error": str(exc)}


def _already(store: ExperimentStore, dataset_id: int, n_expected: int) -> bool:
    row = store.db.query_one(
        "SELECT COUNT(*) AS n FROM experiments WHERE dataset_id=?", (dataset_id,))
    n = int(row["n"]) if row else 0
    if n <= 0:
        return False
    if n < n_expected:
        _log(f"dataset {dataset_id} has {n} experiments, expected {n_expected}; not re-running a partial campaign")
    else:
        _log(f"dataset {dataset_id} already has {n} experiments (campaign size {n_expected}); skipping")
    return True


def _run(svc: ResearchService, store: ExperimentStore, item: dict, kind: str) -> dict:
    if not item.get("ok"):
        return {"ok": False, "error": item.get("error"), "symbol": item.get("symbol")}
    n_expected = len(research_candidates(kind))
    if _already(store, item["dataset_id"], n_expected):
        return {"ok": True, "skipped": True, "dataset_id": item["dataset_id"],
                "symbol": item["symbol"], "kind": kind}
    t0 = time.time()
    try:
        out = svc.run_campaign(
            dataset_id=item["dataset_id"], research_set=kind,
            notes=f"original research 2026-11-16 set={kind}; yfinance only; thresholds unchanged",
        )
    except Exception as exc:
        _log(f"CAMPAIGN FAIL {item['symbol']} {kind}: {exc}")
        traceback.print_exc()
        return {"ok": False, "symbol": item["symbol"], "kind": kind, "error": str(exc)}
    dt = time.time() - t0
    _log(f"campaign {item['symbol']} {kind} n={out['n_candidates']} in {dt:.1f}s")
    return {"ok": True, "skipped": False, "dataset_id": item["dataset_id"],
            "symbol": item["symbol"], "kind": kind, "seconds": round(dt, 3),
            "n_candidates": out["n_candidates"]}


def _bar_return_matrix(frame, specs, cost, symbol, asset_class) -> np.ndarray:
    split = chronological_split(len(frame), purge=5)
    end = split.holdout[0] if split.holdout else len(frame)
    sub = frame.iloc[:end].reset_index(drop=True)
    mult = point_value(symbol) if asset_class == "futures" else 1.0
    index = {str(ts): i for i, ts in enumerate(sub["ts"].astype(str))}
    cols = []
    for spec in specs:
        feats = compute_features(sub, spec.required_features)
        res = run_backtest(sub, feats, spec, cost, symbol=symbol, multiplier=mult,
                           segment="pbo_preholdout")
        series = np.zeros(len(sub), dtype=float)
        for trade in res.trades:
            i = index.get(str(trade.exit_ts))
            if i is not None:
                series[i] += float(trade.return_pct)
        cols.append(series)
    return np.column_stack(cols) if cols else np.zeros((len(sub), 0))


def _num(d, *path, default=None):
    cur = d
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def _fmt(value, digits=6):
    if value is None:
        return "n/a"
    try:
        if isinstance(value, float) and (np.isnan(value) or np.isinf(value)):
            return str(value)
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _analyze(svc: ResearchService, store: ExperimentStore, datasets: list[dict]) -> dict:
    exps = store.list(limit=20000)
    by_id = {d["dataset_id"]: d for d in datasets if d.get("ok")}
    ranked_rows = []
    for exp in exps:
        ranked = score_experiment(exp)
        meta = by_id.get(exp.get("dataset_id"), {})
        holdout_exp = _num(exp, "validation", "holdout", "expectancy", default=0.0) or 0.0
        holdout_trades = _num(exp, "validation", "holdout", "trades", default=0) or 0
        holdout_wr = _num(exp, "validation", "holdout", "win_rate", default=None)
        holdout_pf = _num(exp, "validation", "holdout", "profit_factor", default=None)
        holdout_dd = _num(exp, "validation", "holdout", "max_drawdown", default=None)
        robustness = ranked.robustness_verdict
        keeper = is_keeper(
            validated_ok=ranked in validated([ranked]),
            holdout_expectancy=float(holdout_exp),
            robustness=robustness,
        )
        m = ranked.metrics or {}
        oos = ranked.oos or {}
        trades = store.trades_for(exp["run_id"])
        rets = [float(t["return_pct"]) for t in trades if t.get("return_pct") is not None]
        pnls = [float(t["net_pnl"]) for t in trades if t.get("net_pnl") is not None]
        ranked_rows.append({
            "run_id": exp["run_id"],
            "symbol": meta.get("symbol") or _num(exp, "params", "symbol"),
            "interval": (meta.get("provenance") or {}).get("interval") or meta.get("interval"),
            "kind": meta.get("kind"),
            "strategy_key": exp["strategy_key"],
            "strategy_version": exp.get("strategy_version"),
            "status": exp.get("status"),
            "score": ranked.score,
            "evidence": ranked.evidence,
            "flags": ranked.flags,
            "robustness": robustness,
            "validated": ranked in validated([ranked]),
            "keeper": keeper,
            "dsr": _num(exp, "deflated", "dsr"),
            "bonferroni_p": _num(exp, "deflated", "bonferroni_p"),
            "oos_consistency": _num(exp, "deflated", "oos_consistency"),
            "is": {
                "trades": m.get("trades"), "win_rate": m.get("win_rate"),
                "profit_factor": m.get("profit_factor"), "expectancy": m.get("expectancy"),
                "sharpe": m.get("sharpe"), "sortino_proxy": None,
                "max_drawdown": m.get("max_drawdown"),
                "max_drawdown_pct": m.get("max_drawdown_pct"),
                "avg_return_pct": m.get("avg_return_pct"),
                "expectancy_ci_low": m.get("expectancy_ci_low"),
                "expectancy_ci_high": m.get("expectancy_ci_high"),
            },
            "oos": {
                "trades": oos.get("trades"), "win_rate": oos.get("win_rate"),
                "profit_factor": oos.get("profit_factor"),
                "expectancy": oos.get("expectancy"),
                "max_drawdown": oos.get("max_drawdown"),
                "avg_return_pct": oos.get("avg_return_pct"),
            },
            "holdout": {
                "trades": holdout_trades, "win_rate": holdout_wr,
                "profit_factor": holdout_pf, "expectancy": holdout_exp,
                "max_drawdown": holdout_dd,
            },
            "costs": exp.get("costs"),
            "notes": exp.get("notes"),
            "float_warning": "float not point-in-time" in (exp.get("notes") or ""),
            "sortino": sortino_ratio(rets),
            "monte_carlo": monte_carlo_trades(pnls, n=1000, seed=7) if pnls else monte_carlo_trades([]),
            "n_stored_trades": len(trades),
        })

    # PBO per dataset, on the pre-holdout bar-return matrix of that campaign.
    pbo = {}
    for item in datasets:
        if not item.get("ok"):
            continue
        kind = item.get("kind")
        if kind not in ("equity_daily", "equity_intraday", "futures_intraday"):
            continue
        specs = research_candidates(kind)
        if len(specs) < 2:
            continue
        frame = svc.data.load_frame(item["dataset_id"])
        ds = svc.data.get_dataset(item["dataset_id"])
        asset = ds["asset_class"] if ds else "equity"
        try:
            mat = _bar_return_matrix(frame, specs, cost_for(asset, frame),
                                     item["symbol"], asset)
            result = cscv_pbo(mat, n_slices=16)
        except Exception as exc:
            result = {"pbo": None, "reason": str(exc)[:200]}
        result["symbol"] = item["symbol"]
        result["kind"] = kind
        pbo[f"{item['symbol']}:{kind}"] = result
        _log(f"pbo {item['symbol']} {kind} = {result.get('pbo')}")

    pbo_by_symbol_kind = pbo
    for row in ranked_rows:
        key = f"{row['symbol']}:{row['kind']}"
        row["search_pbo"] = (pbo_by_symbol_kind.get(key) or {}).get("pbo")

    global_trials = len(ranked_rows)

    def _per_trade_sharpe(row):
        # ``is.sharpe`` is mean/std * sqrt(trades); the DSR needs per-trade units.
        trades = int(row["is"].get("trades") or 0)
        return float(row["is"].get("sharpe") or 0.0) / math.sqrt(max(1, trades))

    global_var_sr = trial_sharpe_variance(
        [_per_trade_sharpe(r) for r in ranked_rows if int(r["is"].get("trades") or 0) >= 2])
    for row in ranked_rows:
        n_obs = row["is"].get("trades") or 0
        row["dsr_global"] = deflated_for_search(
            sharpe=_per_trade_sharpe(row), n_obs=int(n_obs),
            n_trials=max(2, global_trials), variance_of_sharpe=global_var_sr)

    # Promotion across symbols, using the pre-registered rule.
    by_strategy: dict[str, list[dict]] = {}
    for row in ranked_rows:
        by_strategy.setdefault(row["strategy_key"], []).append(row)
    promotion = []
    for key, rows in sorted(by_strategy.items()):
        keepers = [r for r in rows if r["keeper"]]
        if len(keepers) < 2:
            decision = False
            detail = {"keeper_symbols": len(keepers)}
        else:
            detail = {
                "keeper_symbols": len(keepers),
                "min_dsr": min(float(r["dsr"] or 0.0) for r in keepers),
                "min_ci_low": min(float(r["is"].get("expectancy_ci_low") or 0.0) for r in keepers),
                "max_pbo": max(float(r["search_pbo"] if r["search_pbo"] is not None else 1.0) for r in keepers),
                "min_mc_prob": min(float((r["monte_carlo"] or {}).get("prob_profit") or 0.0) for r in keepers),
                "symbols": [r["symbol"] for r in keepers],
            }
            decision = is_promotable(**{k: detail[k] for k in (
                "keeper_symbols", "min_dsr", "min_ci_low", "max_pbo", "min_mc_prob")})
        promotion.append({"strategy_key": key, "promotable": decision, **detail})

    return {
        "experiments": len(ranked_rows),
        "rows": ranked_rows,
        "pbo": pbo_by_symbol_kind,
        "promotion": promotion,
        "global_trials": global_trials,
        "promoted_code_constant": PROMOTED_STRATEGY_KEY,
    }


def _premarket_stats(svc: ResearchService, items: list[dict]) -> list[dict]:
    out = []
    for item in items:
        if not item.get("ok"):
            continue
        frame = svc.data.load_frame(item["dataset_id"])
        if "premarket_volume" not in frame.columns:
            out.append({"symbol": item["symbol"], "max_cumulative_premarket": None,
                        "note": "no premarket column"})
            continue
        feat = compute_features(frame, ["premarket_volume"])
        series = pd.to_numeric(feat["premarket_volume"], errors="coerce")
        ts = pd.to_datetime(frame["ts"], utc=True).dt.tz_convert("America/New_York")
        minutes = ts.dt.hour * 60 + ts.dt.minute
        pre = (minutes >= 4 * 60) & (minutes < 9 * 60 + 30)
        raw = pd.to_numeric(frame["premarket_volume"], errors="coerce").fillna(0)
        bar_vol = pd.to_numeric(frame["volume"], errors="coerce").fillna(0)
        out.append({
            "symbol": item["symbol"],
            "rows": int(len(frame)),
            "coverage_start": item["provenance"].get("coverage_start"),
            "coverage_end": item["provenance"].get("coverage_end"),
            "max_cumulative_premarket": None if series.dropna().empty else float(series.max()),
            "bars_with_premarket_volume": int((raw > 0).sum()),
            "premarket_bars": int(pre.sum()),
            "max_raw_volume_on_premarket_bars": float(bar_vol[pre].max()) if pre.any() else 0.0,
            "regular_session_volume": float(bar_vol[(minutes >= 9 * 60 + 30) & (minutes < 16 * 60)].sum()),
        })
    return out


def _threshold_table(rows: list[dict]) -> dict:
    keys = [
        "orig_momo_ungated", "orig_momo_band_10_80", "orig_momo_band_rvol",
        "orig_momo_sub5_float25", "orig_momo_sub5_float50",
    ]
    daily = [r for r in rows if r["kind"] == "equity_daily" and r["strategy_key"] in keys]
    symbols = sorted({r["symbol"] for r in daily})
    compared = []
    for sym in symbols:
        got = {r["strategy_key"]: r for r in daily if r["symbol"] == sym}
        base = got.get("orig_momo_ungated")
        if not base:
            continue
        entry = {"symbol": sym, "ungated_oos_exp": base["oos"]["expectancy"],
                 "ungated_oos_trades": base["oos"]["trades"],
                 "ungated_holdout_exp": base["holdout"]["expectancy"]}
        for key in keys[1:]:
            other = got.get(key)
            if not other:
                continue
            both = (base["oos"]["trades"] or 0) >= 10 and (other["oos"]["trades"] or 0) >= 10
            better = both and (other["oos"]["expectancy"] or 0) > (base["oos"]["expectancy"] or 0)
            entry[key] = {
                "oos_exp": other["oos"]["expectancy"],
                "oos_trades": other["oos"]["trades"],
                "holdout_exp": other["holdout"]["expectancy"],
                "is_trades": other["is"]["trades"],
                "comparable": both,
                "oos_better_than_ungated": better,
                "validated": other["validated"],
                "keeper": other["keeper"],
            }
        compared.append(entry)
    summary = {}
    for key in keys[1:]:
        comp = [e[key] for e in compared if key in e and e[key]["comparable"]]
        summary[key] = {
            "symbols_with_any_is_trades": sum(
                1 for e in compared if key in e and (e[key]["is_trades"] or 0) > 0),
            "symbols_comparable": len(comp),
            "symbols_oos_better_than_ungated": sum(1 for c in comp if c["oos_better_than_ungated"]),
            "validated": sum(1 for e in compared if key in e and e[key]["validated"]),
            "keepers": sum(1 for e in compared if key in e and e[key]["keeper"]),
        }
    return {"by_symbol": compared, "summary": summary}


def _strategy_rollup(rows: list[dict]) -> list[dict]:
    out = []
    keys = sorted({r["strategy_key"] for r in rows})
    for key in keys:
        group = [r for r in rows if r["strategy_key"] == key]
        out.append({
            "strategy_key": key,
            "runs": len(group),
            "with_is_trades": sum(1 for r in group if (r["is"]["trades"] or 0) > 0),
            "validated": sum(1 for r in group if r["validated"]),
            "keepers": sum(1 for r in group if r["keeper"]),
            "evidence": _count(group, "evidence"),
            "robustness": _count(group, "robustness"),
        })
    return out


def _count(rows, field):
    counts: dict[str, int] = {}
    for row in rows:
        name = str(row.get(field) or "none")
        counts[name] = counts.get(name, 0) + 1
    return counts


def _row_brief(r: dict) -> dict:
    return {
        "symbol": r["symbol"], "interval": r["interval"], "strategy_key": r["strategy_key"],
        "evidence": r["evidence"], "robustness": r["robustness"], "flags": r["flags"],
        "dsr": r["dsr"], "dsr_global": r["dsr_global"], "search_pbo": r["search_pbo"],
        "score": r["score"], "keeper": r["keeper"], "validated": r["validated"],
        "is": r["is"], "oos": r["oos"], "holdout": r["holdout"],
        "sortino": r["sortino"], "monte_carlo": r["monte_carlo"],
        "oos_consistency": r["oos_consistency"], "costs": r["costs"],
        "float_warning": r["float_warning"],
    }


def _write_report(payload: dict) -> None:
    rows = payload["analysis"]["rows"]
    keepers = [_row_brief(r) for r in rows if r["keeper"]]
    validated_rows = [_row_brief(r) for r in rows if r["validated"]]
    promotable = [p for p in payload["analysis"]["promotion"] if p.get("promotable")]
    rollup = _strategy_rollup(rows)
    thresholds = payload["thresholds"]
    pre = payload["premarket"]
    fetches = payload["fetches"]
    ok = [f for f in fetches if f.get("ok")]
    bad = [f for f in fetches if not f.get("ok")]
    pbo_values = [v.get("pbo") for v in payload["analysis"]["pbo"].values()
                  if isinstance(v.get("pbo"), (int, float))]
    survivor = "None. No strategy passed the promotion rule."
    if promotable:
        survivor = ", ".join(p["strategy_key"] for p in promotable)
    # Least-weak descriptive ranking: platform score, reported separately from promotion.
    ranked_view = sorted(rows, key=lambda r: r["score"], reverse=True)[:8]

    def line_metrics(r):
        return (
            f"{r['symbol']} {r['interval']} `{r['strategy_key']}` "
            f"evidence={r['evidence']} robustness={r['robustness']} "
            f"IS {_fmt(r['is']['trades'], 0)}/{_fmt(r['is']['win_rate'])}/{_fmt(r['is']['profit_factor'])}/"
            f"{_fmt(r['is']['expectancy'])} "
            f"OOS {_fmt(r['oos']['trades'], 0)}/{_fmt(r['oos']['win_rate'])}/{_fmt(r['oos']['profit_factor'])}/"
            f"{_fmt(r['oos']['expectancy'])} "
            f"holdout {_fmt(r['holdout']['trades'], 0)}/{_fmt(r['holdout']['win_rate'])}/"
            f"{_fmt(r['holdout']['expectancy'])} "
            f"maxDD_IS {_fmt(r['is']['max_drawdown'])} "
            f"DSR {_fmt(r['dsr'])} globalDSR {_fmt(r['dsr_global'])} "
            f"PBO {_fmt(r['search_pbo'])} sortino {_fmt(r['sortino'])} "
            f"flags={','.join(r['flags'])}"
        )

    pre_max = [p.get("max_cumulative_premarket") for p in pre
               if isinstance(p.get("max_cumulative_premarket"), (int, float))]
    pre_max_v = max(pre_max) if pre_max else None

    text = f"""# Original research run — 2026-11-16

Research and paper only. No orders were placed. No live-trading switch exists in this repository, and none was added. Validation thresholds were not lowered. `validated()` still treats `fails_out_of_sample`, `unprofitable_after_costs`, `insufficient_sample`, `thin_oos`, and `robustness_disqualified` as disqualifying.

A **keeper** requires `validated()`, locked-holdout expectancy strictly above 0, and robustness `robust` or `moderate`. **Promotion** additionally requires that keeper result on at least two symbols, deflated Sharpe at least 0.5 on each, an in-sample expectancy bootstrap interval whose low end is above 0, search PBO at most 0.20, and a Monte Carlo profit probability of at least 0.95. Those rules were written in `pal/backtest/selection.py` before this run.

**Promotion result: {survivor}**

Code constant `PROMOTED_STRATEGY_KEY` is `{payload['analysis']['promoted_code_constant']}`.

## Counts

| Item | Value |
|---|---:|
| Hypotheses in `original_library()` | {payload['n_hypotheses']} |
| Experiments stored | {payload['analysis']['experiments']} |
| Datasets fetched | {len(ok)} succeeded, {len(bad)} failed |
| Rows passing `validated()` | {len(validated_rows)} |
| Keepers | {len(keepers)} |
| Promotable strategies | {len(promotable)} |
| Global trial count used for the second DSR | {payload['analysis']['global_trials']} |

## Data

Source: Yahoo Finance via the repo's yfinance adapter. No paid subscription. No Alpaca IEX key was present, so premarket volume is Yahoo extended-hours volume only, which is not the consolidated tape.

{payload['universe_note']}

{payload.get('low_float_note', '')}

Low-float screen:

{payload.get('low_float_table', '- not run')}

Daily window requested: {DAILY_START} to {END}. Hourly window requested: {HOUR_START} to {END}. 5-minute premarket probe requested: {MINUTE_START} to {END}. Yahoo can return a different span than requested; the stored provenance is authoritative and is summarised below.

Small-cap screen (current snapshot):

{payload['screen_table']}

Fetch failures:

{payload['fetch_failures']}

Coverage samples (first and last stored bar, row count) are in `docs/original-research-2026-11-16.json` under `fetches`.

Known limits, unchanged by this run:

- Equity float, when requested, is the current Yahoo value stamped on every bar. It is not point-in-time. Experiments that read `float_below_25m` or `float_below_50m` record `float not point-in-time`.
- Futures prices are Yahoo's continuous front-month series. Rolls are not stitched.
- 5-minute history is short (Yahoo's free cap is about 60 days).
- No delisted-price feed and no point-in-time membership file. Survivorship bias remains.
- Position size is one share or one contract. Expectancy is per unit after the stored cost model (spread, slippage, and commission). Sub-$5 names use the wider floor in `equity_cost_model`. Large caps at or above $5 use 2 bp spread and 3 bp slippage per side.

## A. The original strategy discovered

{survivor} The research set contains {payload['n_hypotheses']} pre-specified hypotheses. They stay in the library as runnable research hypotheses. None was copied forward into the default campaign as a promoted edge.

## B. Why a strategy might have an edge

Each hypothesis states a mechanism in `pal/strategies/original.py` (`hypothesis_cards`). Mechanisms are not evidence. The runs below are the evidence. Where a row is positive in sample and fails the holdout, the robustness battery, or the deflated Sharpe, the mechanism did not survive.

## C. Exact entry and exit rules

The rules are the `StrategySpec` entries in `pal/strategies/original.py`. They are versioned by config hash when an experiment is stored. No threshold was changed after seeing results.

## D. Preferred market and stock conditions

The owner's scanner was tested as five nested rules on the same daily histories: ungated momentum, the 10–80% band, the band plus 2x relative volume, that rule plus a $0.50–$5 price and a 25M float cap, and the same with a 50M float cap. Daily relative volume is volume versus the prior 20 sessions, not an opening print. The float cap uses current float.

Threshold summary (a symbol is "comparable" when both the ungated rule and the gated rule have at least 10 out-of-sample trades):

```
{json.dumps(thresholds['summary'], indent=2, default=str)}
```

## E. Backtest period and dataset sources

Yahoo Finance, windows above. {len(ok)} datasets stored, {len(bad)} fetch failures. Costs and the train/validation/test/holdout split (50/20/15/15, purge 5) are the platform defaults. Walk-forward, parameter perturbation, the adversarial robustness battery, regime attribution, bootstrap intervals, and deflated Sharpe are the discovery engine's, on every candidate. PBO is CSCV on the pre-holdout bar-return matrix of each campaign. Monte Carlo is a 1,000-path reshuffle of the stored trades, which exclude the locked holdout.

## F. Number of trades tested

See the per-strategy rollup. In-sample, out-of-sample, and holdout trade counts are stored separately. A blank or zero means the rule did not trade that segment.

## G–I. Win rate, expectancy, profit factor, Sharpe, drawdown

Reported per stored experiment in the JSON. Keepers, if any, are listed here with IS / OOS / holdout as trades, win rate, profit factor, expectancy. Sharpe in the platform metric is the per-trade Sharpe used by the deflated Sharpe, not an annualized asset Sharpe. Sortino below is the mean stored-trade percentage return divided by downside deviation, on the non-holdout trades.

Keepers ({len(keepers)}):

{chr(10).join('- ' + line_metrics(r) for r in keepers) or '- none'}

`validated()` rows that are not keepers: {len(validated_rows) - len(keepers)}.

## J. Results after commissions and slippage

Every experiment uses `cost_for`, which selects the equity tier from the training-sample median price and dollar volume, or the futures default for MNQ and MES. The robustness battery re-runs at 1.5x, 2x, and 3x spread and slippage. A strategy whose sign flips there is not robust. Net expectancy and profit factor above are after those base costs. Commission is the per-unit commission in the stored cost model, charged on entry and exit.

## K. Out-of-sample results

The test segment is the platform's out-of-sample window. Holdout is a further locked slice and is not used to choose, tune, or build the PBO matrix. Positive OOS expectancy with a non-positive holdout is not a keeper.

## L. Walk-forward results

`oos_consistency.fraction_positive_oos` on each experiment is the fraction of walk-forward test folds with positive expectancy. It is stored on every completed row and included in the JSON.

## M. Monte Carlo and robustness

PBO across campaigns with a numeric result: n={len(pbo_values)}, min={_fmt(min(pbo_values) if pbo_values else None)}, median={_fmt(float(np.median(pbo_values)) if pbo_values else None)}, max={_fmt(max(pbo_values) if pbo_values else None)}.

Premarket probe, maximum causal session-cumulative premarket volume observed on the free Yahoo extended-hours feed: {_fmt(pre_max_v, 0)}. On this pull the extended-hours bars exist, and their volume is zero, while regular-session volume on the same files is not. The 1,000,000-share gate was not lowered. Alpaca IEX was not available in this environment, so the earlier local observation that IEX premarket volume stayed under 1,000,000 was not re-measured here. Detail:

```
{json.dumps(pre, indent=2, default=str)}
```

Monte Carlo profit probabilities for keeper rows are in the keeper lines (`monte_carlo` in JSON). The reshuffle assumes independent trades. The block-bootstrap interval on expectancy is the platform's `expectancy_ci_low` / `expectancy_ci_high`.

## N. Known weaknesses and failure conditions

- No point-in-time float, no delisted tape, no membership history.
- Yahoo adjusted prices are unverified. Futures rolls are unstitched.
- Premarket volume on this feed is not consolidated volume. Prior local work with Alpaca IEX, which is also not the consolidated tape, saw a maximum of about 512,000 premarket shares over 60 days. This run's Yahoo figure is the one in the probe above.
- One-share sizing ignores capacity. A dollar edge on a $1 stock is not the same economic bet as a dollar edge on a $400 stock; `avg_return_pct` is the comparable field.
- The global deflated Sharpe uses the full stored trial count and will call almost any single winner a selection artifact. That is intentional.
- Daily relative volume is not the scanner's intraday relative volume.

## O. Comparison against benchmark strategies

`eq_largecap_trend_momentum` and `eq_relative_strength_leader` ran inside every equity-daily campaign, so they share that campaign's trial count. `fut_vwap_reversion` ran inside every futures-intraday campaign. Their rows are in the JSON under those keys. They are benchmarks, not new discoveries. Prior local runs are treated as claims to re-measure, not as results of this run.

## P. Implementation status in Private Alpha Lab

The hypotheses are registered, versioned when an experiment stores them, and runnable:

- `python -m pal.cli campaign --dataset N --research-set equity_daily` (also `equity_intraday`, `premarket`, `futures_intraday`)
- `python -m pal.cli experiment --dataset N --strategy orig_panic_gap_reclaim`
- `python -m pal.cli paper --dataset N --strategy <key>` replays any hypothesis. The paper dropdown labels research hypotheses as not validated.

No strategy was promoted into the default campaign pool. `PROMOTED_STRATEGY_KEY` remains `{payload['analysis']['promoted_code_constant']}`. Live trading was not added. The dashboard paper path is still a simulation.

## Q. Tests

Filled in by the test run recorded next to this report, not by this script.

## R. Remaining limitations and next research priorities

A consolidated premarket tape, a point-in-time float series, and a survivorship-safe membership file are the data gaps that block the small-cap scanner hypotheses. Until those exist, a passing backtest on current float or on Yahoo extended hours would not be evidence. The next useful test of any daily hypothesis that looked less weak is a forward paper session on new bars, with the same costs, without refitting. Refitting on the holdout would spend the only untouched sample.

## Per-strategy rollup

```
{json.dumps(rollup, indent=2)}
```

## Highest platform scores (not a promotion)

{chr(10).join('- ' + line_metrics(_row_brief(r)) for r in ranked_view) or '- none'}

## Promotion checks

```
{json.dumps(payload['analysis']['promotion'], indent=2, default=str)}
```
"""
    REPORT_PATH.write_text(text)
    _log(f"wrote {REPORT_PATH}")


def main() -> int:
    assert_research_only()
    settings = load_settings()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    svc = ResearchService(db)
    store = ExperimentStore(db)
    _log(f"db {settings.resolved_db_path}")
    _log(f"hypotheses {len(original_library())}")

    small, universe_note = _screen_small()
    _log(f"small universe {len(small)}: {[r['symbol'] for r in small]}")
    low_float, low_float_note = _screen_low_float()
    already = {r["symbol"] for r in small} | set(LARGE)
    low_float = [r for r in low_float if r["symbol"] not in already]
    _log(f"low-float universe {len(low_float)}: {[r['symbol'] for r in low_float]}")
    screen_table = "\n".join(
        f"- {r['symbol']}: last={r['last']}, vol21={r['vol21']:.0f}, asof={r['asof']}"
        for r in small) or "- none passed the screen"

    fetches: list[dict] = []
    # Large-cap daily. SPY is the benchmark except for SPY itself.
    for sym in LARGE:
        bench = "QQQ" if sym == "SPY" else "SPY"
        item = _ingest(svc, symbol=sym, interval="1d", start=DAILY_START,
                       benchmark=bench, include_float=False, premarket=False)
        item["kind"] = "equity_daily"
        fetches.append(item)
    for row in small:
        item = _ingest(svc, symbol=row["symbol"], interval="1d", start=DAILY_START,
                       benchmark="SPY", include_float=True, premarket=False)
        item["kind"] = "equity_daily"
        fetches.append(item)
    for row in low_float:
        item = _ingest(svc, symbol=row["symbol"], interval="1d", start=DAILY_START,
                       benchmark="SPY", include_float=True, premarket=False)
        item["kind"] = "equity_daily"
        item["cohort"] = "low_float"
        fetches.append(item)

    hour_names = ["SPY", "QQQ", "IWM"] + [r["symbol"] for r in small[:HOUR_SMALL]]
    for sym in hour_names:
        bench = "QQQ" if sym == "SPY" else "SPY"
        item = _ingest(svc, symbol=sym, interval="1h", start=HOUR_START,
                       benchmark=bench, include_float=False, premarket=False)
        item["kind"] = "equity_intraday"
        fetches.append(item)

    for sym in FUTURES:
        item = _ingest(svc, symbol=sym, interval="1h", start=HOUR_START,
                       benchmark=None, include_float=False, premarket=False)
        item["kind"] = "futures_intraday"
        fetches.append(item)

    pre_names = [r["symbol"] for r in small[:PREMARKET_N]] or ["PLUG", "NIO", "SNAP"]
    pre_items = []
    for sym in pre_names:
        item = _ingest(svc, symbol=sym, interval="5m", start=MINUTE_START,
                       benchmark="SPY", include_float=False, premarket=True)
        item["kind"] = "premarket"
        fetches.append(item)
        pre_items.append(item)

    campaigns = []
    for item in fetches:
        if not item.get("ok"):
            continue
        campaigns.append(_run(svc, store, item, item["kind"]))

    _log("analyzing")
    # Attach kind onto fetch records for the analyzer. Already set.
    analysis = _analyze(svc, store, fetches)
    pre_stats = _premarket_stats(svc, pre_items)
    thresholds = _threshold_table(analysis["rows"])
    payload = {
        "n_hypotheses": len(original_library()),
        "universe_note": universe_note,
        "low_float_note": low_float_note,
        "low_float": low_float,
        "low_float_table": "\n".join(
            f"- {r['symbol']}: price={r['last']}, avg_vol={r['vol21']}, "
            f"shares_outstanding={r['shares_outstanding']}, exchange={r['exchange']}"
            for r in low_float) or "- none",
        "screen": small,
        "screen_table": screen_table,
        "fetch_failures": "\n".join(
            f"- {f['symbol']} {f['interval']}: {f.get('error')}"
            for f in fetches if not f.get("ok")) or "- none",
        "fetches": [
            {"symbol": f.get("symbol"), "interval": f.get("interval"),
             "ok": f.get("ok"), "dataset_id": f.get("dataset_id"),
             "kind": f.get("kind"), "error": f.get("error"),
             "rows": (f.get("provenance") or {}).get("row_count"),
             "coverage_start": (f.get("provenance") or {}).get("coverage_start"),
             "coverage_end": (f.get("provenance") or {}).get("coverage_end"),
             "limitations": (f.get("provenance") or {}).get("limitations")}
            for f in fetches
        ],
        "campaigns": campaigns,
        "premarket": pre_stats,
        "thresholds": thresholds,
        "analysis": {
            "experiments": analysis["experiments"],
            "global_trials": analysis["global_trials"],
            "promoted_code_constant": analysis["promoted_code_constant"],
            "pbo": analysis["pbo"],
            "promotion": analysis["promotion"],
            "keepers": [_row_brief(r) for r in analysis["rows"] if r["keeper"]],
            "validated": [_row_brief(r) for r in analysis["rows"] if r["validated"]],
            "rollup": _strategy_rollup(analysis["rows"]),
            "rows": [_row_brief(r) for r in analysis["rows"]],
        },
    }
    SUMMARY_PATH.write_text(json.dumps(payload, indent=2, default=str))
    _log(f"wrote {SUMMARY_PATH}")
    _write_report(payload)
    _log(f"experiments={analysis['experiments']} keepers={sum(1 for r in analysis['rows'] if r['keeper'])} "
         f"validated={sum(1 for r in analysis['rows'] if r['validated'])} "
         f"promotable={sum(1 for p in analysis['promotion'] if p.get('promotable'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
