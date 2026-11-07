"""Forward paper observation.

This is deliberately separate from the historical replay simulator
(:mod:`pal.paper.simulator`). The two answer different questions:

* **Historical replay** replays recorded bars and simulates fills. It is a
  backtest in execution clothing. It never touches the network.
* **Forward observation** consumes a permitted market-data feed as new bars
  arrive, records the *hypothetical* signals and fills a strategy *would* have
  produced, and labels the results as hypothetical. It never connects to a
  broker and never submits an order — there is no order-submission code path.

The distinction is preserved in storage: forward runs live in
``forward_observations`` and are never mixed into backtest or replay results.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Callable, Iterable

import pandas as pd

from pal.backtest.costs import CostModel, apply_fill
from pal.db import Database
from pal.features import compute as compute_features
from pal.strategies.spec import StrategySpec

HYPOTHETICAL_LABEL = "hypothetical — forward observation, not a real trade"


@dataclass
class ForwardObservation:
    run_id: str
    strategy_key: str
    symbol: str
    feed: str
    observations: list[dict] = field(default_factory=list)
    hypothetical_pnl: float = 0.0
    label: str = HYPOTHETICAL_LABEL

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "strategy_key": self.strategy_key,
            "symbol": self.symbol,
            "feed": self.feed,
            "observations": self.observations,
            "hypothetical_pnl": round(self.hypothetical_pnl, 6),
            "label": self.label,
            "mode": "forward_observation",
        }


class ForwardObserver:
    """Consumes a bar feed and records hypothetical signals/fills.

    The ``feed`` is any iterable of complete bars (dicts with ts/open/high/low/
    close/volume). A permitted market-data adapter can drive it, or a replay
    iterator can, but the observer itself holds no broker connection.
    """

    def __init__(self, db: Database):
        self.db = db

    def observe(self, *, spec: StrategySpec, symbol: str, feed: Iterable[dict],
                cost: CostModel, feed_name: str = "replay-feed",
                starting_equity: float = 100_000.0) -> ForwardObservation:
        rows = list(feed)
        if not rows:
            raise ValueError("feed produced no bars")
        frame = pd.DataFrame(rows)
        feats = compute_features(frame, spec.required_features)
        entry_sig = spec.entry_mask(feats).to_numpy(dtype=bool)
        exit_sig = spec.exit_mask(feats).to_numpy(dtype=bool)
        ts = frame["ts"].to_numpy()
        close = frame["close"].to_numpy(dtype=float)
        direction = 1 if spec.direction >= 0 else -1

        run_id = f"fwd_{uuid.uuid4().hex[:16]}"
        obs: list[dict] = []
        hypo = 0.0
        in_pos = False
        entry_price = 0.0
        for i in range(len(frame)):
            if not in_pos and entry_sig[i]:
                # Hypothetical entry marked at the signal bar close (no fill
                # price is claimed for a forward observation).
                in_pos = True
                entry_price = float(close[i])
                obs.append({"kind": "signal_entry", "ts": str(ts[i]),
                            "hypothetical_price": round(entry_price, 6),
                            "direction": direction, "label": HYPOTHETICAL_LABEL})
            elif in_pos and (exit_sig[i] or i == len(frame) - 1):
                exit_price = float(close[i])
                pnl = (exit_price - entry_price) * direction
                hypo += pnl
                in_pos = False
                obs.append({"kind": "signal_exit", "ts": str(ts[i]),
                            "hypothetical_price": round(exit_price, 6),
                            "hypothetical_pnl": round(pnl, 6),
                            "label": HYPOTHETICAL_LABEL})

        result = ForwardObservation(run_id=run_id, strategy_key=spec.key,
                                    symbol=symbol, feed=feed_name,
                                    observations=obs, hypothetical_pnl=hypo)
        self._persist(result)
        return result

    def _persist(self, obs: ForwardObservation) -> None:
        self.db.execute(
            "INSERT INTO forward_observations (run_id, strategy_key, symbol, feed, "
            "status, observation_json) VALUES (?,?,?,?,?,?)",
            (obs.run_id, obs.strategy_key, obs.symbol, obs.feed, "completed",
             json.dumps(obs.to_dict())),
        )

    def list_observations(self, *, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "SELECT run_id, strategy_key, symbol, feed, status, created_at, "
            "observation_json FROM forward_observations ORDER BY created_at DESC LIMIT ?",
            (limit,))
        out = []
        for r in rows:
            d = dict(r)
            try:
                payload = json.loads(d.pop("observation_json") or "{}")
            except ValueError:
                payload = {}
            d["hypothetical_pnl"] = payload.get("hypothetical_pnl", 0.0)
            d["observations"] = len(payload.get("observations", []))
            d["label"] = payload.get("label", HYPOTHETICAL_LABEL)
            out.append(d)
        return out
