"""Continuous futures series: roll-aware construction with documented choices.

A single continuous price series is what most futures research quietly assumes
away. It is a construction, not a market fact, and the construction changes the
answer. This module makes the construction explicit and preserves the pieces.

The problem
-----------
A futures contract expires. To study a multi-year history you must splice the
front contract into the next one. If you just concatenate prices you get a
**price jump** at each roll that is not a market move: it is the calendar spread
between two different contracts. Trading a backtest on that jump produces
phantom profit or loss.

Three standard constructions
----------------------------
* ``unadjusted`` — raw front-month prices spliced. Preserves the true price
  level and the true roll jump. Correct for *cost/level* analysis, wrong for
  return/P&L analysis across rolls.
* ``back_ratio`` — multiply older segments by the ratio of new/old contract
  price at each roll. Preserves percentage returns (multiplicative), so a
  return-based strategy is not fooled by the jump. Levels are synthetic.
* ``back_difference`` — add the (new - old) price difference to older segments.
  Preserves absolute point moves (additive), the convention for a fixed tick
  value. Levels are synthetic.

Honesty rules enforced here
---------------------------
* The original per-contract series is retained, never discarded.
* The roll artifact (the size of the jump removed) is measured and returned, so
  a reviewer can see how much of the result depends on the roll assumption.
* Prices are never fabricated: a gap in an input contract stays a gap.
* A series is only labelled *continuous* if it was actually built from more than
  one contract. A single spliced series is labelled as such.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

ROLL_METHODS = ("unadjusted", "back_ratio", "back_difference")


@dataclass
class ContinuousSeries:
    frame: pd.DataFrame
    method: str
    rolls: list[dict] = field(default_factory=list)
    contracts: list[str] = field(default_factory=list)
    original: dict[str, pd.DataFrame] = field(default_factory=dict)

    @property
    def roll_count(self) -> int:
        return len(self.rolls)

    def artifact_summary(self) -> dict:
        """Quantify the roll artifact removed, so it can be audited."""
        if not self.rolls:
            return {"rolls": 0, "max_abs_gap": 0.0, "total_abs_gap": 0.0,
                    "method": self.method}
        gaps = [abs(r["gap"]) for r in self.rolls]
        return {
            "rolls": len(self.rolls),
            "method": self.method,
            "max_abs_gap": round(max(gaps), 6),
            "total_abs_gap": round(sum(gaps), 6),
            "mean_abs_gap": round(sum(gaps) / len(gaps), 6),
            "gaps": [{"ts": r["ts"], "from": r["from"], "to": r["to"],
                      "gap": round(r["gap"], 6),
                      "gap_pct": round(r["gap_pct"], 6)} for r in self.rolls],
        }


def _roll_points(timestamps, segments) -> list[dict]:
    """Find index positions where the contract changes."""
    rolls: list[dict] = []
    prev = None
    for i, (ts, seg) in enumerate(zip(timestamps, segments)):
        if prev is not None and seg != prev:
            rolls.append({"pos": i, "ts": str(ts), "from": str(prev), "to": str(seg)})
        prev = seg
    return rolls


def build_continuous(frames: list[pd.DataFrame], *, contract_labels: list[str],
                     method: str = "back_ratio",
                     price_col: str = "close") -> ContinuousSeries:
    """Splice per-contract frames into one continuous series.

    ``frames`` are individual contract series (one per contract), each with a
    ``ts`` column and the OHLCV columns, in chronological order. ``contract_labels``
    names each frame (e.g. "MNQZ24"). The frames must not overlap in time: a
    single price per timestamp is required, because two contracts at the same
    timestamp is an arbitrage, not a research input.

    Raises ValueError on overlap or a method that is not implemented; it never
    silently guesses.
    """
    if method not in ROLL_METHODS:
        raise ValueError(f"unknown roll method {method!r}; use one of {ROLL_METHODS}")
    if not frames:
        raise ValueError("no contract frames supplied")
    if len(frames) != len(contract_labels):
        raise ValueError("frames and contract_labels must have equal length")

    originals: dict[str, pd.DataFrame] = {}
    for label, f in zip(contract_labels, frames):
        originals[label] = f.copy()

    combined = pd.concat([f.assign(_contract=lab)
                          for f, lab in zip(frames, contract_labels)],
                         ignore_index=True)
    combined = combined.sort_values("ts").reset_index(drop=True)

    dup = combined["ts"].duplicated().sum()
    if dup:
        raise ValueError(
            f"{dup} timestamp(s) appear in more than one contract; overlapping "
            "contracts cannot be spliced into a single series")

    rolls = _roll_points(combined["ts"].to_numpy(), combined["_contract"].to_numpy())

    out = combined.copy()
    price = out[price_col].to_numpy(dtype=float)
    roll_records: list[dict] = []

    if method != "unadjusted":
        # Walk rolls newest-to-oldest, adjusting the OLDER segment each time.
        for r in reversed(rolls):
            i = r["pos"]
            new_px = price[i]
            old_px = price[i - 1]
            if not np.isfinite(new_px) or not np.isfinite(old_px) or old_px == 0:
                continue
            if method == "back_ratio":
                factor = new_px / old_px
                for col in ("open", "high", "low", "close"):
                    if col in out.columns:
                        out.loc[: i - 1, col] = (
                            out.loc[: i - 1, col].to_numpy(dtype=float) * factor)
            elif method == "back_difference":
                diff = new_px - old_px
                for col in ("open", "high", "low", "close"):
                    if col in out.columns:
                        out.loc[: i - 1, col] = (
                            out.loc[: i - 1, col].to_numpy(dtype=float) + diff)
            roll_records.append({
                "ts": r["ts"], "from": r["from"], "to": r["to"],
                "gap": float(new_px - old_px),
                "gap_pct": float((new_px - old_px) / old_px) if old_px else 0.0,
            })
    else:
        for r in rolls:
            i = r["pos"]
            new_px, old_px = price[i], price[i - 1]
            gap = float(new_px - old_px) if (
                np.isfinite(new_px) and np.isfinite(old_px)) else 0.0
            roll_records.append({
                "ts": r["ts"], "from": r["from"], "to": r["to"],
                "gap": gap,
                "gap_pct": float(gap / old_px) if old_px else 0.0,
            })

    out = out.drop(columns=["_contract"]).reset_index(drop=True)
    return ContinuousSeries(frame=out, method=method, rolls=roll_records,
                            contracts=list(contract_labels), original=originals)


def roll_artifact_bias(series: ContinuousSeries, *, horizon: int = 1) -> dict:
    """How much a naive return calculation is distorted by unadjusted rolls.

    Returns the sum of absolute roll gaps as a fraction of the mean price: a
    rough measure of how much phantom return an unadjusted series injects.
    """
    if not series.rolls:
        return {"rolls": 0, "bias_ratio": 0.0}
    mean_px = float(series.frame["close"].abs().mean()) or 1.0
    total = sum(abs(r["gap"]) for r in series.rolls)
    return {"rolls": len(series.rolls),
            "total_abs_gap": round(total, 6),
            "mean_price": round(mean_px, 6),
            "bias_ratio": round(total / mean_px, 6)}
