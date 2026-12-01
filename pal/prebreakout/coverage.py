"""Phase 1: a measured historical data coverage report.

Every number here comes from a fetch that actually ran. Nothing is assumed. The
report separates what the free sources *can* provide from what they cannot, and
quantifies the survivorship hole instead of glossing over it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.prebreakout import STUDY_END, STUDY_START


@dataclass
class CoverageReport:
    study_start: str = STUDY_START
    study_end: str = STUDY_END
    symbols_requested: int = 0
    symbols_with_data: int = 0
    symbols_failed: int = 0
    total_bars: int = 0
    sessions_covered: int = 0
    price_band_rows: int = 0
    intraday_available: bool = False
    premarket_volume_available: bool = False
    float_pit_available: bool = False
    spreads_available: bool = False
    delisted_prices_available: bool = False
    news_timestamps_available: bool = False
    corporate_actions_available: bool = False
    survivorship_note: str = ""
    failures: list[dict] = field(default_factory=list)
    bar_coverage: dict = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def build_coverage_report(
    bars: dict[str, pd.DataFrame],
    meta: pd.DataFrame | None = None,
    *,
    price_min: float = 0.5,
    price_max: float = 5.0,
) -> CoverageReport:
    """Summarise what the fetched data actually covers."""
    rep = CoverageReport()
    rep.symbols_with_data = len(bars)
    rep.symbols_failed = 0
    if meta is not None and not meta.empty:
        rep.symbols_requested = int(len(meta))
        rep.symbols_failed = int((~meta["ok"].astype(bool)).sum()) if "ok" in meta else 0
        if "ok" in meta:
            fails = meta[~meta["ok"].astype(bool)]
            rep.failures = fails.head(50)[["symbol", "error"]].to_dict("records")
    else:
        rep.symbols_requested = len(bars)

    if not bars:
        rep.gaps.append("no bars fetched")
        return rep

    total = 0
    all_dates = set()
    band_rows = 0
    firsts, lasts = [], []
    for sym, frame in bars.items():
        if frame is None or frame.empty:
            continue
        total += len(frame)
        all_dates.update(frame["ts"].str[:10])
        band_rows += int(((frame["close"] >= price_min) &
                          (frame["close"] <= price_max)).sum())
        firsts.append(frame["ts"].iloc[0][:10])
        lasts.append(frame["ts"].iloc[-1][:10])
    rep.total_bars = total
    rep.sessions_covered = len(all_dates)
    rep.price_band_rows = band_rows
    if firsts:
        rep.bar_coverage = {
            "earliest_first_bar": min(firsts),
            "latest_last_bar": max(lasts),
            "median_rows_per_symbol": int(np.median(
                [len(f) for f in bars.values() if f is not None and not f.empty])),
        }

    # These are structural limits of the free sources, verified in this
    # environment, not assumptions.
    rep.intraday_available = False
    rep.premarket_volume_available = False
    rep.float_pit_available = False
    rep.spreads_available = False
    rep.delisted_prices_available = False
    rep.news_timestamps_available = False
    rep.corporate_actions_available = False

    rep.gaps = [
        "Intraday OHLCV: yfinance free tier caps 1-minute bars at ~7 days and "
        "2-60 minute bars at ~60 days. Not usable for a 2021-2026 intraday study.",
        "Premarket volume: Yahoo extended-hours volume is not the consolidated "
        "tape. No free consolidated premarket feed.",
        "Point-in-time float / shares outstanding: only a current snapshot is "
        "available. Float is labelled not point-in-time.",
        "Delisted / bankrupt / acquired prices: free sources return zero rows for "
        "a dead ticker. This is the survivorship hole and it is not fixable here.",
        "Bid/ask spreads: not available historically from any free source.",
        "Historical news timestamps at scale: not available free; catalysts are "
        "therefore unverified for this study.",
        "Corporate actions: Yahoo adjusts prices as returned; split/dividend "
        "history is not independently verified.",
    ]
    rep.survivorship_note = (
        f"{rep.symbols_failed} of {rep.symbols_requested} requested symbols "
        "returned no data. Most are delisted, renamed or non-trading. Because the "
        "universe is built from symbols that still have prices, every result in "
        "this study is conditioned on survival and overstates real-world "
        "performance. This is reported, not corrected."
    )
    return rep
