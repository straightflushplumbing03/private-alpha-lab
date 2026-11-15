"""Strategy specification.

A strategy is a declarative object: a set of entry conditions, a set of exit
conditions and risk controls, all expressed over named features. Because it is
data (not code), it can be hashed, version-controlled and reproduced exactly.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from typing import Any

import pandas as pd

_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


@dataclass(frozen=True)
class Condition:
    feature: str
    op: str
    value: Any
    value2: Any = None

    def mask(self, features: pd.DataFrame) -> pd.Series:
        if self.feature not in features.columns:
            raise KeyError(f"condition references unknown feature: {self.feature}")
        col = features[self.feature]
        if self.op == "between":
            lo, hi = (self.value, self.value2)
            if lo > hi:
                lo, hi = hi, lo
            return (col >= lo) & (col <= hi)
        if self.op not in _OPS:
            raise ValueError(f"unknown operator: {self.op}")
        result = _OPS[self.op](col, self.value)
        return result.fillna(False) if result.dtype == bool else result

    def to_dict(self) -> dict:
        return {"feature": self.feature, "op": self.op,
                "value": self.value, "value2": self.value2}

    @classmethod
    def from_dict(cls, d: dict) -> "Condition":
        return cls(d["feature"], d["op"], d["value"], d.get("value2"))


@dataclass
class StrategySpec:
    key: str
    direction: int = 1  # 1 = long, -1 = short
    entry: list[Condition] = field(default_factory=list)
    exit: list[Condition] = field(default_factory=list)
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None
    max_hold_bars: int = 60
    description: str = ""
    hypothesis: str = ""
    family: str = "unclassified"
    asset_class: str = "equity"
    # Optional structural risk levels. When set, the named feature holds a
    # *price* at the entry-signal bar and overrides the percentage stop/target.
    # Used by strategies whose stop belongs beyond a sweep extreme or an Order
    # Block rather than at a fixed percentage. Defaults keep every existing
    # strategy byte-identical (see ``config``).
    stop_feature: str | None = None
    target_feature: str | None = None
    # Reject a trade when the planned reward/risk is below this ratio. Only
    # applies when both a stop and a target are resolvable. None disables it.
    min_reward_risk: float | None = None

    @property
    def required_features(self) -> list[str]:
        names = {c.feature for c in self.entry} | {c.feature for c in self.exit}
        if self.stop_feature:
            names.add(self.stop_feature)
        if self.target_feature:
            names.add(self.target_feature)
        return sorted(names)

    def config(self) -> dict:
        cfg = {
            "key": self.key,
            "direction": self.direction,
            "entry": [c.to_dict() for c in self.entry],
            "exit": [c.to_dict() for c in self.exit],
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "max_hold_bars": self.max_hold_bars,
            "family": self.family,
            "asset_class": self.asset_class,
        }
        # Only present when set, so existing strategies keep their config hash.
        if self.stop_feature:
            cfg["stop_feature"] = self.stop_feature
        if self.target_feature:
            cfg["target_feature"] = self.target_feature
        if self.min_reward_risk is not None:
            cfg["min_reward_risk"] = self.min_reward_risk
        return cfg


    def config_hash(self) -> str:
        blob = json.dumps(self.config(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    @classmethod
    def from_config(cls, cfg: dict, *, description: str = "", hypothesis: str = "") -> "StrategySpec":
        return cls(
            key=cfg["key"],
            direction=int(cfg.get("direction", 1)),
            entry=[Condition.from_dict(c) for c in cfg.get("entry", [])],
            exit=[Condition.from_dict(c) for c in cfg.get("exit", [])],
            stop_loss_pct=cfg.get("stop_loss_pct"),
            take_profit_pct=cfg.get("take_profit_pct"),
            max_hold_bars=int(cfg.get("max_hold_bars", 60)),
            description=description,
            hypothesis=hypothesis,
            family=cfg.get("family", "unclassified"),
            asset_class=cfg.get("asset_class", "equity"),
            stop_feature=cfg.get("stop_feature"),
            target_feature=cfg.get("target_feature"),
            min_reward_risk=cfg.get("min_reward_risk"),
        )


    def entry_mask(self, features: pd.DataFrame) -> pd.Series:
        mask = pd.Series(True, index=features.index)
        for cond in self.entry:
            mask &= cond.mask(features).astype(bool)
        return mask

    def exit_mask(self, features: pd.DataFrame) -> pd.Series:
        if not self.exit:
            return pd.Series(False, index=features.index)
        mask = pd.Series(False, index=features.index)
        for cond in self.exit:
            mask |= cond.mask(features).astype(bool)
        return mask

    def to_dict(self) -> dict:
        return asdict(self)
