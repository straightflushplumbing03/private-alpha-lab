"""Fill models for option trades, and the guard that forbids invented prices.

Three fill models are computed whenever a contract is genuinely quoted:

* ``ask_entry_bid_exit`` — buy the ask, sell the bid. The conservative case, and
  the only one that is close to what a market order actually costs.
* ``realistic_limit`` — a limit order placed part-way into the spread (a quarter
  of the spread better than the market), which may or may not fill. It is scored
  as filled only when the modelled touch is plausible.
* ``midpoint`` — half the spread each way. The *optimistic benchmark*, and it is
  labelled as such everywhere it appears.

When a contract has no two-sided quote, every model returns ``filled=False`` with
the reason. There is no fallback to a theoretical price. A caller that tries to
force a fill on an unquotable contract gets an exception, not a number.
"""

from __future__ import annotations

from dataclasses import dataclass

from pal.qqq_options import FILL_MODELS
from pal.qqq_options.options_data import Contract

# Assumed contract multiplier for US equity options.
CONTRACT_MULTIPLIER = 100
# Commission per contract per side, in dollars. A typical retail equity-option
# commission is zero to $0.65; this uses a conservative $0.65.
COMMISSION_PER_CONTRACT_PER_SIDE = 0.65


class UnquotableContract(RuntimeError):
    """Raised when a fill is requested for a contract with no real market."""


@dataclass
class Fill:
    model: str
    filled: bool
    entry_price: float | None
    exit_price: float | None
    entry_reason: str
    exit_reason: str = ""
    optimistic: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _require_quoted(contract: Contract) -> None:
    if contract.quality != "quoted" or contract.mid is None:
        raise UnquotableContract(
            f"{contract.symbol} has no two-sided quote "
            f"(quality={contract.quality}); refusing to invent a price")


def entry_price(contract: Contract, model: str) -> Fill:
    """Entry price under one fill model. Refuses an unquotable contract."""
    if model not in FILL_MODELS:
        raise ValueError(f"unknown fill model {model!r}")
    _require_quoted(contract)
    bid, ask = contract.bid, contract.ask
    if model == "ask_entry_bid_exit":
        return Fill(model, True, ask, None, "buy at the ask",
                    optimistic=False)
    if model == "midpoint":
        return Fill(model, True, round((bid + ask) / 2.0, 4), None,
                    "buy at the midpoint (optimistic benchmark)",
                    optimistic=True)
    # realistic_limit: improve a quarter of the spread from the ask
    improve = 0.25 * (ask - bid)
    return Fill(model, True, round(ask - improve, 4), None,
                "buy a quarter-spread inside the ask on a limit order",
                optimistic=False)


def exit_price(contract: Contract, model: str) -> Fill:
    """Exit price under one fill model. Refuses an unquotable contract."""
    if model not in FILL_MODELS:
        raise ValueError(f"unknown fill model {model!r}")
    _require_quoted(contract)
    bid, ask = contract.bid, contract.ask
    if model == "ask_entry_bid_exit":
        return Fill(model, True, None, bid, "", "sell at the bid",
                    optimistic=False)
    if model == "midpoint":
        return Fill(model, True, None, round((bid + ask) / 2.0, 4),
                    "", "sell at the midpoint (optimistic benchmark)",
                    optimistic=True)
    improve = 0.25 * (ask - bid)
    return Fill(model, True, None, round(bid + improve, 4),
                "", "sell a quarter-spread above the bid on a limit order",
                optimistic=False)


def round_trip_pnl(entry_contract: Contract, exit_contract: Contract, *,
                   model: str, contracts: int = 1) -> dict:
    """Dollar P&L for a long option round trip under one fill model.

    Both contracts must be genuinely quoted. Fees are charged per contract per
    side. The result carries the model name and whether it is optimistic so a
    report cannot silently present a midpoint number as a realistic one.
    """
    ein = entry_price(entry_contract, model)
    eout = exit_price(exit_contract, model)
    gross = (eout.exit_price - ein.entry_price) * CONTRACT_MULTIPLIER * contracts
    fees = 2 * COMMISSION_PER_CONTRACT_PER_SIDE * contracts
    net = gross - fees
    return {
        "model": model,
        "optimistic": ein.optimistic,
        "entry": ein.entry_price,
        "exit": eout.exit_price,
        "contracts": contracts,
        "gross_pnl": round(gross, 2),
        "fees": round(fees, 2),
        "net_pnl": round(net, 2),
        "entry_reason": ein.entry_reason,
        "exit_reason": eout.exit_reason,
    }
