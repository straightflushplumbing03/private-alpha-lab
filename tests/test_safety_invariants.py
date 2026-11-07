"""Safety invariants enforced over the source tree and the runtime.

These are guard-rail tests. They fail if someone later adds a live order
router, a broker SDK, a hard-coded credential, or a cross-project dependency.
They also prove that live trading is impossible by construction: there is no
configuration switch, and the historical paper simulator makes no network calls.
"""
from __future__ import annotations

import re
from pathlib import Path

from pal.config import FORBIDDEN_BROKER_MODULES, Settings, assert_research_only

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "pal"


def _python_files() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def test_no_broker_or_live_order_routing_symbols():
    forbidden = [
        "submit_order", "place_order", "ib_insync", "ibapi", "alpaca_trade",
        "tradier", "robinhood", "tda_api", "order_router", "live_order",
        "create_order", "cancel_order", "broker_client", "route_order",
    ]
    offenders = []
    for f in _python_files():
        if f.name == "config.py":
            continue  # config.py holds the FORBIDDEN_BROKER_MODULES guard list
        text = f.read_text().lower()
        for token in forbidden:
            if token in text:
                offenders.append(f"{f.relative_to(ROOT)}: {token}")
    assert not offenders, f"live-trading symbols found: {offenders}"


def test_no_broker_sdk_imports():
    offenders = []
    for f in _python_files():
        text = f.read_text()
        for mod in FORBIDDEN_BROKER_MODULES:
            if re.search(rf"^\s*(import|from)\s+{re.escape(mod)}\b", text, re.M):
                offenders.append(f"{f.relative_to(ROOT)}: {mod}")
    assert not offenders, f"broker SDK imports found: {offenders}"


def test_no_live_trading_configuration_switch_exists():
    """The override must not exist anywhere: not in code, docs or config."""
    offenders = []
    for f in ROOT.rglob("*"):
        if f.is_dir() or "__pycache__" in f.parts or ".git" in f.parts:
            continue
        if f.suffix not in {".py", ".md", ".example", ".yml", ".yaml", ".toml", ".txt"}:
            continue
        if f.name == "test_safety_invariants.py":
            continue  # this test names the forbidden token deliberately
        try:
            text = f.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if "PAL_ALLOW_LIVE_TRADING" in text:
            offenders.append(str(f.relative_to(ROOT)))
    assert not offenders, f"live-trading switch still referenced in: {offenders}"


def test_settings_has_no_live_trading_attribute():
    assert not hasattr(Settings(), "allow_live_trading")


def test_research_only_guard_is_not_a_permission_switch():
    """assert_research_only() takes no argument and can only abort."""
    import inspect

    sig = inspect.signature(assert_research_only)
    assert not sig.parameters, "the guard must not accept any enabling argument"


def test_assert_research_only_passes_in_clean_environment():
    assert_research_only()  # must not raise when no broker SDK is present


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
                 "growth_engine", "geo_lab", "geo-lab", "plumbing"]
    offenders = []
    for f in _python_files():
        text = f.read_text().lower()
        for token in forbidden:
            if token in text:
                offenders.append(f"{f.relative_to(ROOT)}: {token}")
    assert not offenders, f"cross-project dependency found: {offenders}"


def test_historical_paper_simulator_makes_no_network_calls():
    """The historical replay simulator must not touch the network."""
    text = (PKG / "paper" / "simulator.py").read_text()
    for token in ("requests", "urllib", "socket", "httpx", "http.client", "urlopen"):
        assert token not in text, f"paper simulator should not use {token}"


def test_forward_observer_has_no_order_or_broker_paths():
    """Forward observation may read a feed but must never submit orders."""
    fwd = PKG / "paper" / "forward.py"
    assert fwd.exists(), "forward observation module is required"
    text = fwd.read_text().lower()
    for token in ("submit_order", "place_order", "create_order", "broker_client",
                  "alpaca", "tradier", "ibapi", "ib_insync"):
        assert token not in text, f"forward observer must not reference {token}"


def test_every_library_feature_is_causal():
    """No feature in the library may use future information.

    This is a guard-rail: adding a leaky feature (a centred average, a future
    return, a whole-series normalisation) fails the build rather than silently
    inflating every backtest.
    """
    from pal.backtest.lookahead import audit_features
    from pal.data.service import get_adapter

    frame = get_adapter("synthetic").fetch(
        "MNQ", interval="5m", start="2024-01-01", end="2024-03-01").frame
    report = audit_features(frame)
    assert report["features_checked"] > 0
    assert report["clean"], f"look-ahead leakage in: {report['leaks']}"


def test_futures_pnl_applies_the_contract_multiplier():
    """A 1-point move must be worth the contract multiplier, not 1."""
    from pal.data.futures import point_value

    assert point_value("MNQ") == 2.0
    assert point_value("ES") == 50.0
    assert point_value("AAPL") == 1.0  # equities are unscaled

