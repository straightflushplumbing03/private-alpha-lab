"""Transaction cost, spread and slippage models.

Costs are explicit and configurable. A backtest that ignores them is not
admissible, so the cost model is a required part of every experiment record.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    """Per-share/per-contract cost assumptions.

    Attributes
    ----------
    commission_per_unit:
        Commission in currency per share (equities) or per contract (futures).
    spread_bps:
        Half-spread cost in basis points of price, applied on entry and exit.
    slippage_bps:
        Additional slippage in basis points of price, applied on entry and exit.
    min_tick:
        Minimum price increment used to round simulated fills.
    """

    commission_per_unit: float = 0.005
    spread_bps: float = 2.0
    slippage_bps: float = 3.0
    min_tick: float = 0.01

    def per_side_fraction(self) -> float:
        """Fraction of price lost to spread + slippage per side."""
        return (self.spread_bps + self.slippage_bps) / 10_000.0

    def to_dict(self) -> dict:
        return {
            "commission_per_unit": self.commission_per_unit,
            "spread_bps": self.spread_bps,
            "slippage_bps": self.slippage_bps,
            "min_tick": self.min_tick,
            "per_side_fraction": self.per_side_fraction(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CostModel":
        return cls(
            commission_per_unit=float(d.get("commission_per_unit", 0.005)),
            spread_bps=float(d.get("spread_bps", 2.0)),
            slippage_bps=float(d.get("slippage_bps", 3.0)),
            min_tick=float(d.get("min_tick", 0.01)),
        )


EQUITY_DEFAULT = CostModel(commission_per_unit=0.005, spread_bps=2.0, slippage_bps=3.0)
FUTURES_DEFAULT = CostModel(commission_per_unit=2.5, spread_bps=1.0, slippage_bps=1.5, min_tick=0.25)

# Sub-$5 floor, per side: 10 bps of spread/cost and 25 bps of slippage.
# Large-cap names (price >= $5) stay on EQUITY_DEFAULT.
_SUB5_SPREAD_BPS = 10.0
_SUB5_SLIPPAGE_BPS = 25.0


def equity_cost_model(price: float, avg_dollar_volume: float | None = None) -> CostModel:
    """Price- and liquidity-aware equity cost.

    Prices at or above $5 return :data:`EQUITY_DEFAULT` unchanged (2 bps spread
    and 3 bps slippage). Below $5 the floor is 10 bps spread and 25 bps
    slippage per side, wider still under $2 and under $1, and wider again when
    median dollar volume is thin. Futures should keep using
    :data:`FUTURES_DEFAULT`.
    """
    try:
        px = float(price)
    except (TypeError, ValueError):
        return EQUITY_DEFAULT
    if px != px or px >= 5.0:  # NaN or large-cap / above the small-cap band
        return EQUITY_DEFAULT
    spread = _SUB5_SPREAD_BPS
    slippage = _SUB5_SLIPPAGE_BPS
    if px < 1.0:
        spread, slippage = 20.0, 50.0
    elif px < 2.0:
        spread, slippage = 15.0, 35.0
    if avg_dollar_volume is not None:
        try:
            dv = float(avg_dollar_volume)
        except (TypeError, ValueError):
            dv = float("nan")
        if dv == dv:
            if dv < 100_000:
                slippage += 15.0
            elif dv < 500_000:
                slippage += 5.0
    return CostModel(
        commission_per_unit=EQUITY_DEFAULT.commission_per_unit,
        spread_bps=spread,
        slippage_bps=slippage,
        min_tick=EQUITY_DEFAULT.min_tick,
    )


def apply_fill(price: float, direction: int, side: int, cost: CostModel) -> float:
    """Return a filled price after spread+slippage.

    ``side`` is +1 for a buy (entering a long or exiting a short) and -1 for a
    sell. Buying pays up, selling receives less.
    """
    frac = cost.per_side_fraction()
    if side > 0:
        price = price * (1 + frac)
    else:
        price = price * (1 - frac)
    if cost.min_tick > 0:
        price = round(price / cost.min_tick) * cost.min_tick
    return price
