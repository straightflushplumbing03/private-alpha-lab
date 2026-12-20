"""Phase 7: daily paper research scanner.

Finds qualifying stocks *before* an obvious breakout, scores them, and explains
in plain language why each one is on the list, what would invalidate it, and
what the risks are. Every signal is recorded, including the ones that later
fail, because a scanner that only keeps its winners is a marketing brochure.

There is no order path. ``pal.config.assert_research_only`` is called before a
scan runs, and this module imports no broker client.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout import PRICE_MAX, PRICE_MIN
from pal.prebreakout.footprint import compute_footprint
from pal.prebreakout.score import ScoreModel, score_panel


@dataclass
class Signal:
    symbol: str
    as_of: str
    score: float
    price: float
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    entry_condition: str = ""
    invalidation: str = ""
    features: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    def explain(self) -> str:
        lines = [f"{self.symbol} @ {self.as_of}  score={self.score:.2f}  price=${self.price:.2f}"]
        if self.reasons:
            lines.append("  why:")
            lines.extend(f"    - {r}" for r in self.reasons)
        if self.risks:
            lines.append("  risks:")
            lines.extend(f"    - {r}" for r in self.risks)
        if self.entry_condition:
            lines.append(f"  entry: {self.entry_condition}")
        if self.invalidation:
            lines.append(f"  invalid if: {self.invalidation}")
        return "\n".join(lines)


@dataclass
class ScanResult:
    as_of: str
    signals: list[Signal] = field(default_factory=list)
    universe_size: int = 0
    scanned: int = 0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"as_of": self.as_of, "universe_size": self.universe_size,
                "scanned": self.scanned, "notes": self.notes,
                "signals": [s.to_dict() for s in self.signals]}


def _explain_row(sym: str, row: pd.Series, score: float) -> Signal:
    """Turn a feature row into human-readable reasons, risks and levels."""
    reasons: list[str] = []
    risks: list[str] = []
    feats: dict = {}

    def val(name):
        v = row.get(name)
        return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)

    qa = val("quiet_accumulation")
    if qa is not None and qa > 0.25:
        reasons.append(f"quiet accumulation: volume building with price flat "
                       f"(score {qa:.2f})")
    vs = val("volatility_squeeze")
    if vs is not None and vs < 0.85:
        reasons.append(f"volatility compression: 5-day range is {vs:.2f}x the "
                       f"20-day range")
    rv = val("rel_volume_5d")
    if rv is not None and rv > 1.3:
        reasons.append(f"relative volume rising: 5-day average {rv:.2f}x normal")
    sup = val("support_tests_20d")
    if sup is not None and sup >= 3:
        reasons.append(f"support being tested repeatedly ({int(sup)} sessions "
                       f"near the 20-day low, holding)")
    rec = val("recovery_after_weakness")
    if rec is not None and rec > 0.2:
        reasons.append(f"recovering off a 20-day low (+{rec*100:.0f}%) after a "
                       f"prior drawdown")
    cst = val("closing_strength")
    if cst is not None and cst > 0.6:
        reasons.append(f"closing near the day's high (close location {cst:.2f})")
    rcs = val("range_contraction_streak")
    if rcs is not None and rcs >= 2:
        reasons.append(f"{int(rcs)} consecutive sessions with a below-median range")

    if rv is not None and rv > 3.0:
        risks.append(f"volume already elevated ({rv:.1f}x); the move may have started")
    if vs is not None and vs > 1.6:
        risks.append("volatility already expanding; entry risk is higher")
    risks.append("low-priced small caps are dilution-prone; verify share "
                 "authorisation and any shelf/ATM offering")
    risks.append("no consolidated premarket volume or bid/ask spread is available "
                 "here, so true liquidity may be worse than the close suggests")
    risks.append("catalyst timing is unverified: no historical news feed is "
                 "available in this environment")

    price = float(row.get("close", float("nan")))
    low20 = row.get("low_20d")
    entry = "wait for a close above the 20-day high on above-average volume"
    invalidation = "a close below the recent 20-day low"
    if low20 is not None and not (isinstance(low20, float) and np.isnan(low20)):
        invalidation = f"a close below ${float(low20):.2f} (the 20-day low)"

    for name in ("quiet_accumulation", "rel_volume_5d", "volatility_squeeze",
                 "support_tests_20d", "recovery_after_weakness",
                 "closing_strength", "range_contraction_streak"):
        v = val(name)
        if v is not None:
            feats[name] = round(v, 4)

    return Signal(symbol=sym, as_of=str(row.get("as_of", ""))[:10],
                  score=round(float(score), 4), price=round(price, 4),
                  reasons=reasons, risks=risks, entry_condition=entry,
                  invalidation=invalidation, features=feats)


def scan(
    bars: dict[str, pd.DataFrame],
    model: ScoreModel,
    *,
    as_of: str | None = None,
    min_price: float = PRICE_MIN,
    max_price: float = PRICE_MAX,
    top_n: int = 25,
    min_score: float | None = None,
    explanations: bool = True,
) -> ScanResult:
    """Score the most recent session for every symbol and return the top names.

    ``as_of`` selects a historical date (for a reproducible back-scan). When
    omitted the latest available session per symbol is used.
    """
    if as_of is None:
        res = ScanResult(as_of="latest")
    else:
        res = ScanResult(as_of=as_of)

    rows = []
    for sym, frame in bars.items():
        if frame is None or len(frame) < 40:
            continue
        f = frame
        if as_of is not None:
            f = frame[frame["ts"].str[:10] <= as_of]
            if f.empty:
                continue
        fp = compute_footprint(f)
        fp["symbol"] = sym
        fp["as_of"] = fp["ts"].str[:10]
        # attach raw context features used for explanations and the price filter
        tail = f.reset_index(drop=True)
        tail["low_20d"] = tail["low"].rolling(20, min_periods=10).min()
        tail["high_20d"] = tail["high"].rolling(20, min_periods=10).max()
        ctx = tail[["ts", "close", "low_20d", "high_20d"]].copy()
        ctx["as_of"] = ctx["ts"].str[:10]
        fp = fp.merge(ctx.drop(columns="ts"), on="as_of", how="left")
        rows.append(fp.iloc[[-1]])

    if not rows:
        res.notes.append("no symbols with enough history")
        return res
    panel = pd.concat(rows, ignore_index=True)
    res.universe_size = len(panel)
    panel = panel[(panel["close"] >= min_price) & (panel["close"] <= max_price)]
    panel = panel.dropna(subset=["close"]).reset_index(drop=True)
    res.scanned = len(panel)
    if panel.empty:
        res.notes.append("no symbols inside the price band on this date")
        return res

    scores = score_panel(panel, model)
    panel = panel.assign(_score=scores.to_numpy())
    panel = panel.sort_values("_score", ascending=False)
    if min_score is not None:
        panel = panel[panel["_score"] >= min_score]

    for _, row in panel.head(top_n).iterrows():
        if explanations:
            res.signals.append(_explain_row(row["symbol"], row, row["_score"]))
        else:
            res.signals.append(Signal(
                symbol=row["symbol"], as_of=str(row["as_of"])[:10],
                score=round(float(row["_score"]), 4),
                price=round(float(row["close"]), 4)))
    res.notes.append(f"{len(res.signals)} signals from {res.scanned} in-band symbols")
    return res


def track_outcomes(bars: dict[str, pd.DataFrame], signals: list[Signal]) -> pd.DataFrame:
    """Measure what happened after each recorded signal.

    Returns one row per signal with the forward maximum favourable / adverse
    excursion over the 20 sessions after the signal date, so failures are as
    visible as winners.
    """
    out = []
    for sig in signals:
        frame = bars.get(sig.symbol)
        if frame is None or frame.empty:
            out.append({"symbol": sig.symbol, "as_of": sig.as_of, "score": sig.score,
                        "status": "no data"})
            continue
        dates = frame["ts"].str[:10].tolist()
        try:
            i = dates.index(sig.as_of)
        except ValueError:
            out.append({"symbol": sig.symbol, "as_of": sig.as_of, "score": sig.score,
                        "status": "signal date not in data"})
            continue
        fwd = frame.iloc[i + 1:i + 21]
        if fwd.empty:
            out.append({"symbol": sig.symbol, "as_of": sig.as_of, "score": sig.score,
                        "status": "no forward data yet"})
            continue
        base = float(frame.iloc[i]["close"])
        mfe = float(fwd["high"].max() / base - 1.0)
        mae = float(fwd["low"].min() / base - 1.0)
        term = float(fwd["close"].iloc[-1] / base - 1.0)
        out.append({
            "symbol": sig.symbol, "as_of": sig.as_of, "score": sig.score,
            "status": "tracked", "entry_close": round(base, 4),
            "mfe_20d": round(mfe, 4), "mae_20d": round(mae, 4),
            "terminal_20d": round(term, 4),
            "hit_30pct": bool(mfe >= 0.30), "hit_50pct": bool(mfe >= 0.50),
            "hit_100pct": bool(mfe >= 1.00),
        })
    return pd.DataFrame(out)
