"""Tests for the QQQ options momentum research engine.

The emphasis is on the safety and honesty invariants, because those are the
things a quant system can get quietly wrong:

* an unquotable contract can never be filled,
* no code path produces an option P&L from underlying prices,
* no signal is taken inside the opening range,
* the scanner never forces a trade,
* a profitability claim is refused on shadow data,
* the holdout is scored once and is not used for tuning.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pal.qqq_options import (
    MAX_RISK_PER_TRADE,
    SHADOW_LABEL,
    TARGET_SESSION,
)
from pal.qqq_options import fills, options_data, scanner, signals, validation
from pal.qqq_options.options_data import ChainSnapshot, Contract
from pal.qqq_options.shadow import run_shadow, simulate_shadow, summarize


# -- fixtures ------------------------------------------------------------

def _bars(day: str, *, n: int = 40, start: float = 400.0, drift: float = 0.0,
          volume: float = 1000.0) -> pd.DataFrame:
    """Synthetic intraday bars in UTC for one ET session, 09:30 onward."""
    ts = pd.date_range(f"{day} 14:30", periods=n, freq="5min", tz="UTC")
    close = start + drift * np.arange(n)
    return pd.DataFrame({
        "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "open": close, "high": close + 0.05, "low": close - 0.05,
        "close": close, "volume": volume,
    })


def _quoted(strike=400.0, right="call", bid=2.0, ask=2.2) -> Contract:
    return Contract(
        symbol=f"QQQ260101{right[0].upper()}{strike}", expiry="2026-12-01",
        strike=strike, right=right, bid=bid, ask=ask, last_price=2.1,
        volume=500, open_interest=1000, implied_volatility=0.2,
        last_trade_utc=None, quality="quoted", spread=0.2,
        spread_pct=0.095, mid=2.1, tradable=True)


def _unquotable() -> Contract:
    return Contract(
        symbol="QQQ260101C400", expiry="2026-12-01", strike=400.0,
        right="call", bid=0.0, ask=0.0, last_price=38.77, volume=64,
        open_interest=0, implied_volatility=0.00001, last_trade_utc=None,
        quality="no_quote", tradable=False)


# -- options data --------------------------------------------------------

def test_zero_bid_zero_ask_is_unquotable():
    c = options_data.classify_contract(
        "QQQ", "2026-12-01", 400.0, "call",
        {"bid": 0, "ask": 0, "lastPrice": 38.0, "volume": 10, "openInterest": 0})
    assert c.quality == "no_quote"
    assert c.tradable is False
    assert c.mid is None, "a 0/0 mid is not a price"


def test_zero_bid_with_ask_is_flagged_not_priced():
    c = options_data.classify_contract(
        "QQQ", "2026-12-01", 400.0, "call",
        {"bid": 0, "ask": 1.5, "lastPrice": 1.4, "volume": 10, "openInterest": 500})
    assert c.quality == "zero_bid"
    assert c.tradable is False
    assert c.mid is None


def test_quoted_contract_computes_spread():
    c = options_data.classify_contract(
        "QQQ", "2026-12-01", 400.0, "call",
        {"bid": 2.0, "ask": 2.2, "lastPrice": 2.1, "volume": 500,
         "openInterest": 1000})
    assert c.quality == "quoted"
    assert c.mid == pytest.approx(2.1)
    assert c.spread_pct == pytest.approx(0.2 / 2.1, rel=1e-3)


def test_wide_spread_is_not_tradable():
    c = options_data.classify_contract(
        "QQQ", "2026-12-01", 400.0, "call",
        {"bid": 1.0, "ask": 2.0, "lastPrice": 1.5, "volume": 500,
         "openInterest": 1000})
    assert c.quality == "quoted"
    assert c.tradable is False
    assert any("spread" in r for r in c.reasons)


def test_data_gaps_are_declared():
    assert any("historical option chain" in g for g in options_data.DATA_GAPS)
    assert any("zero" in g for g in options_data.DATA_GAPS)


def test_quote_readiness_refuses_without_tradable():
    snap = ChainSnapshot("QQQ", "2026-12-01", "now", contracts=[_unquotable()])
    rep = options_data.quote_readiness([snap])
    assert rep["can_price_a_trade"] is False
    assert "shadow" in rep["verdict"]


# -- fills ---------------------------------------------------------------

@pytest.mark.parametrize("model", ["ask_entry_bid_exit", "realistic_limit", "midpoint"])
def test_fill_on_unquotable_raises(model):
    with pytest.raises(fills.UnquotableContract):
        fills.entry_price(_unquotable(), model)


def test_fill_models_order_by_conservatism():
    c = _quoted()
    conservative = fills.entry_price(c, "ask_entry_bid_exit").entry_price
    limit = fills.entry_price(c, "realistic_limit").entry_price
    mid = fills.entry_price(c, "midpoint").entry_price
    assert conservative >= limit >= mid
    assert mid == pytest.approx(2.1)
    assert fills.entry_price(c, "midpoint").optimistic is True
    assert fills.entry_price(c, "ask_entry_bid_exit").optimistic is False


def test_round_trip_pnl_charges_fees_and_flags_optimism():
    c = _quoted()
    res = fills.round_trip_pnl(c, c, model="midpoint", contracts=1)
    assert res["fees"] > 0
    assert res["optimistic"] is True
    # same contract in and out, midpoint both ways: gross zero, net negative
    assert res["gross_pnl"] == pytest.approx(0.0, abs=1e-6)
    assert res["net_pnl"] < 0


def test_round_trip_pnl_refuses_unquotable():
    with pytest.raises(fills.UnquotableContract):
        fills.round_trip_pnl(_unquotable(), _unquotable(), model="midpoint")


# -- signals -------------------------------------------------------------

def test_no_signal_inside_opening_range():
    day = "2026-11-24"
    f5 = _bars(day, n=40, drift=1.0)
    f15 = _bars(day, n=14, drift=1.0)
    sigs = signals.detect(f5, f15, day)
    orb_end = pd.Timestamp(f"{day} 09:45", tz="America/New_York")
    for s in sigs:
        ts = pd.Timestamp(s.ts_utc).tz_convert("America/New_York")
        assert ts >= orb_end, f"signal {s.ts_et} is inside the opening range"


def test_opening_range_uses_first_15_minutes_only():
    day = "2026-11-24"
    f5 = _bars(day, n=40, start=400.0, drift=0.0)
    orb = signals.opening_range(f5, day)
    assert orb is not None
    assert orb["bars"] == 3, "09:30, 09:35, 09:40 are the three 5m bars in the range"
    assert orb["start_et"].endswith("09:30")
    assert orb["end_et"].endswith("09:45")


def test_rvol_uses_prior_bars_only():
    day = "2026-11-24"
    f5 = _bars(day, n=40, volume=1000.0)
    f5.loc[30, "volume"] = 100000.0
    prepared = signals.prepare(f5)
    # the spike bar's own volume must not be in its denominator
    assert prepared.loc[30, "rvol"] > 10


def test_prepare_adds_expected_indicators():
    day = "2026-11-24"
    p = signals.prepare(_bars(day, n=40))
    for col in ("ema9", "ema20", "rsi", "rvol", "vwap"):
        assert col in p.columns


def test_signal_carries_reasons_and_both_timezones():
    day = "2026-11-24"
    f5 = _bars(day, n=40, drift=1.5)
    f15 = _bars(day, n=14, drift=1.5)
    sigs = signals.detect(f5, f15, day)
    for s in sigs:
        assert s.reasons, "every signal must explain itself"
        assert "ET" in s.ts_et and "PT" in s.ts_pt
        assert s.direction in ("CALL", "PUT")
        assert s.strategy in signals.__dict__ or s.strategy in (
            "orb15_vwap_retest", "vwap_reclaim_rejection", "pullback5_trend15")


# -- shadow --------------------------------------------------------------

def test_shadow_entry_is_next_bar_open_not_signal_bar():
    day = "2026-11-24"
    f5 = _bars(day, n=40, drift=0.5)
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="vwap_reclaim_rejection", direction="CALL", price=400.0)
    trade = simulate_shadow(sig, f5)
    sig_ts = pd.Timestamp(sig.ts_utc)
    assert pd.Timestamp(trade.entry_ts_utc) > sig_ts


def test_shadow_is_labelled_proxy_and_has_no_option_pnl():
    day = "2026-11-24"
    f5 = _bars(day, n=40, drift=0.5)
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="vwap_reclaim_rejection", direction="CALL", price=400.0)
    trade = simulate_shadow(sig, f5)
    assert trade.label == SHADOW_LABEL
    d = trade.to_dict()
    assert "option_pnl" not in d
    assert d["risk_measurable"] is False


def test_shadow_summary_declares_no_option_pnl():
    day = "2026-11-24"
    f5 = _bars(day, n=40, drift=0.5)
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="vwap_reclaim_rejection", direction="CALL", price=400.0)
    trades = run_shadow([sig], f5)
    s = summarize(trades)
    assert s["option_pnl_available"] is False
    assert s["label"] == SHADOW_LABEL


def test_stop_is_checked_before_target_on_ambiguous_bar():
    """A bar that touches both must be scored as a loss (conservative)."""
    day = "2026-11-24"
    n = 40
    ts = pd.date_range(f"{day} 14:30", periods=n, freq="5min", tz="UTC")
    close = np.full(n, 400.0)
    high = np.full(n, 400.05)
    low = np.full(n, 399.95)
    # a single wide bar after the signal that hits both stop and target
    high[8], low[8] = 405.0, 395.0
    f5 = pd.DataFrame({"ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "open": close, "high": high, "low": low,
                       "close": close, "volume": 1000.0})
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="vwap_reclaim_rejection", direction="CALL", price=400.0)
    trade = simulate_shadow(sig, f5)
    assert trade.exit_reason == "stop"
    assert trade.underlying_return_pct < 0


# -- scanner -------------------------------------------------------------

def test_scanner_returns_no_trade_when_nothing_fires():
    day = "2026-11-24"
    flat = _bars(day, n=40, drift=0.0, volume=1000.0)
    decisions = scanner.scan_session(flat, flat, session=day)
    assert decisions
    assert all(d.action in ("NO TRADE", "CALL", "PUT") for d in decisions)
    # with a perfectly flat series the only defensible answer is NO TRADE
    assert any(d.action == "NO TRADE" for d in decisions)


def test_scanner_blocks_trade_when_confirmation_disagrees():
    """A CALL whose confirmation symbols both fell must be vetoed."""
    day = "2026-11-24"
    falling = _bars(day, n=40, drift=-1.5)
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et=f"{day} 10:00 ET",
        ts_pt=f"{day} 07:00 PT", symbol="QQQ",
        strategy="orb15_vwap_retest", direction="CALL", price=400.0,
        reasons=["test"])
    d = scanner._decide_one(sig, 400.0, {"SPY": falling, "^NDX": falling}, None)
    assert d.action == "NO TRADE"
    assert "disagree" in d.reason


def test_scanner_allows_trade_when_confirmation_agrees():
    """The same CALL with rising confirmation must not be vetoed."""
    day = "2026-11-24"
    rising = _bars(day, n=40, drift=1.5)
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et=f"{day} 10:00 ET",
        ts_pt=f"{day} 07:00 PT", symbol="QQQ",
        strategy="orb15_vwap_retest", direction="CALL", price=400.0,
        reasons=["test"])
    d = scanner._decide_one(sig, 400.0, {"SPY": rising, "^NDX": rising}, None)
    assert d.action == "CALL"
    assert "confirmation 2/2 agree" in d.reason


def test_risk_cap_blocks_expensive_contract():
    c = _quoted(bid=2.0, ask=3.0)  # $300 per contract, above the $25 cap
    c = Contract(**{**c.__dict__, "spread_pct": 0.05, "tradable": True})
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="orb15_vwap_retest", direction="CALL", price=400.0,
        reasons=["test"])
    snap = ChainSnapshot("QQQ", "2026-12-01", "now", contracts=[c])
    d = scanner._decide_one(sig, 400.0, None, {"2026-12-01": snap})
    assert d.action == "NO TRADE"
    assert "cap" in d.reason
    assert d.risk_checked is True


def test_scanner_shadow_mode_invents_no_price():
    sig = signals.Signal(
        ts_utc="2026-11-24T15:00:00Z", ts_et="2026-11-24 10:00 ET",
        ts_pt="2026-11-24 07:00 PT", symbol="QQQ",
        strategy="orb15_vwap_retest", direction="CALL", price=400.0,
        reasons=["test"])
    snap = ChainSnapshot("QQQ", "2026-12-01", "now", contracts=[_unquotable()])
    d = scanner._decide_one(sig, 400.0, None, {"2026-12-01": snap})
    assert d.contract is None
    assert d.bid is None and d.ask is None
    assert "no option price invented" in d.reason
    assert d.mode == SHADOW_LABEL


def test_daily_risk_state_caps_loss():
    state = scanner.daily_risk_state([], realised_pnl=-60.0)
    assert state["cap_reached"] is True
    assert state["remaining_loss_budget"] == 0.0


def test_record_csv_has_audit_fields():
    day = "2026-11-24"
    flat = _bars(day, n=40)
    decisions = scanner.scan_session(flat, flat, session=day)
    frame = scanner.record_csv(decisions)
    for col in ("ts_pt", "action", "reason", "underlying_price", "mode"):
        assert col in frame.columns


# -- validation ----------------------------------------------------------

def _trade_frame(n=200, mean=0.001, seed=7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.date_range("2026-09-04", periods=n // 4, freq="B")
    rows = []
    for i in range(n):
        day = days[i % len(days)].strftime("%Y-%m-%d")
        rows.append({
            "ts_utc": f"{day}T15:{i % 60:02d}:00Z",
            "strategy": ["orb15_vwap_retest", "vwap_reclaim_rejection",
                         "pullback5_trend15"][i % 3],
            "direction": "CALL" if i % 2 else "PUT",
            "underlying_return_pct": float(rng.normal(mean, 0.004)),
            "exit_reason": "target" if i % 2 else "stop",
        })
    return pd.DataFrame(rows)


def test_benjamini_hochberg_monotone_and_bounded():
    p = [0.001, 0.02, 0.04, 0.5, 0.9]
    q = validation.benjamini_hochberg(p)
    assert np.all(q >= np.array(p) - 1e-12)
    assert np.all((q >= 0) & (q <= 1))


def test_profit_factor_and_drawdown():
    r = np.array([0.01, 0.02, -0.01, -0.005])
    assert validation.profit_factor(r) == pytest.approx(0.03 / 0.015)
    assert validation.max_drawdown(np.array([0.1, -0.5])) < 0


def test_validation_rejects_noise():
    rep = validation.run_validation(_trade_frame(mean=0.0))
    assert rep.verdict == "rejected"
    assert rep.profitability_claimed is False


def test_validation_never_claims_profitability_on_shadow():
    rep = validation.run_validation(_trade_frame(mean=0.002))
    verdict = validation.claim_profitability(rep)
    assert verdict["claim"] == "cannot_claim"
    assert verdict["profitable"] is None
    assert rep.label == SHADOW_LABEL


def test_holdout_is_chronologically_last():
    trades = _trade_frame()
    rep = validation.run_validation(trades)
    assert rep.splits["train"]["end"] < rep.splits["validation"]["start"]
    assert rep.splits["validation"]["end"] < rep.splits["holdout"]["start"]


def test_chronological_split_too_short_returns_empty():
    assert validation.chronological_bounds(pd.Series(["2026-01-01"])) == {}


def test_stability_flags_fragile_edge():
    frag = validation.stability_report(
        pd.DataFrame(), "orb15_vwap_retest",
        parameter_sets=[{"name": "a", "mean_pct": 0.002, "n": 50},
                        {"name": "b", "mean_pct": -0.001, "n": 50},
                        {"name": "c", "mean_pct": -0.002, "n": 50}])
    assert frag["assessed"] is True
    assert frag["stable"] is False


# -- safety --------------------------------------------------------------

def test_package_has_no_broker_or_order_routing():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "pal" / "qqq_options"
    banned = ("ib_insync", "alpaca_trade_api", "tradovate", "place_order",
              "submit_order", "broker_api")
    for f in root.glob("*.py"):
        text = f.read_text().lower()
        for word in banned:
            assert word not in text, f"{f.name} references {word}"


def test_readiness_offline_is_structural_and_declares_risk():
    from pal.qqq_options.readiness import build_readiness
    rep = build_readiness(TARGET_SESSION, check_network=False)
    assert rep.ready_for_option_fill is False
    assert rep.risk["live_trading"] is False
    assert rep.risk["order_routing"] is False
    assert rep.risk["max_risk_per_trade"] == MAX_RISK_PER_TRADE
