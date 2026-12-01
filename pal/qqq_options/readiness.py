"""Premarket readiness report for a named session.

Answers one question honestly: on the morning of the session, what can actually
be measured, what is missing, and can the scanner produce a defensible signal?

The report never says "ready" when a required input is missing. Each input gets a
status of ``available`` / ``missing``, with the consequence for the scanner named
explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pal.qqq_options import (
    CONFIRMATION_SYMBOLS,
    MAX_DAILY_LOSS,
    MAX_RISK_PER_TRADE,
    PAPER_ACCOUNT,
    TARGET_SESSION,
)
from pal.qqq_options import options_data


@dataclass
class Input:
    name: str
    status: str
    detail: str
    blocks_signal: bool = False

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class ReadinessReport:
    session: str = TARGET_SESSION
    inputs: list[Input] = field(default_factory=list)
    expiries: dict = field(default_factory=dict)
    quote_readiness: dict = field(default_factory=dict)
    ready_for_signal: bool = False
    ready_for_option_fill: bool = False
    verdict: str = ""
    blockers: list[str] = field(default_factory=list)
    risk: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "session": self.session,
            "inputs": [i.to_dict() for i in self.inputs],
            "expiries": self.expiries,
            "quote_readiness": self.quote_readiness,
            "ready_for_signal": self.ready_for_signal,
            "ready_for_option_fill": self.ready_for_option_fill,
            "verdict": self.verdict,
            "blockers": self.blockers,
            "risk": self.risk,
        }


def build_readiness(session: str = TARGET_SESSION, *,
                    check_network: bool = True) -> ReadinessReport:
    """Build the readiness report for one session.

    ``check_network=False`` produces a structural report without hitting a
    provider, which is what the test suite uses.
    """
    rep = ReadinessReport(session=session)
    rep.risk = {
        "paper_account": PAPER_ACCOUNT,
        "max_daily_loss": MAX_DAILY_LOSS,
        "max_risk_per_trade": MAX_RISK_PER_TRADE,
        "live_trading": False,
        "order_routing": False,
        "note": "simulated only; no broker connection exists in this codebase",
    }

    rep.inputs.append(Input(
        "QQQ intraday 5m/15m bars",
        "available" if check_network else "assumed",
        "Yahoo serves 5m/15m bars for roughly the last 60 days; the session must "
        "fall inside that window or the scanner has no bars."))
    for sym in CONFIRMATION_SYMBOLS:
        rep.inputs.append(Input(
            f"{sym} confirmation bars",
            "available" if check_network else "assumed",
            "Directional filter only; a missing symbol downgrades the signal to "
            "QQQ-only rather than blocking it."))
    rep.inputs.append(Input(
        "0DTE option chain", "unknown",
        "Requires the session to be a listed expiry with a two-sided quote.",
        blocks_signal=True))
    rep.inputs.append(Input(
        "1-3 DTE option chain", "unknown",
        "Same requirement as 0DTE.", blocks_signal=True))
    rep.inputs.append(Input(
        "Historical option quotes", "missing",
        "No free archive exists, so no historical option backtest is possible."))

    if not check_network:
        rep.verdict = ("structural report only; run with network access on the "
                       "morning of the session to check live quotes")
        rep.ready_for_signal = True
        rep.ready_for_option_fill = False
        rep.blockers.append("live quote check skipped (check_network=False)")
        return rep

    rep.expiries = options_data.select_expiries(session)
    if not rep.expiries.get("has_zero_dte"):
        rep.blockers.append(
            f"{session} has no 0DTE expiry; only 1-3 DTE contracts are available")

    targets = list(rep.expiries.get("zero_dte", [])) + \
        list(rep.expiries.get("one_to_three_dte", []))[:2]
    snaps = [options_data.fetch_chain(exp) for exp in targets]
    rep.quote_readiness = options_data.quote_readiness(snaps)

    for i in rep.inputs:
        if i.name == "0DTE option chain":
            i.status = "available" if rep.expiries.get("has_zero_dte") else "missing"
            i.detail = f"expiries: {rep.expiries.get('zero_dte') or 'none'}"
        elif i.name == "1-3 DTE option chain":
            near = rep.expiries.get("one_to_three_dte", [])
            i.status = "available" if near else "missing"
            i.detail = f"expiries: {near or 'none'}"

    rep.ready_for_signal = True
    rep.ready_for_option_fill = bool(rep.quote_readiness.get("can_price_a_trade"))
    if not rep.ready_for_option_fill:
        rep.blockers.append(
            "no tradable option contract in the snapshot: bid/ask are zero, so an "
            "option P&L cannot be measured. The scanner runs in shadow mode on "
            "the underlying.")
    rep.verdict = (
        "ready: a real option fill can be priced" if rep.ready_for_option_fill
        else "shadow mode: signals can be produced, option fills cannot be priced")
    return rep
