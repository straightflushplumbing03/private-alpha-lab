"""Phase 8: run the full pre-breakout research pipeline and write the reports.

One entry point that does, in order and honestly:

1. coverage  — measure what data exists and what is missing,
2. universe  — build the point-in-time $0.50-$5.00 small-cap universe,
3. labels    — label +30%/5d, +50%/10d, +100%/20d outcomes,
4. footprint — compute causal pre-breakout features,
5. study     — winners vs matched failures, with FDR correction,
6. directional test — is a feature an edge or just a volatility proxy,
7. tournament — candidate strategies through the validation gauntlet,
8. reports   — write markdown + json deliverables.

Everything is measured from bars actually on disk. If a stage cannot reach a
defensible conclusion the report says so; nothing is invented.
"""

from __future__ import annotations

import json
import pickle
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from pal.prebreakout import PRICE_MAX, PRICE_MIN, STUDY_END, STUDY_START
from pal.prebreakout.breakouts import DOWN_OUTCOMES, base_rates, label_all
from pal.prebreakout.coverage import build_coverage_report
from pal.prebreakout.study import build_panel, run_study
from pal.prebreakout.tournament import run_tournament
from pal.prebreakout.validation import _top_quantile_eval

FEATURES_TO_TEST = [
    "quiet_accumulation", "recovery_after_weakness", "liquidity_trend",
    "volume_distribution_shift", "rel_volume_1d", "rel_volume_5d",
    "rel_volume_20d", "volatility_squeeze", "range_contraction_streak",
    "resistance_absorption_20d", "support_tests_10d", "support_tests_20d",
    "dollar_volume_accel", "gap_persistence", "closing_strength",
    "overnight_change",
]


def _directional_edges(bars, label: str, down_label: str,
                       features: list[str]) -> dict[str, float]:
    """Compute the directional edge for many features from two shared panels.

    Building the panels once and testing every feature against them is far
    cheaper than rebuilding a panel per feature, and gives identical numbers.
    ``directional`` = Cliff δ(upside) − |Cliff δ(downside)|: positive means the
    feature carries directional information, not merely volatility.
    """
    up_panel = build_panel(bars, label_all(bars), label=label)
    dn_panel = build_panel(bars, label_all(bars, outcomes=DOWN_OUTCOMES),
                           label=down_label)
    up = run_study(up_panel, label=label, features=features) if not up_panel.empty else None
    dn = run_study(dn_panel, label=down_label, features=features) if not dn_panel.empty else None
    up_map = {t.feature: t.cliff_delta for t in (up.tests if up else [])}
    dn_map = {t.feature: t.cliff_delta for t in (dn.tests if dn else [])}
    out: dict[str, float] = {}
    for feat in features:
        cu = up_map.get(feat, float("nan"))
        cd = dn_map.get(feat, float("nan"))
        if cu != cu:
            out[feat] = float("nan")
        elif cd != cd:
            out[feat] = float(cu)
        else:
            out[feat] = float(cu - abs(cd))
    return out


def run_pipeline(
    bars: dict[str, pd.DataFrame],
    meta: pd.DataFrame | None = None,
    *,
    out_dir: str | Path = "docs/prebreakout",
    data_dir: str | Path = "data/prebreakout",
    label: str = "up100_20d",
    down_label: str = "down30_5d",
) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    # 1. coverage
    coverage = build_coverage_report(bars, meta, price_min=PRICE_MIN, price_max=PRICE_MAX)

    # 2/3. labels
    outcomes = label_all(bars)
    rates = base_rates(outcomes)

    # 4/5. study on the headline label
    panel = build_panel(bars, outcomes, label=label)
    study = run_study(panel, label=label, features=FEATURES_TO_TEST)

    # 6. directional test across all features from two shared panels
    directional = _directional_edges(bars, label, down_label, FEATURES_TO_TEST)

    # 7. tournament
    tour = run_tournament(panel, directional=directional)

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "study_window": {"start": STUDY_START, "end": STUDY_END},
        "label": label,
        "symbols": len(bars),
        "coverage": coverage.to_dict(),
        "base_rates": rates,
        "panel_rows": int(len(panel)),
        "panel_breakouts": int(panel["hit"].astype(bool).sum()) if not panel.empty else 0,
        "study": study.to_dict(),
        "directional": {k: (None if v != v else round(v, 4)) for k, v in directional.items()},
        "tournament": tour.to_dict(),
    }

    (out_dir / "run_result.json").write_text(json.dumps(result, indent=2, default=str))
    _write_reports(result, out_dir)
    return result


def _fmt_pct(x):
    return "n/a" if x is None else f"{x*100:.1f}%"


def _write_reports(result: dict, out_dir: Path) -> None:
    cov = result["coverage"]
    lines = []
    w = lines.append
    w("# Pre-breakout discovery: data coverage report")
    w("")
    w(f"Generated {result['generated_at']} for {result['study_window']['start']} "
      f"to {result['study_window']['end']}.")
    w("")
    w("## What was measured")
    w("")
    w(f"- Symbols requested: **{cov['symbols_requested']}**")
    w(f"- Symbols with usable daily bars: **{cov['symbols_with_data']}**")
    w(f"- Symbols that returned nothing: **{cov['symbols_failed']}**")
    w(f"- Total daily bars: **{cov['total_bars']}**")
    w(f"- Distinct sessions covered: **{cov['sessions_covered']}**")
    w(f"- Bar rows inside the $0.50-$5.00 band: **{cov['price_band_rows']}**")
    w("")
    w("## What is genuinely available")
    w("")
    w("| Capability | Available |")
    w("|---|---|")
    w(f"| Daily OHLCV (survivors) | yes |")
    w(f"| Intraday OHLCV (2021-2026) | {'yes' if cov['intraday_available'] else '**no**'} |")
    w(f"| Premarket volume (consolidated) | {'yes' if cov['premarket_volume_available'] else '**no**'} |")
    w(f"| Point-in-time float | {'yes' if cov['float_pit_available'] else '**no**'} |")
    w(f"| Delisted/bankrupt prices | {'yes' if cov['delisted_prices_available'] else '**no**'} |")
    w(f"| Bid/ask spreads | {'yes' if cov['spreads_available'] else '**no**'} |")
    w(f"| Historical news timestamps | {'yes' if cov['news_timestamps_available'] else '**no**'} |")
    w(f"| Verified corporate actions | {'yes' if cov['corporate_actions_available'] else '**no**'} |")
    w("")
    w("## Gaps (these bound what this study can claim)")
    w("")
    for g in cov["gaps"]:
        w(f"- {g}")
    w("")
    w("## Survivorship")
    w("")
    w(cov["survivorship_note"])
    w("")
    (out_dir / "01_DATA_COVERAGE.md").write_text("\n".join(lines))

    # study report
    lines = []
    w = lines.append
    w("# Pre-breakout characteristics study")
    w("")
    w(f"Outcome: **{result['label']}** (a +100% move within 20 trading days, "
      f"measured from the observation close).")
    w(f"Observations: **{result['panel_rows']}**, of which "
      f"**{result['panel_breakouts']}** were breakouts.")
    w("")
    w("## Base rates (the bar any signal must clear)")
    w("")
    w("| Outcome | n | hits | base rate | median MFE | median MAE |")
    w("|---|---|---|---|---|---|")
    for lab, r in result["base_rates"].items():
        w(f"| {lab} | {r['n']} | {r['hits']} | {_fmt_pct(r['base_rate'])} | "
          f"{_fmt_pct(r['median_max_favorable'])} | {_fmt_pct(r['median_max_adverse'])} |")
    w("")
    w("## Feature separation (winners vs matched failures, BH-corrected)")
    w("")
    w("| Feature | n up | n ctl | mean up | mean ctl | Cliff δ | p | q | directional | verdict |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    dirn = result["directional"]
    for t in result["study"]["tests"]:
        d = dirn.get(t["feature"])
        verdict = "signal" if t["significant"] else "no"
        w(f"| {t['feature']} | {t['n_breakout']} | {t['n_control']} | "
          f"{t['mean_breakout']:.3f} | {t['mean_control']:.3f} | {t['cliff_delta']:+.3f} | "
          f"{t['p_value']:.2e} | {t['q_value']:.3f} | "
          f"{'n/a' if d is None else f'{d:+.3f}'} | {verdict} |")
    w("")
    w("## The directional test (edge vs volatility proxy)")
    w("")
    w("A feature that separates future breakouts must not separate future crashes "
      "just as strongly, or it is only detecting volatility. `directional` = "
      "Cliff δ(upside) − |Cliff δ(downside)|. Positive means genuine directional "
      "information.")
    w("")
    for feat, d in sorted(dirn.items(), key=lambda kv: (kv[1] is None, -(kv[1] or 0))):
        if d is None:
            w(f"- `{feat}`: not measurable")
        else:
            tag = "directional" if d >= 0.05 else "volatility proxy"
            w(f"- `{feat}`: {d:+.3f} — {tag}")
    w("")
    (out_dir / "02_CHARACTERISTICS_STUDY.md").write_text("\n".join(lines))

    # tournament report
    lines = []
    w = lines.append
    w("# Strategy tournament and validation")
    w("")
    w("Each candidate is judged on chronological train / validation / test splits "
      "with a frozen score. A candidate is validated only if the top decile beats "
      "the base rate on the untouched test slice with a Bonferroni-corrected "
      "p-value and a lift that is consistent between validation and test.")
    w("")
    w(f"**Winner: {result['tournament']['winner'] or 'none — no candidate survived validation'}**")
    w("")
    w("| Candidate | Verdict | Train lift | Validation lift | Test lift |")
    w("|---|---|---|---|---|")
    for c in result["tournament"]["candidates"]:
        rep = c.get("report") or {}
        sl = {s["name"]: s["lift"] for s in rep.get("slices", [])}
        w(f"| {c['key']} | {c['verdict']} | {c['train_lift']} | "
          f"{sl.get('validation', 'n/a')} | {sl.get('test', 'n/a')} |")
    w("")
    w("## Rejected strategies")
    w("")
    rejected = [c for c in result["tournament"]["candidates"] if c["verdict"] != "validated"]
    if not rejected:
        w("None.")
    for c in rejected:
        rep = c.get("report") or {}
        reasons = rep.get("reasons") or ["not validated"]
        w(f"- **{c['key']}**: {'; '.join(reasons)}")
    w("")
    w("## Notes")
    w("")
    for n in result["tournament"]["notes"]:
        w(f"- {n}")
    w("")
    (out_dir / "03_STRATEGY_TOURNAMENT.md").write_text("\n".join(lines))
