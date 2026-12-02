"""Pre-breakout engine tests: leakage, labels, statistics and rejection.

These tests use deterministic synthetic bars so they run offline and always
produce the same numbers. They verify the properties that matter for honesty:

* features never use future data (look-ahead leakage),
* labels never use past data,
* the false-discovery correction behaves,
* validation rejects a known-null score and accepts a known-real one,
* the scanner never produces an order path.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pal.prebreakout.breakouts import DOWN_OUTCOMES, base_rates, label_all, label_symbol
from pal.prebreakout.footprint import FOOTPRINT_FEATURES, compute_footprint
from pal.prebreakout.score import score_panel, train_score
from pal.prebreakout.study import benjamini_hochberg, build_panel, run_study
from pal.prebreakout.validation import chronological_slices, validate


def make_bars(n=260, seed=1, start_price=2.0, drift=0.0, vol=0.04):
    """Deterministic random-walk daily bars with a canonical schema."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2022-01-03", periods=n)
    rets = rng.normal(drift, vol, n)
    close = start_price * np.cumprod(1 + rets)
    close = np.clip(close, 0.2, None)
    high = close * (1 + np.abs(rng.normal(0, vol / 2, n)))
    low = close * (1 - np.abs(rng.normal(0, vol / 2, n)))
    open_ = close * (1 + rng.normal(0, vol / 4, n))
    volume = rng.lognormal(13, 0.6, n)
    return pd.DataFrame({
        "ts": dates.strftime("%Y-%m-%dT00:00:00Z"),
        "open": open_, "high": high, "low": low, "close": close, "volume": volume,
    })


@pytest.fixture
def bars():
    return {"AAA": make_bars(seed=1), "BBB": make_bars(seed=2, drift=0.001),
            "CCC": make_bars(seed=3, vol=0.06)}


# -- footprint ------------------------------------------------------------

def test_footprint_has_all_features(bars):
    fp = compute_footprint(bars["AAA"])
    for name in FOOTPRINT_FEATURES:
        assert name in fp.columns
    assert len(fp) == len(bars["AAA"])


def test_footprint_has_no_lookahead(bars):
    """Truncating the future must not change any past feature value."""
    frame = bars["AAA"]
    full = compute_footprint(frame)
    cut = 180
    partial = compute_footprint(frame.iloc[:cut])
    # compare the last 40 fully-formed rows of the truncated frame
    a = full.iloc[cut - 40:cut].reset_index(drop=True)
    b = partial.iloc[-40:].reset_index(drop=True)
    for name in FOOTPRINT_FEATURES:
        av = a[name].to_numpy(dtype=float)
        bv = b[name].to_numpy(dtype=float)
        mask = ~(np.isnan(av) | np.isnan(bv))
        assert np.allclose(av[mask], bv[mask], atol=1e-9), f"leak in {name}"


def test_footprint_features_finite_or_nan(bars):
    fp = compute_footprint(bars["AAA"])
    numeric = fp.drop(columns="ts").to_numpy(dtype=float)
    assert not np.isinf(numeric).any()


# -- breakouts ------------------------------------------------------------

def test_label_symbol_produces_outcomes(bars):
    lab = label_symbol("AAA", bars["AAA"])
    df = lab.frame()
    assert not df.empty
    assert set(df["label"].unique()) == {"up30_5d", "up50_10d", "up100_20d"}
    assert df["hit"].dtype == bool


def test_label_requires_forward_window(bars):
    frame = bars["AAA"]
    full = label_symbol("AAA", frame, require_forward=True).frame()
    # the longest horizon (20) is binding: only n-20 observations keep a full window
    assert full.groupby("label").size()["up100_20d"] == len(frame) - 20
    # shorter horizons retain more observations
    assert full.groupby("label").size()["up30_5d"] == len(frame) - 5


def test_label_no_lookahead(bars):
    """An outcome for date T must be identical whether or not later bars exist."""
    frame = bars["AAA"]
    cut = 200
    full = label_symbol("AAA", frame).frame()
    partial = label_symbol("AAA", frame.iloc[:cut]).frame()
    common = set(partial["as_of"])
    a = full[full["as_of"].isin(common)].set_index(["as_of", "label"]).sort_index()
    b = partial.set_index(["as_of", "label"]).sort_index()
    j = a.join(b, lsuffix="_full", rsuffix="_part", how="inner")
    assert len(j) > 100
    assert (j["hit_full"] == j["hit_part"]).all()


def test_downside_outcomes_are_negative(bars):
    df = label_all({"AAA": bars["AAA"]}, outcomes=DOWN_OUTCOMES)
    assert set(df["label"].unique()) == {"down30_5d", "down50_10d"}
    assert (df["target_pct"] < 0).all()


def test_base_rates_structure(bars):
    df = label_all(bars)
    rates = base_rates(df)
    assert set(rates) == {"up30_5d", "up50_10d", "up100_20d"}
    for r in rates.values():
        assert 0.0 <= r["base_rate"] <= 1.0
        assert r["n"] > 0


# -- statistics -----------------------------------------------------------

def test_benjamini_hochberg_monotone():
    p = np.array([0.001, 0.01, 0.02, 0.5, 0.9])
    q = benjamini_hochberg(p)
    assert np.all(q >= p - 1e-12)
    assert np.all(q <= 1.0)
    # sorted p must map to sorted q
    order = np.argsort(p)
    assert np.all(np.diff(q[order]) >= -1e-12)


def test_benjamini_hochberg_handles_nan():
    q = benjamini_hochberg(np.array([0.01, np.nan, 0.5]))
    assert q[1] == 1.0
    assert q[0] < 0.5


def test_study_detects_injected_signal():
    """A feature that is causal for the outcome must be flagged significant."""
    rng = np.random.default_rng(0)
    n = 4000
    feat = rng.normal(0, 1, n)
    # outcome depends on the feature: high feature -> breakout
    hit = rng.random(n) < 1.0 / (1.0 + np.exp(-(1.5 * feat - 2.0)))
    panel = pd.DataFrame({
        "symbol": "X", "as_of": pd.date_range("2023-01-02", periods=n).strftime("%Y-%m-%d"),
        "hit": hit, "signal": feat,
    })
    res = run_study(panel, label="up100_20d", features=["signal"])
    assert res.tests
    t = res.tests[0]
    assert t.p_value < 1e-6
    assert t.cliff_delta > 0.2
    assert t.significant


def test_study_finds_nothing_in_pure_noise():
    rng = np.random.default_rng(1)
    n = 3000
    panel = pd.DataFrame({
        "symbol": "X", "as_of": pd.date_range("2023-01-02", periods=n).strftime("%Y-%m-%d"),
        "hit": rng.random(n) < 0.1, "noise": rng.normal(0, 1, n),
    })
    res = run_study(panel, label="up100_20d", features=["noise"])
    assert res.tests
    assert not res.tests[0].significant


# -- score + validation ---------------------------------------------------

def _panel_with_signal(n=6000, seed=3):
    rng = np.random.default_rng(seed)
    # span 2+ calendar years so the regime-stability gate is genuinely exercised
    dates = pd.bdate_range("2021-11-01", "2023-11-01").strftime("%Y-%m-%d")
    asof = rng.choice(dates, n)
    feat = rng.normal(0, 1, n)
    hit = rng.random(n) < 1.0 / (1.0 + np.exp(-(1.2 * feat - 2.2)))
    return pd.DataFrame({
        "symbol": np.array(["A", "B", "C"])[rng.integers(0, 3, n)],
        "as_of": asof, "hit": hit, "signal": feat,
        "terminal_return": rng.normal(0.02, 0.2, n),
        "entry_close": rng.uniform(0.5, 5, n),
    })


def test_chronological_slices_are_ordered():
    d = pd.Series(pd.date_range("2021-01-01", periods=100).strftime("%Y-%m-%d"))
    s = chronological_slices(d)
    assert s["train"][0] <= s["train"][1] < s["validation"][0]
    assert s["validation"][1] < s["test"][1]


def test_validate_accepts_real_signal():
    panel = _panel_with_signal()
    model = train_score(panel, top_k=1)
    rep = validate(panel, model, min_lift=1.25, n_trials=5)
    assert rep.verdict == "validated", rep.reasons


def test_validate_rejects_pure_noise():
    rng = np.random.default_rng(9)
    n = 6000
    dates = pd.date_range("2021-11-01", periods=400).strftime("%Y-%m-%d")
    panel = pd.DataFrame({
        "symbol": "A", "as_of": rng.choice(dates, n),
        "hit": rng.random(n) < 0.1, "signal": rng.normal(0, 1, n),
        "terminal_return": rng.normal(0, 0.2, n), "entry_close": 2.0,
    })
    model = train_score(panel, top_k=1)
    rep = validate(panel, model, min_lift=1.25, n_trials=5)
    assert rep.verdict == "rejected"


def test_score_rejects_volatility_proxy():
    """A feature flagged as bidirectional must be excluded from the score."""
    panel = _panel_with_signal()
    model = train_score(panel, directional={"signal": -0.5}, top_k=1)
    assert "signal" in [r["feature"] for r in model.rejected]


def test_score_panel_is_deterministic():
    panel = _panel_with_signal()
    model = train_score(panel, top_k=1)
    a = score_panel(panel, model)
    b = score_panel(panel, model)
    assert np.allclose(a.to_numpy(), b.to_numpy())


# -- scanner safety -------------------------------------------------------

def test_scanner_module_has_no_order_path():
    """Strip comments/docstrings, then assert no order-routing call exists."""
    import io
    import tokenize

    import pal.prebreakout.scanner as sc

    with open(sc.__file__, "rb") as fh:
        code_tokens = [t.string.lower() for t in tokenize.tokenize(fh.readline)
                       if t.type not in (tokenize.COMMENT, tokenize.STRING)]
    code = " ".join(code_tokens)
    for banned in ("place_order", "submit_order", "create_order", "broker_api",
                   "api_secret", "live_trading=true"):
        assert banned not in code


def test_scan_produces_explained_signals(bars):
    from pal.prebreakout.scanner import scan
    panel = build_panel(bars, label_all(bars), label="up30_5d")
    model = train_score(panel, top_k=3)
    res = scan(bars, model, top_n=3)
    assert res.scanned >= 0
    for sig in res.signals:
        assert sig.reasons  # every signal explains itself
        assert sig.invalidation
        assert sig.risks



def test_validate_rejects_precomputed_scores_without_model():
    """A rejected single-feature candidate must be reportable without a model."""
    rng = np.random.default_rng(17)
    n = 6000
    dates = pd.date_range("2021-11-01", periods=400).strftime("%Y-%m-%d")
    panel = pd.DataFrame({
        "symbol": "A", "as_of": rng.choice(dates, n),
        "hit": rng.random(n) < 0.1,
        "terminal_return": rng.normal(0, 0.2, n),
        "entry_close": 2.0,
    })
    scores = pd.Series(rng.normal(0, 1, n), index=panel.index)
    rep = validate(panel, scores=scores, min_lift=1.25, n_trials=5)
    assert rep.verdict == "rejected"
    assert rep.rejected
    assert rep.rejected[0]["model"] == "precomputed"



def test_build_panel_carries_outcome_metadata_without_feature_leakage(bars):
    outcomes = label_all(bars)
    panel = build_panel(bars, outcomes, label="up30_5d")
    assert {"horizon", "target_pct", "entry_close", "terminal_return"}.issubset(panel.columns)
    model = train_score(panel, top_k=100)
    accepted = set(model.accepted_features())
    assert not accepted.intersection({
        "horizon", "target_pct", "entry_close", "terminal_return",
        "max_favorable", "max_adverse", "days_to_hit",
        "max_drawdown_after", "n_forward",
    })


def test_block_bootstrap_preserves_date_clusters_and_horizon():
    from pal.prebreakout.validation import _block_bootstrap_comparison

    rng = np.random.default_rng(23)
    dates = pd.bdate_range("2022-01-03", periods=160).strftime("%Y-%m-%d")
    rows = []
    for date in dates:
        market_shock = rng.random() < 0.1
        for symbol in range(8):
            signal = rng.normal()
            hit = (signal > 0.8) or market_shock
            rows.append({"as_of": date, "hit": hit, "score": signal,
                         "horizon": 10})
    panel = pd.DataFrame(rows)
    scores = panel["score"]
    diff, low, high, p = _block_bootstrap_comparison(panel, scores, n_boot=250)
    assert diff > 0
    assert low <= diff <= high
    assert 0 <= p <= 1
