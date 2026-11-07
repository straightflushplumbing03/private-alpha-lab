"""Futures contract specifications, tick values and rollover schedules.

A futures price move is not currency P&L until it is multiplied by the contract
multiplier and measured in ticks. Treating a futures series like a stock (one
unit per point) understates both P&L and cost, so every futures experiment must
carry the contract specification it was evaluated under.

The specifications below are the standard CME Group contract sizes. They are
recorded here so a result is reproducible and so costs can be expressed in
ticks (the unit that actually trades). These values are not a substitute for the
exchange rulebook: verify them against CME before relying on them, and note that
exchanges change contract specs occasionally.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Quarterly cycle for the equity-index and most financial futures: Mar, Jun,
# Sep, Dec.
_QUARTERLY = ("H", "M", "U", "Z")
_MONTH_CODES = {m: i + 1 for i, m in enumerate("FGHJKMNQUVXZ")}


@dataclass(frozen=True)
class FuturesContract:
    root: str
    name: str
    exchange: str
    multiplier: float       # currency per 1.0 point of price
    tick_size: float        # minimum price increment, in points
    months: tuple[str, ...] = _QUARTERLY
    roll_days_before_expiry: int = 8
    currency: str = "USD"

    @property
    def tick_value(self) -> float:
        """Currency value of one tick (one minimum price move)."""
        return round(self.multiplier * self.tick_size, 10)

    def to_dict(self) -> dict:
        return {
            "root": self.root, "name": self.name, "exchange": self.exchange,
            "multiplier": self.multiplier, "tick_size": self.tick_size,
            "tick_value": self.tick_value, "months": list(self.months),
            "roll_days_before_expiry": self.roll_days_before_expiry,
            "currency": self.currency,
        }


CONTRACTS: dict[str, FuturesContract] = {
    "MNQ": FuturesContract("MNQ", "Micro E-mini Nasdaq-100", "CME", 2.0, 0.25),
    "MES": FuturesContract("MES", "Micro E-mini S&P 500", "CME", 5.0, 0.25),
    "NQ": FuturesContract("NQ", "E-mini Nasdaq-100", "CME", 20.0, 0.25),
    "ES": FuturesContract("ES", "E-mini S&P 500", "CME", 50.0, 0.25),
    "MYM": FuturesContract("MYM", "Micro E-mini Dow", "CBOT", 0.5, 1.0),
    "YM": FuturesContract("YM", "E-mini Dow", "CBOT", 5.0, 1.0),
    "M2K": FuturesContract("M2K", "Micro E-mini Russell 2000", "CME", 5.0, 0.1),
    "RTY": FuturesContract("RTY", "E-mini Russell 2000", "CME", 50.0, 0.1),
    "CL": FuturesContract("CL", "Crude Oil", "NYMEX", 1000.0, 0.01,
                          months=tuple("FGHJKMNQUVXZ")),
    "GC": FuturesContract("GC", "Gold", "COMEX", 100.0, 0.10,
                          months=tuple("FGHJKMNQUVXZ")),
}


def contract_for(symbol: str) -> FuturesContract | None:
    """Return the contract spec for a platform symbol, or ``None``.

    Accepts plain roots ("MNQ") and Yahoo-style continuous tickers ("MNQ=F").
    """
    s = symbol.strip().upper()
    if s.endswith("=F"):
        s = s[:-2]
    return CONTRACTS.get(s)


def point_value(symbol: str) -> float:
    """Currency value of one price point. Falls back to 1.0 for unknown symbols."""
    c = contract_for(symbol)
    return c.multiplier if c else 1.0


def tick_size(symbol: str) -> float:
    c = contract_for(symbol)
    return c.tick_size if c else 0.01


def contract_month_code(year: int, month: int, root: str = "MNQ") -> str:
    """Return the standard code, e.g. ``MNQZ26`` for Dec 2026."""
    c = contract_for(root)
    cycle = c.months if c else _QUARTERLY
    for code, mnum in _MONTH_CODES.items():
        if mnum == month and code in cycle:
            return f"{root.upper()}{code}{year % 100:02d}"
    # Month not in the cycle: still return a well-formed code.
    for code, mnum in _MONTH_CODES.items():
        if mnum == month:
            return f"{root.upper()}{code}{year % 100:02d}"
    raise ValueError(f"invalid month: {month}")


def front_month(root: str, as_of: date) -> str:
    """The nearest contract-month code at or after ``as_of``."""
    c = contract_for(root)
    cycle = c.months if c else _QUARTERLY
    year, month = as_of.year, as_of.month
    for _ in range(24):
        code = _MONTH_CODES and next(
            (cd for cd, mn in _MONTH_CODES.items() if mn == month and cd in cycle),
            None)
        if code:
            return f"{root.upper()}{code}{year % 100:02d}"
        month += 1
        if month > 12:
            month = 1
            year += 1
    raise ValueError("no contract month found")


def roll_schedule(root: str, start: date, end: date) -> list[dict]:
    """Contract roll dates between ``start`` and ``end`` (approximate).

    Rollover is approximated as a fixed number of days before the third Friday
    of the contract month. Exchanges publish exact last-trade dates; this is a
    documented approximation for continuous-series construction, not an
    execution calendar.
    """
    c = contract_for(root)
    cycle = c.months if c else _QUARTERLY
    offset = c.roll_days_before_expiry if c else 8
    rolls: list[dict] = []
    year, month = start.year, start.month
    while date(year, month, 1) <= end:
        code = next((cd for cd, mn in _MONTH_CODES.items()
                     if mn == month and cd in cycle), None)
        if code:
            third_friday = _third_friday(year, month)
            roll = third_friday.fromordinal(third_friday.toordinal() - offset)
            if start <= roll <= end:
                nxt = _next_cycle_month(year, month, cycle)
                rolls.append({
                    "root": root.upper(),
                    "roll_date": roll.isoformat(),
                    "expiring": f"{root.upper()}{code}{year % 100:02d}",
                    "next": contract_month_code(nxt[0], nxt[1], root),
                })
        month += 1
        if month > 12:
            month = 1
            year += 1
    return rolls


def _third_friday(year: int, month: int) -> date:
    d = date(year, month, 1)
    # Weekday(): Monday=0 ... Friday=4.
    offset = (4 - d.weekday()) % 7
    first_friday = d.toordinal() + offset
    return date.fromordinal(first_friday + 14)


def _next_cycle_month(year: int, month: int, cycle: tuple[str, ...]) -> tuple[int, int]:
    for _ in range(24):
        month += 1
        if month > 12:
            month = 1
            year += 1
        if any(mn == month and cd in cycle for cd, mn in _MONTH_CODES.items()):
            return year, month
    return year, month
