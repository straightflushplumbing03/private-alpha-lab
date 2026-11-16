"""PAL Edge Discovery.

The generator is a frozen catalogue: each feature threshold is an atom, atoms
from different families are paired, and every atom and pair is tested long and
short. Horizons are 5, 15, and 30 minutes, plus one session. A horizon the
bars cannot resolve is stored as a skip and is not given a p-value.

Selection uses only the training and validation segments and walk-forward
folds on the pre-holdout sample. The locked holdout is scored after that
decision and cannot change it.

Benjamini-Hochberg is applied to the p-values of the trials that were actually
tested. Deflated Sharpe uses that same trial count, each trial's per-trade
Sharpe with its skew and kurtosis, and the cross-trial variance of those
per-trade Sharpes. A shuffled-label pass count is the null baseline for the
whole search.

Walk-forward is anchored and covers every fold of the pre-holdout sample.
Each trial reports the fraction of folds with positive net expectancy, and
each horizon also reports a walk-forward with per-fold re-selection: the
search is re-run on each fold's training window and its pick is scored on the
next test window.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

from pal.backtest.costs import EQUITY_DEFAULT, CostModel
from pal.backtest.validation import (
    chronological_split,
    deflated_sharpe_ratio,
    sharpe_moments,
    trial_sharpe_variance,
    walk_forward_folds,
    walk_forward_reselect,
)
from pal.features import compute as compute_features
from pal.quantum import features as _features  # noqa: F401
from pal.quantum.data_foundation import inspect_frame, median_bar_minutes

FDR_ALPHA = 0.05
MIN_TRAIN_TRADES = 30
MIN_VALIDATION_TRADES = 10
MIN_WALK_FORWARD = 0.5
DSR_MIN = 0.5
RANK_FLOOR = 20

_HORIZON_MINUTES = (("5m", 5), ("15m", 15), ("30m", 30))


def benjamini_hochberg_q(p_values: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg q-values, clipped to [0, 1]. NaNs stay NaN."""
    p = np.asarray(p_values, dtype=float)
    q = np.full(p.shape, np.nan)
    ok = np.isfinite(p)
    if not ok.any():
        return q
    vals = p[ok]
    m = vals.size
    order = np.argsort(vals)
    ranked = vals[order]
    raw = ranked * m / np.arange(1, m + 1)
    adj = np.minimum.accumulate(raw[::-1])[::-1]
    adj = np.clip(adj, 0.0, 1.0)
    placed = np.empty(m)
    placed[order] = adj
    q[ok] = placed
    return q


def trial_budget(bar_minutes: float = 5.0) -> dict:
    """How many trials the frozen catalogue defines at this bar size."""
    definitions = _definition_count(_catalog())
    tested_horizons = sum(1 for _label, mins in _HORIZON_MINUTES if bar_minutes <= mins + 1e-9)
    tested_horizons += 1  # one-session horizon is always defined
    skipped_horizons = len(_HORIZON_MINUTES) + 1 - tested_horizons
    return {
        "definitions": definitions,
        "sides": 2,
        "horizons_tested": tested_horizons,
        "horizons_skipped": skipped_horizons,
        "tested_trials": definitions * 2 * tested_horizons,
        "skipped_trials": definitions * 2 * skipped_horizons,
    }


def rank_top(trials: list[dict], *, k: int = 10) -> list[dict]:
    """The strongest in-sample results, failures included.

    Rank is absolute training t-statistic. It is not an out-of-sample sort,
    so a trial that looked strong and then failed still appears.
    """
    floor_used = 1
    pool: list[dict] = []
    for floor in (RANK_FLOOR, 5, 1):
        pool = [t for t in trials
                if t.get("p_value") is not None and (t.get("train_trades") or 0) >= floor]
        floor_used = floor
        if len(pool) >= min(k, 1):
            break
    pool.sort(key=lambda t: abs(float(t.get("train_t") or 0.0)), reverse=True)
    rows = []
    for i, trial in enumerate(pool[:k], start=1):
        row = {key: trial.get(key) for key in _PUBLIC_FIELDS}
        row["rank"] = i
        row["rank_basis"] = (
            "absolute in-sample t-statistic among trials with at least "
            f"{floor_used} training trades; not sorted by out-of-sample profit"
        )
        row["passed"] = bool(trial.get("selected"))
        row["reason"] = trial.get("reason") or ""
        rows.append(row)
    return rows


_PUBLIC_FIELDS = (
    "hypothesis_key", "expression", "side", "horizon", "horizon_bars", "status",
    "train_trades", "train_expectancy", "train_t", "p_value", "q_value", "bh_reject",
    "dsr", "validation_trades", "validation_expectancy",
    "oos_trades", "oos_expectancy", "oos_profit_factor", "oos_win_rate", "oos_max_drawdown",
    "holdout_trades", "holdout_expectancy", "holdout_profit_factor", "holdout_win_rate",
    "holdout_max_drawdown", "walk_forward_fraction", "n_trials", "selected",
)


def explain_trial(trial: dict) -> str:
    """Plain-English pass or fail. The holdout is described and does not decide."""
    n_trials = int(trial.get("n_trials") or 0)
    q = trial.get("q_value")
    dsr = trial.get("dsr")
    oos_bit = (
        f"Test-window result: {trial.get('oos_trades') or 0} trades, "
        f"expectancy {_fmt(trial.get('oos_expectancy'))} per share, "
        f"profit factor {_fmt(trial.get('oos_profit_factor'))}, "
        f"win rate {_fmt(trial.get('oos_win_rate'))}, "
        f"max drawdown {_fmt(trial.get('oos_max_drawdown'))} dollars per share. "
        f"Benjamini-Hochberg q-value {_fmt(q)} among {n_trials} tested trials. "
        f"Deflated Sharpe {_fmt(dsr)}."
    )
    holdout_bit = (
        f" Locked holdout, not used for the pass decision: "
        f"{trial.get('holdout_trades') or 0} trades, expectancy "
        f"{_fmt(trial.get('holdout_expectancy'))} per share."
    )
    if trial.get("status", "").startswith("untested"):
        return (
            f"Not tested. {trial.get('status').replace('_', ' ')}. "
            "It is stored so the skip is visible, and it is outside the false-discovery count."
        )
    if trial.get("selected"):
        return (
            "Passed the pre-registered discovery screen: the training difference "
            f"survived Benjamini-Hochberg at {FDR_ALPHA:.0%} among {n_trials} tests, "
            "training and validation expectancy stayed positive after costs, "
            f"validation had at least {MIN_VALIDATION_TRADES} trades, "
            f"walk-forward was positive in at least {MIN_WALK_FORWARD:.0%} of folds, "
            f"and deflated Sharpe was at least {DSR_MIN}. "
            + oos_bit + holdout_bit
            + " Passing this screen is not a promotion. A later 60 to 90 session "
            "paper window would be an evaluation milestone, not automatic validation."
        )
    reason = _fail_clause(trial)
    return "Failed. " + reason + " " + oos_bit + holdout_bit


def _fail_clause(trial: dict) -> str:
    if not trial.get("bh_reject"):
        return (
            "The training p-value did not survive Benjamini-Hochberg "
            f"at {FDR_ALPHA:.0%} once every tested trial in this search was counted."
        )
    if (trial.get("train_expectancy") or 0) <= 0:
        return (
            "The raw move differed from the other bars, but after spread, slippage, "
            "and commission the training expectancy was not positive."
        )
    if (trial.get("validation_trades") or 0) < MIN_VALIDATION_TRADES:
        return (
            f"Validation produced {trial.get('validation_trades') or 0} trades, "
            f"below the {MIN_VALIDATION_TRADES}-trade confirmation minimum."
        )
    if (trial.get("validation_expectancy") or 0) <= 0:
        return "The validation window did not keep a positive expectancy after costs."
    wf = trial.get("walk_forward_fraction")
    if wf is None or wf < MIN_WALK_FORWARD:
        return (
            "Walk-forward on the pre-holdout sample was positive in "
            f"{_fmt(wf)} of the folds, below {MIN_WALK_FORWARD:.0%}."
        )
    if (trial.get("dsr") or 0) < DSR_MIN:
        return (
            f"Deflated Sharpe was {_fmt(trial.get('dsr'))}, below {DSR_MIN}, "
            "so the training Sharpe is still consistent with having searched this many trials."
        )
    return "A screen rule failed."


def _fmt(value) -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isinf(number):
        return "infinite"
    if math.isnan(number):
        return "n/a"
    return f"{number:.4g}"


def run_search(frame: pd.DataFrame, *, symbol: str = "", interval: str = "",
               other: pd.DataFrame | None = None, other_symbol: str = "",
               permutations: int = 5, seed: int = 11,
               cost: CostModel | None = None,
               max_hypotheses: int | None = None,
               fdr_alpha: float = FDR_ALPHA) -> dict:
    """Search ``frame``. ``max_hypotheses`` truncates the catalogue and is labeled."""
    cost = cost or EQUITY_DEFAULT
    foundation = inspect_frame(
        frame, other, symbol=symbol, other_symbol=other_symbol, interval=interval)
    if not foundation["ok"]:
        return {"ok": False, "foundation": foundation, "trials": [], "top": [],
                "truncated": False}
    minutes = foundation["median_bar_minutes"] or median_bar_minutes(frame)
    atoms = _build_atoms(frame)
    definitions = _definitions(atoms)
    truncated = False
    if max_hypotheses is not None and max_hypotheses >= 0:
        definitions = definitions[:max_hypotheses]
        truncated = True
    horizons = _horizons(frame, minutes)
    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    open_ = pd.to_numeric(frame["open"], errors="coerce").to_numpy(dtype=float)
    masks = [item["mask"] for item in definitions]
    if masks:
        matrix = np.column_stack(masks)
    else:
        matrix = np.zeros((len(frame), 0), dtype=bool)
    trials: list[dict] = []
    reselection: dict = {}
    for horizon in horizons:
        if horizon["bars"] is None:
            for definition in definitions:
                for side in ("long", "short"):
                    trials.append(_skip(definition, side, horizon))
            continue
        reselection[horizon["label"]] = _evaluate_horizon(
            trials, definitions, matrix, close, open_, horizon, cost,
            fdr_alpha=fdr_alpha,
        )
    tested_idx = [i for i, t in enumerate(trials) if t.get("p_value") is not None]
    p = np.array([trials[i]["p_value"] for i in tested_idx], dtype=float)
    q = benjamini_hochberg_q(p)
    n_tested = int(len(tested_idx))
    var_sr = trial_sharpe_variance([
        trials[i].get("train_sharpe") for i in tested_idx
        if int(trials[i].get("train_trades") or 0) >= 2
    ])
    for local, i in enumerate(tested_idx):
        trials[i]["q_value"] = float(q[local]) if np.isfinite(q[local]) else None
        trials[i]["bh_reject"] = bool(np.isfinite(q[local]) and q[local] <= fdr_alpha)
        trials[i]["n_trials"] = n_tested
        sharpe = float(trials[i].get("train_sharpe") or 0.0)
        trades = int(trials[i].get("train_trades") or 0)
        trials[i]["dsr"] = float(deflated_sharpe_ratio(
            sharpe=sharpe, n_obs=trades, n_trials=max(2, n_tested),
            skew=float(trials[i].get("train_skew") or 0.0),
            kurtosis=float(trials[i].get("train_kurtosis") or 3.0),
            variance_of_sharpe=var_sr))
        trials[i]["selected"] = _passes(trials[i])
        trials[i]["status"] = "passed_screen" if trials[i]["selected"] else "failed_screen"
        trials[i]["reason"] = explain_trial(trials[i])
    for trial in trials:
        if trial.get("p_value") is None:
            trial["n_trials"] = n_tested
            trial["reason"] = explain_trial(trial)
            trial["selected"] = False
    shuffled = _shuffled_passes(
        matrix, close, horizons, permutations=permutations, seed=seed, alpha=fdr_alpha,
    ) if permutations and n_tested else {"permutations": 0, "mean_fdr_passes": None}
    for trial in trials:
        trial.pop("train_sharpe", None)
        trial.pop("train_skew", None)
        trial.pop("train_kurtosis", None)
    top = rank_top(trials, k=10)
    selected = [t for t in trials if t.get("selected")]
    return {
        "ok": True,
        "truncated": truncated,
        "foundation": foundation,
        "fdr_alpha": fdr_alpha,
        "n_definitions": len(definitions),
        "n_tested": n_tested,
        "n_skipped": int(sum(1 for t in trials if t.get("p_value") is None)),
        "n_selected": len(selected),
        "n_trials": n_tested,
        "shuffled_label_baseline": shuffled,
        "dsr_trial_sharpe_variance": var_sr,
        "walk_forward_reselection": reselection,
        "unavailable_atoms": _unavailable(frame),
        "trials": trials,
        "top": top,
        "selected_keys": [t["hypothesis_key"] for t in selected],
        "rank_note": (
            "The top 10 are the strongest in-sample t-statistics. "
            "Failure stays in the list. The rank is not an out-of-sample ordering."
        ),
    }


def _passes(trial: dict) -> bool:
    return bool(
        trial.get("bh_reject")
        and (trial.get("train_expectancy") or 0) > 0
        and (trial.get("validation_trades") or 0) >= MIN_VALIDATION_TRADES
        and (trial.get("validation_expectancy") or 0) > 0
        and (trial.get("walk_forward_fraction") or 0) >= MIN_WALK_FORWARD
        and (trial.get("dsr") or 0) >= DSR_MIN
        and (trial.get("train_trades") or 0) >= MIN_TRAIN_TRADES
    )


def _evaluate_horizon(trials, definitions, matrix, close, open_, horizon, cost,
                      *, fdr_alpha: float = FDR_ALPHA) -> dict:
    bars = int(horizon["bars"])
    n = len(close)
    fwd = np.full(n, np.nan)
    if n > bars:
        base = close[: n - bars]
        nxt = close[bars:]
        good = (base > 0) & np.isfinite(base) & np.isfinite(nxt)
        out = np.full(n - bars, np.nan)
        np.divide(nxt, base, out=out, where=good)
        fwd[: n - bars] = out - 1.0
    # Adjacent labels over a multi-bar horizon share the same future window.
    # The significance test keeps one label every ``bars`` steps. Trade
    # statistics below stay on their own non-overlapping fills.
    fwd = _stride_returns(fwd, bars)
    split = chronological_split(n, purge=bars)
    screen = {
        "train": _screen(matrix, fwd, split.train[0], split.train[1], bars),
        "validation": _screen(matrix, fwd, split.validation[0], split.validation[1], bars),
        "test": _screen(matrix, fwd, split.test[0], split.test[1], bars),
        "holdout": _screen(matrix, fwd, split.holdout[0], split.holdout[1], bars),
    }
    pre_end = split.holdout[0] if split.holdout else n
    fold_pairs = _fold_ranges(pre_end, bars)
    folds = [test for _train, test in fold_pairs]
    reselection = _walk_forward_reselection(
        matrix, fwd, open_, close, pre_end, bars, cost, alpha=fdr_alpha)
    for fold in reselection["folds"]:
        if fold["selected"] is not None:
            fold["selected"]["expression"] = definitions[fold["selected"]["column"]]["expression"]
    for col, definition in enumerate(definitions):
        mask = matrix[:, col]
        wf = _walk_forward_fraction(mask, open_, close, folds, bars, cost)
        for side, sign in (("long", 1), ("short", -1)):
            p_value, t_stat = _side_p(screen["train"], col, sign)
            train_m = _trades(mask, sign, open_, close, split.train[0], split.train[1], bars, cost)
            val_m = _trades(mask, sign, open_, close, split.validation[0], split.validation[1], bars, cost)
            oos_m = _trades(mask, sign, open_, close, split.test[0], split.test[1], bars, cost)
            ho_m = _trades(mask, sign, open_, close, split.holdout[0], split.holdout[1], bars, cost)
            key = f"{side}|{definition['expression']}|{horizon['label']}"
            status = "tested" if p_value is not None else "untested_segment_too_short"
            trials.append({
                "hypothesis_key": key,
                "expression": definition["expression"],
                "side": side,
                "horizon": horizon["label"],
                "horizon_bars": bars,
                "status": status,
                "p_value": p_value,
                "train_t": t_stat,
                "train_sharpe": train_m["sharpe_per_trade"],
                "train_skew": train_m["skew"],
                "train_kurtosis": train_m["kurtosis"],
                "train_trades": train_m["trades"],
                "train_expectancy": train_m["expectancy"],
                "validation_trades": val_m["trades"],
                "validation_expectancy": val_m["expectancy"],
                "oos_trades": oos_m["trades"],
                "oos_expectancy": oos_m["expectancy"],
                "oos_profit_factor": oos_m["profit_factor"],
                "oos_win_rate": oos_m["win_rate"],
                "oos_max_drawdown": oos_m["max_drawdown"],
                "holdout_trades": ho_m["trades"],
                "holdout_expectancy": ho_m["expectancy"],
                "holdout_profit_factor": ho_m["profit_factor"],
                "holdout_win_rate": ho_m["win_rate"],
                "holdout_max_drawdown": ho_m["max_drawdown"],
                "walk_forward_fraction": wf if sign > 0 else _walk_forward_fraction(
                    mask, open_, close, folds, bars, cost, sign=-1),
                "walk_forward_folds": len(folds),
                "bh_reject": False,
                "q_value": None,
                "dsr": None,
                "selected": False,
                "n_trials": None,
            })
    return reselection


def _side_p(screen, col, sign):
    if screen is None:
        return None, 0.0
    if sign > 0:
        return _finite(screen["p_long"][col]), _finite(screen["t"][col]) or 0.0
    t_stat = -(_finite(screen["t"][col]) or 0.0)
    return _finite(screen["p_short"][col]), t_stat


def _finite(value):
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    return value


def _screen(matrix, fwd, start, end, bars):
    if matrix.size == 0 or end - bars <= start:
        return None
    idx = np.arange(start, end - bars)
    r = fwd[idx]
    valid = np.isfinite(r)
    if int(valid.sum()) < 20:
        return None
    use = matrix[idx] & valid[:, None]
    rz = np.where(valid, r, 0.0)
    n1 = use.sum(axis=0).astype(np.float64)
    sum1 = use.T @ rz
    sumsq1 = use.T @ (rz * rz)
    n = float(valid.sum())
    total = float(rz.sum())
    totalsq = float(np.dot(rz, rz))
    n2 = n - n1
    sum2 = total - sum1
    sumsq2 = totalsq - sumsq1
    t_stat, p_long, p_short = _welch(sum1, sumsq1, n1, sum2, sumsq2, n2)
    return {"t": t_stat, "p_long": p_long, "p_short": p_short, "n1": n1}


def _welch(sum1, sumsq1, n1, sum2, sumsq2, n2):
    ok = (n1 >= 5) & (n2 >= 5)
    m1 = np.divide(sum1, n1, out=np.zeros_like(n1), where=n1 > 0)
    m2 = np.divide(sum2, n2, out=np.zeros_like(n2), where=n2 > 0)
    v1 = np.divide(sumsq1 - (sum1 ** 2) / np.maximum(n1, 1), np.maximum(n1 - 1, 1),
                   out=np.zeros_like(n1), where=ok)
    v2 = np.divide(sumsq2 - (sum2 ** 2) / np.maximum(n2, 1), np.maximum(n2 - 1, 1),
                   out=np.zeros_like(n2), where=ok)
    v1 = np.maximum(v1, 0)
    v2 = np.maximum(v2, 0)
    se2 = v1 / np.maximum(n1, 1) + v2 / np.maximum(n2, 1)
    t_stat = np.divide(m1 - m2, np.sqrt(se2), out=np.zeros_like(se2), where=(se2 > 0) & ok)
    a = (v1 / np.maximum(n1, 1)) ** 2 / np.maximum(n1 - 1, 1)
    b = (v2 / np.maximum(n2, 1)) ** 2 / np.maximum(n2 - 1, 1)
    df = np.divide(se2 ** 2, a + b, out=np.ones_like(se2), where=(a + b) > 0)
    df = np.maximum(df, 1.0)
    p_long = np.ones_like(t_stat)
    p_short = np.ones_like(t_stat)
    if ok.any():
        p_long[ok] = student_t.sf(t_stat[ok], df[ok])
        p_short[ok] = student_t.sf(-t_stat[ok], df[ok])
    return t_stat, np.clip(p_long, 0, 1), np.clip(p_short, 0, 1)


def _trades(mask, sign, open_, close, start, end, bars, cost):
    if end - bars <= start:
        return _empty_metrics()
    idx = np.flatnonzero(mask[start:end - bars]) + start
    pnls = []
    rets = []
    nxt = start
    frac = cost.per_side_fraction()
    comm = cost.commission_per_unit
    tick = cost.min_tick
    for i in idx:
        if i < nxt:
            continue
        entry_i = i + 1
        exit_i = i + bars
        if entry_i >= end or exit_i >= end:
            break
        raw_e = float(open_[entry_i])
        raw_x = float(close[exit_i])
        if not math.isfinite(raw_e) or not math.isfinite(raw_x) or raw_e <= 0 or raw_x <= 0:
            continue
        entry = _fill(raw_e, buy=sign > 0, frac=frac, tick=tick)
        exit_ = _fill(raw_x, buy=sign < 0, frac=frac, tick=tick)
        if entry <= 0:
            continue
        pnl = (exit_ - entry) * sign - 2 * comm
        ret = (exit_ / entry - 1.0) * sign
        pnls.append(pnl)
        rets.append(ret)
        nxt = exit_i + 1
    return _summarize(pnls, rets)


def _fill(price, *, buy, frac, tick):
    price = price * (1 + frac) if buy else price * (1 - frac)
    if tick > 0:
        price = round(price / tick) * tick
    return price


def _summarize(pnls, rets) -> dict:
    if not pnls:
        return _empty_metrics()
    x = np.asarray(pnls, dtype=float)
    r = np.asarray(rets, dtype=float)
    wins = x[x > 0]
    losses = x[x < 0]
    pf = float(wins.sum() / -losses.sum()) if losses.size else math.inf
    equity = np.cumsum(x)
    peak = np.maximum.accumulate(equity)
    dd = float((peak - equity).max()) if equity.size else 0.0
    sharpe = 0.0
    if r.size > 1 and float(r.std(ddof=1)) > 0:
        sharpe = float(r.mean() / r.std(ddof=1) * math.sqrt(r.size))
    moments = sharpe_moments(r)
    return {
        "trades": int(x.size),
        "expectancy": float(x.mean()),
        "profit_factor": pf,
        "win_rate": float((x > 0).mean()),
        "max_drawdown": dd,
        "sharpe": sharpe,
        "sharpe_per_trade": moments["sharpe"],
        "skew": moments["skew"],
        "kurtosis": moments["kurtosis"],
    }


def _empty_metrics():
    return {"trades": 0, "expectancy": None, "profit_factor": None,
            "win_rate": None, "max_drawdown": None, "sharpe": 0.0,
            "sharpe_per_trade": 0.0, "skew": 0.0, "kurtosis": 3.0}


def _fold_sizes(n: int, bars: int) -> tuple[int, int]:
    return max(bars * 5, n // 5), max(bars * 2, n // 12)


def _fold_ranges(n: int, bars: int) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Every anchored walk-forward (train, test) fold of the first ``n`` bars.

    Training windows expand from bar 0. Test windows tile the sample after the
    first training window through ``n`` (a shorter last window is kept when it
    has at least ``2 * bars`` bars), separated from training by a ``bars``
    embargo. No fold is dropped.
    """
    if n < bars * 8:
        return []
    train_size, test_size = _fold_sizes(n, bars)
    try:
        return list(walk_forward_folds(
            n, train_size=train_size, test_size=test_size, embargo=bars,
            anchored=True, include_partial=True, min_test_size=bars * 2))
    except ValueError:
        return []


def _walk_forward_reselection(matrix, fwd, open_, close, n, bars, cost, *, alpha):
    """Anchored walk-forward that re-runs the selection in every fold.

    On each fold's training window every condition is screened long and short
    (Welch t-test), Benjamini-Hochberg is applied across all of them, and the
    strongest survivor is picked. That pick is then traded on the next test
    window and its net expectancy is the fold score. A fold whose training
    window yields no survivor is counted as a fold with no selection.
    """
    if n < bars * 8 or matrix.size == 0:
        return {"n_folds": 0, "n_reselections": 0, "n_selections_made": 0,
                "n_scored": 0, "positive_fraction": 0.0, "mean_oos_score": None,
                "covers_through": 0, "anchored": True, "folds": []}
    train_size, test_size = _fold_sizes(n, bars)
    k = matrix.shape[1]

    def select(train_range):
        start, end = train_range
        screen = _screen(matrix, fwd, start, end, bars)
        if screen is None:
            return None
        p = np.concatenate([screen["p_long"], screen["p_short"]])
        q = benjamini_hochberg_q(p)
        t_stat = np.concatenate([screen["t"], -screen["t"]])
        ok = np.isfinite(q) & (q <= alpha)
        if not ok.any():
            return None
        pick = int(np.flatnonzero(ok)[np.argmax(t_stat[ok])])
        return (pick % k, 1 if pick < k else -1)

    def evaluate(choice, test_range):
        col, sign = choice
        stats = _trades(matrix[:, col], sign, open_, close,
                        test_range[0], test_range[1], bars, cost)
        return stats["expectancy"] if stats["trades"] else None

    out = walk_forward_reselect(
        n, select=select, evaluate=evaluate, train_size=train_size,
        test_size=test_size, embargo=bars, anchored=True,
        include_partial=True, min_test_size=bars * 2)
    for fold in out["folds"]:
        if fold["selected"] is not None:
            col, sign = fold["selected"]
            fold["selected"] = {"column": int(col), "side": "long" if sign > 0 else "short"}
    return out


def _walk_forward_fraction(mask, open_, close, folds, bars, cost, sign=1) -> float:
    if not folds:
        return 0.0
    scored = 0
    positive = 0
    for start, end in folds:
        stats = _trades(mask, sign, open_, close, start, end, bars, cost)
        if not stats["trades"]:
            continue
        scored += 1
        if (stats["expectancy"] or 0) > 0:
            positive += 1
    if not scored:
        return 0.0
    return positive / scored


def _shuffled_passes(matrix, close, horizons, *, permutations, seed, alpha):
    if matrix.size == 0 or permutations <= 0:
        return {"permutations": 0, "mean_fdr_passes": None}
    rng = np.random.default_rng(seed)
    passes = []
    n = len(close)
    for horizon in horizons:
        if horizon["bars"] is None:
            continue
        bars = int(horizon["bars"])
        fwd = np.full(n, np.nan)
        if n > bars:
            base = close[: n - bars]
            nxt = close[bars:]
            good = (base > 0) & np.isfinite(base) & np.isfinite(nxt)
            out = np.full(n - bars, np.nan)
            np.divide(nxt, base, out=out, where=good)
            fwd[: n - bars] = out - 1.0
        fwd = _stride_returns(fwd, bars)
        split = chronological_split(n, purge=bars)
        start, end = split.train
        if end - bars <= start:
            continue
        idx = np.arange(start, end - bars)
        for _ in range(permutations):
            shuffled = fwd.copy()
            block = shuffled[idx].copy()
            rng.shuffle(block)
            shuffled[idx] = block
            screen = _screen(matrix, shuffled, start, end, bars)
            if screen is None:
                passes.append(0)
                continue
            p = np.concatenate([screen["p_long"], screen["p_short"]])
            q = benjamini_hochberg_q(p)
            passes.append(int(np.sum(np.isfinite(q) & (q <= alpha))))
    if not passes:
        return {"permutations": permutations, "mean_fdr_passes": None}
    return {
        "permutations": permutations,
        "mean_fdr_passes": float(np.mean(passes)),
        "note": (
            "Mean Benjamini-Hochberg passes after shuffling training labels. "
            "This is a null calibration of the search, not an extra set of strategies."
        ),
    }


def _skip(definition, side, horizon) -> dict:
    return {
        "hypothesis_key": f"{side}|{definition['expression']}|{horizon['label']}",
        "expression": definition["expression"],
        "side": side,
        "horizon": horizon["label"],
        "horizon_bars": None,
        "status": horizon["status"],
        "p_value": None,
        "train_t": None,
        "train_trades": 0,
        "train_expectancy": None,
        "validation_trades": 0,
        "validation_expectancy": None,
        "oos_trades": 0,
        "oos_expectancy": None,
        "oos_profit_factor": None,
        "oos_win_rate": None,
        "oos_max_drawdown": None,
        "holdout_trades": 0,
        "holdout_expectancy": None,
        "holdout_profit_factor": None,
        "holdout_win_rate": None,
        "holdout_max_drawdown": None,
        "walk_forward_fraction": None,
        "bh_reject": False,
        "q_value": None,
        "dsr": None,
        "selected": False,
        "n_trials": None,
        "reason": "",
    }


def _stride_returns(fwd: np.ndarray, bars: int) -> np.ndarray:
    if bars <= 1:
        return fwd
    out = np.full_like(fwd, np.nan)
    out[::bars] = fwd[::bars]
    return out


def _horizons(frame, minutes: float) -> list[dict]:
    rows = []
    for label, mins in _HORIZON_MINUTES:
        if minutes == minutes and minutes <= mins + 1e-9:
            bars = max(1, int(round(mins / minutes)))
            rows.append({"label": label, "bars": bars, "status": "tested"})
        else:
            rows.append({
                "label": label, "bars": None,
                "status": "untested_bar_coarser_than_horizon",
            })
    rows.append({"label": "1session", "bars": _session_bars(frame), "status": "tested"})
    return rows


def _session_bars(frame) -> int:
    ts = pd.to_datetime(frame["ts"], utc=True)
    days = ts.dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    counts = days.value_counts()
    if counts.empty:
        return 1
    return max(1, int(counts.median()))


def _catalog() -> list[tuple]:
    """Frozen (feature, op, thresholds, family) rows. Op is ge or le."""
    return [
        ("rel_volume", "ge", (1.1, 1.25, 1.5, 2.0, 2.5, 3.0), "volume_high"),
        ("rel_volume", "le", (0.5, 0.7, 0.9), "volume_low"),
        ("vwap_deviation", "ge", (0.0, 0.0005, 0.001, 0.002), "vwap_up"),
        ("vwap_deviation", "le", (0.0, -0.0005, -0.001, -0.002), "vwap_down"),
        ("momentum_5", "ge", (0.0, 0.0005, 0.001, 0.002), "mom5_up"),
        ("momentum_5", "le", (0.0, -0.0005, -0.001), "mom5_down"),
        ("momentum_20", "ge", (0.0, 0.002), "mom20_up"),
        ("momentum_20", "le", (0.0, -0.002), "mom20_down"),
        ("rsi_14", "le", (25, 30, 35, 40), "rsi_low"),
        ("rsi_14", "ge", (60, 65, 70, 75), "rsi_high"),
        ("close_location", "le", (0.2, 0.3, 0.4), "clv_low"),
        ("close_location", "ge", (0.6, 0.7, 0.8), "clv_high"),
        ("gap_pct", "ge", (0.002, 0.005), "gap_up"),
        ("gap_pct", "le", (-0.002, -0.005), "gap_down"),
        ("returns_1", "ge", (0.0, 0.001), "ret_up"),
        ("returns_1", "le", (0.0, -0.001), "ret_down"),
    ]


def _definition_count(catalog) -> int:
    atoms = []
    for _feature, _op, thresholds, family in catalog:
        for threshold in thresholds:
            atoms.append(family)
    # Specials that do not need a cross-market column. NQ atoms are extra when present.
    atoms.extend([
        "atr_contract", "atr_contract", "atr_contract", "atr_contract",
        "flag", "flag2", "flag3", "flag4", "flag5", "flag6", "flag7", "flag8",
        "tod", "tod2", "tod3", "break_high", "break_low", "stall", "thin_high",
    ])
    return _pairs(atoms)


def _pairs(families: list[str]) -> int:
    n = len(families)
    same = 0
    counts: dict[str, int] = {}
    for family in families:
        counts[family] = counts.get(family, 0) + 1
    for count in counts.values():
        same += count * (count - 1) // 2
    return n + (n * (n - 1) // 2 - same)


def _build_atoms(frame: pd.DataFrame) -> dict[str, tuple[str, np.ndarray]]:
    names = [
        "rel_volume", "vwap_deviation", "momentum_5", "momentum_20", "rsi_14",
        "close_location", "atr_14", "gap_pct", "returns_1", "regime_vol",
        "regime_trend", "prior_session_high", "prior_session_low", "minute_of_day",
        "qqq_liq_compression", "qqq_vol_spring", "qqq_failed_auction_up",
        "qqq_exhaustion_up", "qqq_trapped_or", "qqq_trend_gate", "qqq_nq_confirms",
        "qqq_rth",
    ]
    feats = compute_features(frame, names)
    atoms: dict[str, tuple[str, np.ndarray]] = {}
    for feature, op, thresholds, family in _catalog():
        series = _numeric(feats[feature])
        if series is None:
            continue
        for threshold in thresholds:
            if op == "ge":
                mask = np.isfinite(series) & (series >= threshold)
                label = f"{feature}>={_num(threshold)}"
            else:
                mask = np.isfinite(series) & (series <= threshold)
                label = f"{feature}<={_num(threshold)}"
            atoms[label] = (family, mask)
    _add_specials(atoms, frame, feats)
    return atoms


def _add_specials(atoms, frame, feats):
    atr = _numeric(feats["atr_14"])
    if atr is not None:
        med = pd.Series(atr).rolling(50).median().to_numpy()
        ratio = np.divide(atr, med, out=np.full_like(atr, np.nan), where=(med > 0) & np.isfinite(med))
        for n, label in ((0.2, "20pct"), (0.3, "30pct"), (0.4, "40pct"), (0.5, "50pct")):
            mask = np.isfinite(ratio) & (ratio <= 1 - n)
            atoms[f"atr_contraction_{label}"] = ("atr_contract", mask)
    rth = np.asarray(feats["qqq_rth"].fillna(0), dtype=bool)
    minute = _numeric(feats["minute_of_day"])
    if minute is not None:
        atoms["tod_open_30m"] = ("tod_open", rth & (minute >= 570) & (minute < 600))
        atoms["tod_midday"] = ("tod_mid", rth & (minute >= 690) & (minute < 780))
        atoms["tod_power_hour"] = ("tod_power", rth & (minute >= 900) & (minute < 960))
    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    high = _numeric(feats["prior_session_high"])
    low = _numeric(feats["prior_session_low"])
    if high is not None:
        atoms["break_prior_high"] = ("break_high", np.isfinite(high) & (close > high) & rth)
    if low is not None:
        atoms["break_prior_low"] = ("break_low", np.isfinite(low) & (close < low) & rth)
    rel = _numeric(feats["rel_volume"])
    mom = _numeric(feats["momentum_5"])
    clv = _numeric(feats["close_location"])
    if rel is not None and mom is not None and clv is not None:
        atoms["volume_up_price_stalled"] = (
            "stall",
            (rel >= 1.5) & (np.abs(mom) <= 0.0008) & (clv <= 0.55),
        )
    if rel is not None and high is not None:
        gap = np.divide(high - close, close, out=np.full_like(close, np.nan), where=close > 0)
        atoms["thin_volume_near_prior_high"] = (
            "thin_high",
            (rel <= 0.7) & np.isfinite(gap) & (gap >= 0) & (gap <= 0.0015),
        )
    for name, family, feature in (
        ("liq_compression", "flag_compression", "qqq_liq_compression"),
        ("vol_spring", "flag_spring", "qqq_vol_spring"),
        ("failed_auction_up", "flag_fail", "qqq_failed_auction_up"),
        ("exhaustion_up", "flag_exhaust", "qqq_exhaustion_up"),
        ("trapped_or", "flag_trapped", "qqq_trapped_or"),
        ("regime_vol_high", "flag_regvol", "regime_vol"),
        ("regime_trend_up", "flag_trend", "regime_trend"),
    ):
        series = _numeric(feats[feature])
        if series is None:
            continue
        atoms[name] = (family, np.isfinite(series) & (series == 1))
    gate = _numeric(feats["qqq_trend_gate"])
    if gate is not None:
        atoms["prior_daily_trend_gate"] = ("flag_gate", np.isfinite(gate) & (gate == 1))
    nq = _numeric(feats["qqq_nq_confirms"])
    if nq is not None and high is not None:
        atoms["nq_confirms"] = ("nq_up", np.isfinite(nq) & (nq == 1))
        broke = np.isfinite(high) & (close > high)
        atoms["qqq_breaks_high_nq_does_not_confirm"] = (
            "nq_deny", broke & np.isfinite(nq) & (nq == 0))


def _unavailable(frame) -> list[str]:
    missing = []
    if "nq_session_ret" not in frame.columns:
        missing.append("nq_session_ret")
    if "prior_above_ma200" not in frame.columns or "prior_rs20" not in frame.columns:
        missing.append("prior_daily_trend_gate")
    return missing


def _definitions(atoms: dict[str, tuple[str, np.ndarray]]) -> list[dict]:
    names = list(atoms)
    rows = []
    for name in names:
        _family, mask = atoms[name]
        rows.append({"expression": name, "mask": mask})
    for i, left in enumerate(names):
        fam_l, mask_l = atoms[left]
        for right in names[i + 1:]:
            fam_r, mask_r = atoms[right]
            if fam_l == fam_r:
                continue
            rows.append({"expression": f"{left} AND {right}", "mask": mask_l & mask_r})
    return rows


def _numeric(series: pd.Series) -> np.ndarray | None:
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    if np.isfinite(values).sum() < 10:
        return None
    return values


def _num(value) -> str:
    text = f"{float(value):.6g}"
    return text


def evaluate_saved(frame: pd.DataFrame, expression: str, side: str, horizon_bars: int,
                   cost: CostModel | None = None, after_ts: str | None = None) -> dict:
    """Re-score one stored condition on bars strictly after ``after_ts``.

    Features still see the earlier bars. Trades do not. That is the forward
    window, not a second look at the backtest.
    """
    cost = cost or EQUITY_DEFAULT
    atoms = _build_atoms(frame)
    if " AND " in expression:
        left, right = expression.split(" AND ", 1)
        if left not in atoms or right not in atoms:
            return {"trades": 0, "expectancy": None, "error": "condition inputs are not on this frame"}
        mask = atoms[left][1] & atoms[right][1]
    else:
        if expression not in atoms:
            return {"trades": 0, "expectancy": None, "error": "condition inputs are not on this frame"}
        mask = atoms[expression][1]
    sign = 1 if side == "long" else -1
    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    open_ = pd.to_numeric(frame["open"], errors="coerce").to_numpy(dtype=float)
    start = 0
    if after_ts:
        stamps = frame["ts"].astype(str).to_numpy()
        later = np.flatnonzero(stamps > after_ts)
        start = int(later[0]) if later.size else len(frame)
    stats = _trades(mask, sign, open_, close, start, len(frame), int(horizon_bars), cost)
    from pal.quantum.data_foundation import cash_sessions
    sliver = frame.iloc[start:]
    stats["cash_sessions"] = cash_sessions(sliver) if len(sliver) else 0
    return stats
