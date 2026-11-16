"""Monthly sector and fund rotation.

Signal at the prior close, fill at the rebalance day's open, exit at the next
rebalance open (or the last close if the sample ends). The SPY 200-session
cash filter uses only closes through the prior session. Lookback and the
cash-filter window are arguments so tests can use a short sample; the
registered program passes 63 and 200.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pal.backtest.costs import CostModel, apply_fill


def _panel(frames: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    closes = {}
    opens = {}
    for symbol, frame in frames.items():
        ts = pd.to_datetime(frame["ts"], utc=True)
        day = ts.dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
        tmp = pd.DataFrame({
            "day": day.to_numpy(),
            "open": pd.to_numeric(frame["open"], errors="coerce").to_numpy(),
            "close": pd.to_numeric(frame["close"], errors="coerce").to_numpy(),
        }).dropna()
        daily = tmp.groupby("day", sort=True).agg({"open": "first", "close": "last"})
        closes[symbol] = daily["close"]
        opens[symbol] = daily["open"]
    close_df = pd.DataFrame(closes).sort_index()
    open_df = pd.DataFrame(opens).sort_index().reindex(close_df.index)
    return close_df, open_df, list(close_df.index)


def run_rotation(frames: dict[str, pd.DataFrame], *, lookback: int = 63, top_n: int = 1,
                 cash_filter: bool = True, ma_window: int = 200, benchmark: str = "SPY",
                 notional: float = 10_000.0, cost: CostModel) -> list[dict]:
    close_df, open_df, dates = _panel(frames)
    if len(dates) < lookback + 2:
        return []
    rebalance_at = []
    for i in range(1, len(dates)):
        if dates[i][:7] != dates[i - 1][:7]:
            rebalance_at.append(i)
    trades = []
    for k, i in enumerate(rebalance_at):
        prev = i - 1
        if prev < max(lookback, ma_window if cash_filter else lookback):
            continue
        history = close_df.iloc[prev - lookback:prev + 1]
        moms = {}
        for symbol in close_df.columns:
            start = history[symbol].iloc[0]
            end = history[symbol].iloc[-1]
            if np.isfinite(start) and np.isfinite(end) and start > 0:
                moms[symbol] = end / start - 1.0
        if cash_filter:
            if benchmark not in close_df.columns:
                continue
            spy = close_df[benchmark].iloc[prev - ma_window + 1:prev + 1]
            if spy.notna().sum() < ma_window:
                continue
            if float(close_df[benchmark].iloc[prev]) < float(spy.mean()):
                continue
        ranked = sorted(moms, key=moms.get, reverse=True)[:top_n]
        if not ranked:
            continue
        exit_i = rebalance_at[k + 1] if k + 1 < len(rebalance_at) else len(dates) - 1
        use_close = k + 1 >= len(rebalance_at)
        weight = 1.0 / len(ranked)
        for symbol in ranked:
            entry_raw = open_df[symbol].iloc[i]
            exit_raw = close_df[symbol].iloc[exit_i] if use_close else open_df[symbol].iloc[exit_i]
            if not np.isfinite(entry_raw) or not np.isfinite(exit_raw) or entry_raw <= 0 or exit_raw <= 0:
                continue
            entry = apply_fill(float(entry_raw), 1, +1, cost)
            exit_ = apply_fill(float(exit_raw), 1, -1, cost)
            shares = (notional * weight) / entry
            gross = (exit_ - entry) * shares
            commission = cost.commission_per_unit * shares * 2
            net = gross - commission
            trades.append({
                "index": i,
                "date": dates[i],
                "exit_date": dates[exit_i],
                "symbol": symbol,
                "entry_price": entry,
                "exit_price": exit_,
                "shares": shares,
                "net_pnl": net,
                "return_pct": exit_ / entry - 1.0,
                "notional": notional * weight,
            })
    return trades
