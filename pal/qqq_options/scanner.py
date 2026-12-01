"""The 06:30 Pacific paper scanner for QQQ calls/puts.

Timing
------
The regular session opens 09:30 ET = 06:30 PT (Pacific Standard Time). The first
fifteen minutes define the opening range. No entry is taken inside that window.
The scanner evaluates from 06:45 PT onward and emits ``CALL``, ``PUT`` or
``NO TRADE``.

Risk
----
The paper account is $5,000. The simulated daily loss cap is $50 and the
simulated risk per trade is $25. When a real option premium is available the caps
are applied to a concrete contract; when it is not, the scanner refuses to invent
a premium and says the dollar risk is unmeasurable. A trade is never forced: if
nothing qualifies, the answer is ``NO TRADE``.

Record
------
Every decision is written with timestamp, underlying price, setup, selected
contract, bid/ask, greeks (only when the vendor supplied them), hypothetical
entry and exit, P&L and the reason. A missing field is written as missing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from pal.qqq_options import (
    MAX_DAILY_LOSS,
    MAX_RISK_PER_TRADE,
    OPENING_RANGE_END_PT,
    PAPER_ACCOUNT,
    SCANNER_EVAL_PT,
    SHADOW_LABEL,
    TARGET_SESSION,
)
from pal.qqq_options import options_data, signals as sig_mod
from pal.qqq_options.shadow import run_shadow, simulate_shadow


@dataclass
class Decision:
    session: str
    ts_utc: str
    ts_pt: str
    action: str                     # CALL / PUT / NO TRADE
    reason: str
    underlying_price: float | None = None
    strategy: str | None = None
    setup: str | None = None
    contract: dict | None = None
    bid: float | None = None
    ask: float | None = None
    greeks: dict | None = None
    hypothetical_entry: float | None = None
    hypothetical_exit: float | None = None
    hypothetical_pnl: float | None = None
    risk_checked: bool = False
    risk_note: str = ""
    mode: str = SHADOW_LABEL
    signal: dict | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _select_contract(chain: options_data.ChainSnapshot, direction: str,
                     spot: float) -> options_data.Contract | None:
    """Pick the most liquid near-the-money tradable contract, or None.

    Only genuinely tradable contracts are considered: two-sided quote, fresh,
    tight spread, real open interest and volume. If none qualify, returns None
    and the scanner reports NO TRADE rather than falling back to a worse contract.
    """
    right = "call" if direction == "CALL" else "put"
    pool = [c for c in chain.tradable() if c.right == right]
    if not pool:
        return None
    pool.sort(key=lambda c: abs(c.strike - spot))
    return pool[0]


def scan_session(
    f5: pd.DataFrame,
    f15: pd.DataFrame,
    *,
    session: str = TARGET_SESSION,
    confirmation: dict[str, pd.DataFrame] | None = None,
    chains: dict[str, options_data.ChainSnapshot] | None = None,
    now: datetime | None = None,
) -> list[Decision]:
    """Evaluate one session and return one decision per signal (or a NO TRADE).

    The function is deterministic given its inputs, so it can be run for a past
    session in a test exactly as it runs live on the morning.
    """
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat()
    f5p = sig_mod.prepare(f5)
    f15p = sig_mod.prepare(f15)
    sigs = sig_mod.detect(f5, f15, session)

    spot = None
    day = f5p[f5p["_date_et"] == session]
    if not day.empty:
        spot = float(day["close"].iloc[-1])

    if not sigs:
        return [Decision(
            session=session, ts_utc=stamp,
            ts_pt=now.astimezone(__import__("zoneinfo").ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M PT"),
            action="NO TRADE",
            reason=("no strategy fired after the opening range; no trade is "
                    "forced to meet a quota"),
            underlying_price=spot)]

    decisions: list[Decision] = []
    for s in sigs:
        d = _decide_one(s, spot, confirmation, chains)
        decisions.append(d)
    return decisions


def _decide_one(signal, spot, confirmation, chains) -> Decision:
    conf_note = ""
    if confirmation:
        conf = {sym: sig_mod.confirmation(frame, signal.ts_et[:10], signal.direction)
                for sym, frame in confirmation.items()}
        available = {k: v for k, v in conf.items() if v.get("available")}
        if available:
            agree = sum(1 for v in available.values() if v.get("agrees"))
            conf_note = f"confirmation {agree}/{len(available)} agree"
            if agree == 0:
                return Decision(
                    session=signal.ts_et[:10], ts_utc=signal.ts_utc, ts_pt=signal.ts_pt,
                    action="NO TRADE",
                    reason=(f"{signal.strategy} fired {signal.direction} but SPY/NDX "
                            f"disagree; confirmation filter blocked it"),
                    underlying_price=signal.price, strategy=signal.strategy,
                    setup="; ".join(signal.reasons), signal=signal.to_dict())

    contract = None
    if chains:
        for _exp, chain in chains.items():
            if chain.error:
                continue
            contract = _select_contract(chain, signal.direction, spot or signal.price)
            if contract:
                break

    if contract is None:
        shadow = simulate_shadow(signal, _frame_placeholder(signal))
        return Decision(
            session=signal.ts_et[:10], ts_utc=signal.ts_utc, ts_pt=signal.ts_pt,
            action=signal.direction,
            reason=(f"{signal.strategy}: {conf_note + '; ' if conf_note else ''}"
                    "no tradable option contract (bid/ask zero or missing); signal "
                    "recorded in shadow mode, no option price invented"),
            underlying_price=signal.price, strategy=signal.strategy,
            setup="; ".join(signal.reasons), contract=None, bid=None, ask=None,
            hypothetical_entry=signal.price, risk_checked=False,
            risk_note=("option premium unavailable, so the $25 per-trade cap "
                       "cannot be applied to a real price"),
            signal=signal.to_dict())

    premium = contract.ask
    per_contract_risk = premium * 100
    if per_contract_risk > MAX_RISK_PER_TRADE:
        return Decision(
            session=signal.ts_et[:10], ts_utc=signal.ts_utc, ts_pt=signal.ts_pt,
            action="NO TRADE",
            reason=(f"{contract.symbol} ask ${premium:.2f} risks "
                    f"${per_contract_risk:.0f} per contract, above the "
                    f"${MAX_RISK_PER_TRADE:.0f} per-trade cap"),
            underlying_price=signal.price, strategy=signal.strategy,
            setup="; ".join(signal.reasons), contract=contract.to_dict(),
            bid=contract.bid, ask=contract.ask, risk_checked=True,
            risk_note=f"per-trade risk ${per_contract_risk:.2f} exceeds cap",
            signal=signal.to_dict())

    return Decision(
        session=signal.ts_et[:10], ts_utc=signal.ts_utc, ts_pt=signal.ts_pt,
        action=signal.direction,
        reason=f"{signal.strategy}: {conf_note + '; ' if conf_note else ''}tradable contract selected",
        underlying_price=signal.price, strategy=signal.strategy,
        setup="; ".join(signal.reasons), contract=contract.to_dict(),
        bid=contract.bid, ask=contract.ask,
        greeks={"implied_volatility": contract.implied_volatility,
                "delta": None, "gamma": None, "theta": None, "vega": None,
                "note": "per-contract greeks were not supplied by the vendor"},
        hypothetical_entry=contract.ask,
        risk_checked=True,
        risk_note=f"per-trade risk ${per_contract_risk:.2f} within ${MAX_RISK_PER_TRADE:.0f} cap",
        signal=signal.to_dict())


def _frame_placeholder(signal):
    """A one-row frame is not enough to simulate; return an empty frame.

    ``simulate_shadow`` handles an empty frame by returning a trade marked
    'cannot simulate', which is the honest result when no bars are passed here.
    The scanner's caller passes real bars to ``run_shadow`` for the study.
    """
    return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])


def daily_risk_state(decisions: list[Decision], *, realised_pnl: float = 0.0) -> dict:
    """Report whether the daily loss cap has been reached.

    Only *realised* P&L from real option fills counts. Shadow decisions carry no
    dollar P&L, so they cannot consume the cap, and the report says so.
    """
    remaining = MAX_DAILY_LOSS + min(realised_pnl, 0.0)
    return {
        "paper_account": PAPER_ACCOUNT,
        "max_daily_loss": MAX_DAILY_LOSS,
        "realised_pnl": round(realised_pnl, 2),
        "remaining_loss_budget": round(max(remaining, 0.0), 2),
        "cap_reached": remaining <= 0,
        "decisions": len(decisions),
        "note": ("shadow decisions have no dollar P&L and do not consume the cap"
                 if all(d.hypothetical_pnl is None for d in decisions) else
                 "cap reflects realised option P&L only"),
    }


def record_csv(decisions: list[Decision]) -> pd.DataFrame:
    """Flatten decisions into the audit record the directive asks for."""
    rows = []
    for d in decisions:
        r = d.to_dict()
        r.pop("contract", None)
        r.pop("greeks", None)
        r.pop("signal", None)
        c = d.contract or {}
        r.update({
            "contract_symbol": c.get("symbol"),
            "contract_expiry": c.get("expiry"),
            "contract_strike": c.get("strike"),
            "contract_right": c.get("right"),
            "contract_quality": c.get("quality"),
            "contract_tradable": c.get("tradable"),
            "implied_volatility": c.get("implied_volatility"),
        })
        rows.append(r)
    return pd.DataFrame(rows)
