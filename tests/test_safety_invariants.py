"""Safety invariants enforced over the source tree.

These are guard-rail tests: they fail if someone later adds a live order
router, a hard-coded credential, or imports a plumbing/AI-HQ dependency.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "pal"


def _python_files() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def test_no_broker_or_live_order_routing_symbols():
    forbidden = [
        "submit_order", "place_order", "ib_insync", "ibapi", "alpaca",
        "tradier", "robinhood", "tda_api", "order_router", "live_order",
    ]
    offenders = []
    for f in _python_files():
        text = f.read_text().lower()
        for token in forbidden:
            if token in text:
                offenders.append(f"{f.relative_to(ROOT)}: {token}")
    assert not offenders, f"live-trading symbols found: {offenders}"


def test_no_hardcoded_secrets():
    patterns = [
        re.compile(r"sk-[A-Za-z0-9]{16,}"),
        re.compile(r"AKIA[0-9A-Z]{16}"),
        re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ]
    offenders = []
    for f in _python_files():
        text = f.read_text()
        for pat in patterns:
            if pat.search(text):
                offenders.append(str(f.relative_to(ROOT)))
    assert not offenders, f"possible hardcoded secrets in: {offenders}"


def test_no_plumbing_or_aihq_imports():
    forbidden = ["straightflush", "straight_flush", "aiheadquarters", "ai_headquarters",
                 "growth_engine", "geo_lab", "geo-lab"]
    offenders = []
    for f in _python_files():
        text = f.read_text().lower()
        for token in forbidden:
            if token in text:
                offenders.append(f"{f.relative_to(ROOT)}: {token}")
    assert not offenders, f"cross-project dependency found: {offenders}"


def test_live_trading_flag_default_false_in_source():
    text = (PKG / "config.py").read_text()
    assert 'PAL_ALLOW_LIVE_TRADING", False' in text


def test_paper_module_has_no_network_calls():
    """The paper simulator must not open sockets to any broker."""
    text = (PKG / "paper" / "simulator.py").read_text()
    for token in ("requests.", "urllib", "socket", "http"):
        assert token not in text, f"paper simulator should not use {token}"
