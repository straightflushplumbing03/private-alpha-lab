"""Run the QQQ options research end to end and write the deliverables.

Stages, in order and each honest about its limits:

1. data check — what intraday bars and option quotes actually exist,
2. signal study — the three strategies over every available session,
3. shadow tracking — underlying-proxy outcomes, labelled as a proxy,
4. validation — chronological, walk-forward, FDR, DSR, regimes, holdout lock,
5. readiness — the premarket report for the target session,
6. reports — markdown deliverables under ``docs/qqq_options``.

No option P&L is produced. ``claim_profitability`` refuses a positive verdict on
proxy data, and that refusal is written into the report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from pal.config import assert_research_only
from pal.qqq_options import (
    FILL_MODELS,
    SHADOW_LABEL,
    STRATEGY_IDS,
    TARGET_SESSION,
)
from pal.qqq_options import options_data
from pal.qqq_options.readiness import build_readiness
from pal.qqq_options.shadow import risk_gate, run_shadow, summarize
from pal.qqq_options.signals import detect, session_dates
from pal.qqq_options.validation import (
    claim_profitability,
    one_sample_stats,
    run_validation,
    stability_report,
)


def _bars(interval: str, period: str = "60d") -> pd.DataFrame:
    import yfinance as yf
    df = yf.Ticker("QQQ").history(period=period, interval=interval, prepost=False)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.reset_index()
    df.columns = [str(c).lower() for c in df.columns]
    tcol = "datetime" if "datetime" in df.columns else df.columns[0]
    df["ts"] = pd.to_datetime(df[tcol], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return df[["ts", "open", "high", "low", "close", "volume"]]


def _confirmation_bars() -> dict[str, pd.DataFrame]:
    out = {}
    for sym in ("SPY", "^NDX"):
        try:
            import yfinance as yf
            df = yf.Ticker(sym).history(period="60d", interval="5m", prepost=False)
            if df is None or df.empty:
                continue
            df = df.reset_index()
            df.columns = [str(c).lower() for c in df.columns]
            tcol = "datetime" if "datetime" in df.columns else df.columns[0]
            df["ts"] = pd.to_datetime(df[tcol], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            out[sym] = df[["ts", "open", "high", "low", "close", "volume"]]
        except Exception:  # noqa: BLE001
            continue
    return out


def _sweep_parameters(f5, f15, dates) -> list[dict]:
    """Re-run the ORB strategy across perturbed relative-volume thresholds.

    This is the parameter-stability probe: if the edge only exists at one
    threshold, that is a fragile result and the report says so.
    """
    from pal.qqq_options.signals import opening_range, prepare, orb15_vwap_retest
    from pal.qqq_options.shadow import simulate_shadow
    out = []
    for rvol in (1.2, 1.5, 1.8, 2.2):
        sigs = []
        f5p = prepare(f5)
        for d in dates:
            orb = opening_range(f5, d)
            if orb is None:
                continue
            sigs.extend(orb15_vwap_retest(f5p, d, orb, rvol_min=rvol))
        if not sigs:
            out.append({"name": f"rvol>={rvol}", "n": 0, "mean_pct": None})
            continue
        trades = run_shadow(sigs, f5)
        r = trades["underlying_return_pct"].dropna()
        out.append({"name": f"rvol>={rvol}", "n": len(r),
                    "mean_pct": round(float(r.mean()), 6) if len(r) else None})
    return out


def run(out_dir: str | Path = "docs/qqq_options",
        *, session: str = TARGET_SESSION,
        check_network: bool = True) -> dict:
    assert_research_only()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).isoformat()

    f5 = _bars("5m")
    f15 = _bars("15m")
    data = {
        "f5_bars": len(f5), "f15_bars": len(f15),
        "first": f5["ts"].iloc[0][:10] if not f5.empty else None,
        "last": f5["ts"].iloc[-1][:10] if not f5.empty else None,
    }
    if f5.empty or f15.empty:
        result = {"generated_at": generated, "error": "no QQQ intraday bars",
                  "data": data}
        (out_dir / "run_result.json").write_text(json.dumps(result, indent=2))
        return result

    dates = session_dates(f5)
    all_signals = []
    for d in dates:
        all_signals.extend(detect(f5, f15, d))
    trades = run_shadow(all_signals, f5)
    summary = summarize(trades)

    report = run_validation(trades, n_trials=len(STRATEGY_IDS) * 4)
    stability = stability_report(trades, "orb15_vwap_retest",
                                 parameter_sets=_sweep_parameters(f5, f15, dates))
    verdict = claim_profitability(report)

    readiness = build_readiness(session, check_network=check_network)

    # Option quote quality for the target session.
    chain_quality = {}
    if check_network:
        for exp in (readiness.expiries.get("zero_dte", [])[:1]
                    + readiness.expiries.get("one_to_three_dte", [])[:1]):
            snap = options_data.fetch_chain(exp)
            chain_quality[exp] = snap.to_dict()

    result = {
        "generated_at": generated,
        "label": SHADOW_LABEL,
        "session": session,
        "data": data,
        "sessions": len(dates),
        "signals": len(all_signals),
        "signals_by_strategy": _counts(all_signals),
        "shadow_summary": summary,
        "risk_gate": risk_gate(trades),
        "validation": report.to_dict(),
        "stability": stability,
        "profitability": verdict,
        "readiness": readiness.to_dict(),
        "chain_quality": chain_quality,
        "fill_models": list(FILL_MODELS),
        "option_pnl_available": False,
    }
    (out_dir / "run_result.json").write_text(json.dumps(result, indent=2, default=str))
    trades.to_csv(out_dir / "shadow_trades.csv", index=False)
    _write_reports(result, out_dir)
    return result


def _counts(signals) -> dict:
    out: dict[str, int] = {}
    for s in signals:
        out[s.strategy] = out.get(s.strategy, 0) + 1
    return out


def _pct(x):
    return "n/a" if x is None else f"{x*100:+.3f}%"


def _write_reports(result: dict, out_dir: Path) -> None:
    w = None
    lines: list[str] = []
    w = lines.append
    w("# QQQ options momentum: research report")
    w("")
    w(f"Generated {result['generated_at']} for the {result['session']} session.")
    w("")
    w(f"**Study label: `{result['label']}`.** Every performance number below is an")
    w("underlying percentage move. It is **not** an option return. Option quotes")
    w("were unavailable, so no option P&L is reported anywhere in this document.")
    w("")
    w("## Data actually used")
    w("")
    d = result["data"]
    w(f"- QQQ 5-minute bars: **{d['f5_bars']}**, covering {d['first']} to {d['last']}")
    w(f"- QQQ 15-minute bars: **{d['f15_bars']}**")
    w(f"- Sessions studied: **{result['sessions']}**")
    w("")
    w("Yahoo caps 5-minute history at roughly 60 days, so this window is the "
      "honest limit of free intraday data. It is not the multi-year sample a "
      "durable conclusion would need.")
    w("")
    w("## Signals found")
    w("")
    w(f"Total: **{result['signals']}**")
    w("")
    w("| Strategy | Signals |")
    w("|---|---|")
    for k, v in result["signals_by_strategy"].items():
        w(f"| {k} | {v} |")
    w("")
    s = result["shadow_summary"]
    w("## Shadow outcomes (underlying proxy)")
    w("")
    w(f"- Trades: **{s.get('trades')}**")
    w(f"- Win rate: **{s.get('win_rate')}**")
    w(f"- Expectancy: **{_pct(s.get('expectancy_pct'))}** per trade")
    w(f"- Average winner: {_pct(s.get('avg_winner_pct'))}, "
      f"average loser: {_pct(s.get('avg_loser_pct'))}")
    w("")
    w("| Strategy | Trades | Expectancy | Win rate |")
    w("|---|---|---|---|")
    for k, v in s.get("by_strategy", {}).items():
        w(f"| {k} | {v['trades']} | {_pct(v['expectancy_pct'])} | {v['win_rate']} |")
    w("")
    v = result["validation"]
    w("## Validation")
    w("")
    w(f"**Verdict: {v['verdict']}**")
    for r in v["reasons"]:
        w(f"- {r}")
    w("")
    if v["results"]:
        w("| Strategy | n | mean | t | p | q (FDR) | PF | DSR |")
        w("|---|---|---|---|---|---|---|---|")
        for r in v["results"]:
            w(f"| {r['strategy']} | {r['n']} | {_pct(r['mean_pct'])} | {r['t']} | "
              f"{r['p']} | {r['q']} | {r['profit_factor']} | {r['dsr']} |")
        w("")
    h = v["holdout"]
    w(f"Holdout (scored once): n={h.get('n')}, mean={_pct(h.get('mean_pct'))}, "
      f"positive={h.get('positive')}")
    w("")
    if v["walk_forward"]:
        pos = sum(1 for f in v["walk_forward"] if f["test_positive"])
        w(f"Walk-forward folds positive: {pos}/{len(v['walk_forward'])}")
    w("")
    st = result["stability"]
    w("## Parameter stability")
    w("")
    if st.get("assessed"):
        w(f"Positive across {st['positive_sets']}/{st['sets']} parameter sets. "
          f"Stable: **{st['stable']}**")
        w("")
        w("| Parameter set | Trades | Mean |")
        w("|---|---|---|")
        for p in st.get("detail", []):
            w(f"| {p['name']} | {p['n']} | {_pct(p.get('mean_pct'))} |")
    else:
        w(st.get("reason", "not assessed"))
    w("")
    pf = result["profitability"]
    w("## Profitability")
    w("")
    w(f"**{pf['claim']}** — {pf['reason']}")
    w("")
    (out_dir / "01_RESEARCH_REPORT.md").write_text("\n".join(lines))

    # readiness report
    lines = []
    w = lines.append
    rd = result["readiness"]
    w(f"# Premarket readiness: {rd['session']}")
    w("")
    w(f"**{rd['verdict']}**")
    w("")
    w("| Input | Status | Detail |")
    w("|---|---|---|")
    for i in rd["inputs"]:
        w(f"| {i['name']} | {i['status']} | {i['detail']} |")
    w("")
    q = rd.get("quote_readiness", {})
    if q:
        w(f"Option contracts: {q.get('contracts')} seen, {q.get('quoted')} quoted, "
          f"{q.get('tradable')} tradable.")
        w("")
    w("## Blockers")
    w("")
    for b in rd["blockers"]:
        w(f"- {b}")
    w("")
    r = rd["risk"]
    w("## Risk limits (simulated)")
    w("")
    w(f"- Paper account: ${r['paper_account']:,.0f}")
    w(f"- Max daily loss: ${r['max_daily_loss']:,.0f}")
    w(f"- Max risk per trade: ${r['max_risk_per_trade']:,.0f}")
    w(f"- Live trading: **{r['live_trading']}**, order routing: **{r['order_routing']}**")
    w("")
    (out_dir / "02_PREMARKET_READINESS.md").write_text("\n".join(lines))

    # data limitations
    lines = []
    w = lines.append
    w("# QQQ options: data limitations")
    w("")
    for gap in options_data.DATA_GAPS:
        w(f"- {gap}")
    w("")
    w("## What this means for any claim")
    w("")
    w("Because option quotes are missing, this engine can say whether the three")
    w("momentum setups have directional skill on the underlying. It cannot say")
    w("whether buying calls or puts on those setups makes money, because the")
    w("premium paid and the price received are unknown. Any figure presented as an")
    w("option return here would be fabricated, so none is presented.")
    w("")
    (out_dir / "03_DATA_LIMITATIONS.md").write_text("\n".join(lines))
