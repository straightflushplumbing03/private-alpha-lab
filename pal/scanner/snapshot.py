"""Per-symbol measurements used by the scanner checks.

Feature values that already exist in :mod:`pal.features` are read from that
library. Measurements the library does not define (session-level relative
volume, a fixed opening-range window, prior-day high, moving averages) are
computed here from the same bars, causally, using only rows at or before
``as_of``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pal.data.base import REQUIRED_COLUMNS
from pal.features import compute as compute_features
from pal.scanner.config import ScannerConfig
from pal.scanner.session import (
    AFTERHOURS_CLOSE,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    annotate,
    parse_timestamp,
)

# Read from the feature library rather than re-derived.
_FEATURE_NAMES = (
    "vwap_deviation",
    "vwap_reclaim",
    "vwap_rejection",
    "rel_volume",
    "float_proxy",
    "premarket_volume",
)

_QUOTE_BID = ("bid", "bid_price")
_QUOTE_ASK = ("ask", "ask_price")


@dataclass
class SymbolSnapshot:
    """Facts about one symbol as of the scan. Checks do not re-read bars."""

    symbol: str
    dataset_id: int | None = None
    dataset_name: str | None = None
    source: str | None = None
    as_of: str | None = None
    last_ts: str | None = None
    trade_date: str | None = None
    phase: str | None = None
    bar_count: int = 0
    bar_minutes: float | None = None
    price: float | None = None
    last_high: float | None = None
    bar_age_minutes: float | None = None

    premarket_volume: float | None = None
    premarket_volume_source: str = "missing"

    session_volume: float | None = None
    baseline_volume: float | None = None
    baseline_sessions: int = 0
    rel_volume: float | None = None
    rel_volume_basis: str = ""
    bar_rel_volume: float | None = None
    trailing_rel_volume: float | None = None

    change_pct: float | None = None
    prior_close: float | None = None
    prior_close_date: str | None = None

    float_shares: float | None = None
    float_source: str = ""

    bid: float | None = None
    ask: float | None = None
    spread_abs: float | None = None
    spread_pct: float | None = None
    spread_source: str = "missing"

    vwap: float | None = None
    vwap_deviation: float | None = None
    vwap_reclaim_bars_since: int | None = None
    vwap_rejection_bars_since: int | None = None
    feature_vwap_reclaim: int | None = None
    feature_vwap_rejection: int | None = None

    ma_kind: str = "ema"
    ma_values: dict[str, float] = field(default_factory=dict)
    ma_ready: bool = False
    ma_detail: str | None = None

    prior_day_high: float | None = None
    prior_day_date: str | None = None
    session_high: float | None = None

    orb_state: str = "missing"  # ready | pending | missing
    orb_high: float | None = None
    orb_low: float | None = None
    orb_hold_up: bool | None = None
    orb_hold_down: bool | None = None
    orb_ever_up: bool | None = None
    orb_ever_down: bool | None = None
    orb_detail: str | None = None

    holiday: bool = False
    weekend: bool = False
    warnings: list[str] = field(default_factory=list)
    data_error: str | None = None

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "dataset_id": self.dataset_id,
            "dataset_name": self.dataset_name,
            "source": self.source,
            "as_of": self.as_of,
            "last_ts": self.last_ts,
            "trade_date": self.trade_date,
            "phase": self.phase,
            "bar_count": self.bar_count,
            "bar_minutes": self.bar_minutes,
            "price": self.price,
            "last_high": self.last_high,
            "bar_age_minutes": self.bar_age_minutes,
            "premarket_volume": self.premarket_volume,
            "premarket_volume_source": self.premarket_volume_source,
            "session_volume": self.session_volume,
            "baseline_volume": self.baseline_volume,
            "baseline_sessions": self.baseline_sessions,
            "rel_volume": self.rel_volume,
            "rel_volume_basis": self.rel_volume_basis,
            "bar_rel_volume": self.bar_rel_volume,
            "trailing_rel_volume": self.trailing_rel_volume,
            "change_pct": self.change_pct,
            "prior_close": self.prior_close,
            "prior_close_date": self.prior_close_date,
            "float_shares": self.float_shares,
            "float_source": self.float_source,
            "bid": self.bid,
            "ask": self.ask,
            "spread_abs": self.spread_abs,
            "spread_pct": self.spread_pct,
            "spread_source": self.spread_source,
            "vwap": self.vwap,
            "vwap_deviation": self.vwap_deviation,
            "vwap_reclaim_bars_since": self.vwap_reclaim_bars_since,
            "vwap_rejection_bars_since": self.vwap_rejection_bars_since,
            "feature_vwap_reclaim": self.feature_vwap_reclaim,
            "feature_vwap_rejection": self.feature_vwap_rejection,
            "ma_kind": self.ma_kind,
            "ma_values": dict(self.ma_values),
            "ma_ready": self.ma_ready,
            "ma_detail": self.ma_detail,
            "prior_day_high": self.prior_day_high,
            "prior_day_date": self.prior_day_date,
            "session_high": self.session_high,
            "orb_state": self.orb_state,
            "orb_high": self.orb_high,
            "orb_low": self.orb_low,
            "orb_hold_up": self.orb_hold_up,
            "orb_hold_down": self.orb_hold_down,
            "orb_ever_up": self.orb_ever_up,
            "orb_ever_down": self.orb_ever_down,
            "orb_detail": self.orb_detail,
            "holiday": self.holiday,
            "weekend": self.weekend,
            "warnings": list(self.warnings),
            "data_error": self.data_error,
        }


def build_snapshot(symbol: str, frame: pd.DataFrame | None, config: ScannerConfig, *,
                   as_of: pd.Timestamp | None = None,
                   dataset_id: int | None = None,
                   dataset_name: str | None = None,
                   source: str | None = None) -> SymbolSnapshot:
    """Measure ``symbol`` on ``frame`` using only bars at or before ``as_of``."""
    snap = SymbolSnapshot(
        symbol=symbol.upper(),
        dataset_id=dataset_id,
        dataset_name=dataset_name,
        source=source,
        as_of=None if as_of is None else _iso(as_of),
    )
    if source == "synthetic":
        snap.warnings.append(
            "dataset is synthetic; the scan is a platform test, not a market result"
        )
    if frame is None or len(frame) == 0:
        snap.data_error = f"no bars stored for {snap.symbol}"
        return snap
    missing = [col for col in REQUIRED_COLUMNS if col not in frame.columns]
    if missing:
        snap.data_error = f"{snap.symbol} bars are missing columns: {missing}"
        return snap

    work = _prepare(frame, as_of)
    if work is None:
        snap.data_error = f"no bars for {snap.symbol} at or before the as-of time"
        return snap
    snap.bar_count = int(len(work))
    snap.warnings.extend(work.attrs.get("scan_warnings", []))

    ann = annotate(work)
    last = ann.iloc[-1]
    if pd.isna(last["ts_utc"]):
        snap.data_error = f"{snap.symbol} has no parseable timestamps"
        return snap
    snap.last_ts = _iso(last["ts_utc"])
    snap.trade_date = None if pd.isna(last["trade_date"]) else str(last["trade_date"])
    snap.phase = str(last["phase"])
    snap.price = _finite(last["close"])
    snap.last_high = _finite(last["high"])
    snap.holiday = bool(last["is_holiday"])
    snap.weekend = bool(last["is_weekend"])
    if snap.holiday:
        snap.warnings.append(f"{snap.trade_date} is a US market holiday")
    if snap.weekend:
        snap.warnings.append(f"{snap.trade_date} falls on a weekend")
    if as_of is not None:
        snap.bar_age_minutes = (as_of - last["ts_utc"]).total_seconds() / 60.0
    else:
        snap.bar_age_minutes = 0.0
    snap.bar_minutes = _bar_minutes(ann)

    feats = compute_features(work, list(_FEATURE_NAMES))
    _apply_float(snap, feats)
    _apply_premarket(snap, ann)
    _apply_rel_volume(snap, ann, feats, config)
    _apply_momentum(snap, ann)
    _apply_spread(snap, ann)
    _apply_vwap(snap, ann, feats)
    _apply_moving_average(snap, ann, config)
    _apply_prior_day_high(snap, ann, config)
    _apply_opening_range(snap, ann, config)
    return snap


def _prepare(frame: pd.DataFrame, as_of: pd.Timestamp | None) -> pd.DataFrame | None:
    work = frame.copy()
    warnings: list[str] = []
    work["_ord"] = pd.to_datetime(work["ts"], utc=True, errors="coerce")
    n_before = len(work)
    work = work.dropna(subset=["_ord"])
    if len(work) < n_before:
        warnings.append(f"dropped {n_before - len(work)} rows with unparseable timestamps")
    if as_of is not None:
        work = work.loc[work["_ord"] <= as_of]
    if work.empty:
        return None
    work = work.sort_values("_ord")
    dupes = int(work["_ord"].duplicated().sum())
    if dupes:
        warnings.append(f"dropped {dupes} duplicate timestamps (kept the last row)")
        work = work.drop_duplicates("_ord", keep="last")
    for col in ("open", "high", "low", "close", "volume"):
        work[col] = pd.to_numeric(work[col], errors="coerce")
    for col in ("float", "premarket_volume", "bid", "ask", "bid_price", "ask_price",
                "spread", "spread_pct"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")
    if work["volume"].lt(0).any():
        warnings.append("frame contains negative volume")
    work["ts"] = work["_ord"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    work = work.drop(columns=["_ord"]).reset_index(drop=True)
    work.attrs["scan_warnings"] = warnings
    return work


def _apply_float(snap: SymbolSnapshot, feats: pd.DataFrame) -> None:
    # float_proxy is the column when present and NaN otherwise.
    series = pd.to_numeric(feats["float_proxy"], errors="coerce").dropna()
    if not series.empty:
        snap.float_shares = float(series.iloc[-1])


def _apply_premarket(snap: SymbolSnapshot, ann: pd.DataFrame) -> None:
    today = ann.loc[ann["trade_date"] == snap.trade_date]
    premarket = today.loc[today["phase"] == "premarket"]
    if len(premarket):
        total = float(premarket["volume"].fillna(0).sum())
        if total <= 0:
            # Yahoo reports volume 0 on every extended-hours bar. A premarket
            # with prices but zero volume is "not reported", not "no shares".
            snap.premarket_volume = None
            snap.premarket_volume_source = "unavailable"
            snap.warnings.append(
                f"{len(premarket)} premarket bar(s) all report volume 0; the "
                "source does not report premarket volume, so it is unavailable"
            )
            return
        snap.premarket_volume = total
        snap.premarket_volume_source = "bars"
        return
    if "premarket_volume" not in today.columns:
        snap.premarket_volume_source = "missing"
        return
    values = pd.to_numeric(today["premarket_volume"], errors="coerce").dropna()
    if values.empty:
        snap.premarket_volume_source = "missing"
        return
    # A single repeated number is a daily annotation (the same total stamped
    # on every bar). Distinct numbers are per-bar contributions and sum.
    # An all-zero column with no premarket bars is how the Yahoo adapter
    # records "premarket was not requested"; that is missing, not a print of 0.
    if values.round(6).nunique() == 1:
        value = float(values.iloc[-1])
        if value == 0:
            snap.premarket_volume_source = "missing"
            snap.warnings.append(
                "premarket_volume column is 0 and the frame has no premarket "
                "bars; treated as not supplied"
            )
            return
        snap.premarket_volume = value
    else:
        snap.premarket_volume = float(values.clip(lower=0).sum())
    snap.premarket_volume_source = "column"


def _apply_rel_volume(snap: SymbolSnapshot, ann: pd.DataFrame, feats: pd.DataFrame,
                      config: ScannerConfig) -> None:
    spec = config.rel_volume
    bar_rel = pd.to_numeric(feats["rel_volume"], errors="coerce")
    snap.bar_rel_volume = _finite(bar_rel.iloc[-1]) if len(bar_rel) else None
    window = int(spec.trailing_window)
    trailing = ann["volume"] / ann["volume"].rolling(window).mean().replace(0, np.nan)
    snap.trailing_rel_volume = _finite(trailing.iloc[-1]) if len(trailing) else None

    today = ann.loc[ann["trade_date"] == snap.trade_date]
    phases = _numerator_phases(spec.numerator)
    snap.session_volume = float(today.loc[today["phase"].isin(phases), "volume"].fillna(0).sum())
    prior = _prior_session_volumes(ann, snap.trade_date, spec.denominator, spec.lookback_sessions)
    snap.baseline_sessions = len(prior)
    if spec.baseline == "trailing_bars":
        snap.rel_volume = snap.trailing_rel_volume
        if snap.rel_volume is None:
            snap.rel_volume_basis = (
                f"trailing {window}-bar relative volume needs {window} bars"
            )
        else:
            snap.rel_volume_basis = (
                f"trailing {window}-bar mean, current bar included "
                "(pal.features.rel_volume when the window is 20)"
            )
        return
    if len(prior) < spec.min_baseline_sessions:
        snap.rel_volume_basis = (
            f"prior regular-session average needs {spec.min_baseline_sessions} "
            f"sessions, found {len(prior)}"
        )
        return
    baseline = float(np.mean(prior))
    snap.baseline_volume = baseline
    if baseline <= 0:
        snap.rel_volume_basis = "prior-session baseline volume is zero"
        return
    snap.rel_volume = snap.session_volume / baseline
    denom = ("regular-session" if spec.denominator == "prior_regular"
             else "extended-session")
    numer = ("premarket+regular" if spec.numerator == "extended_to_date"
             else "regular")
    snap.rel_volume_basis = (
        f"{numer} volume to date / mean {denom} volume of the prior "
        f"{len(prior)} session(s) (lookback {spec.lookback_sessions}, "
        "scan session excluded, not time-of-day adjusted)"
    )
    if len(prior) < spec.lookback_sessions:
        snap.warnings.append(
            f"relative-volume baseline uses {len(prior)} prior session(s), "
            f"fewer than the requested {spec.lookback_sessions}"
        )


def _numerator_phases(name: str) -> set[str]:
    if name == "regular_to_date":
        return {"regular"}
    return {"premarket", "regular"}


def _prior_session_volumes(ann: pd.DataFrame, trade_date: str | None,
                           denominator: str, lookback: int) -> list[float]:
    if trade_date is None:
        return []
    phases = ({"regular"} if denominator == "prior_regular"
              else {"premarket", "regular"})
    dates = sorted({d for d in ann["trade_date"].dropna().unique() if d < trade_date})
    volumes: list[float] = []
    for day in reversed(dates):
        chunk = ann.loc[ann["trade_date"] == day]
        volume = float(chunk.loc[chunk["phase"].isin(phases), "volume"].fillna(0).sum())
        if volume > 0:
            volumes.append(volume)
        if len(volumes) >= lookback:
            break
    return volumes


def _apply_momentum(snap: SymbolSnapshot, ann: pd.DataFrame) -> None:
    prior, when = _prior_regular_close(ann, snap.trade_date)
    snap.prior_close = prior
    snap.prior_close_date = when
    if prior is None or prior == 0 or snap.price is None:
        return
    snap.change_pct = round((snap.price / prior - 1.0) * 100.0, 6)


def _prior_regular_close(ann: pd.DataFrame, trade_date: str | None
                         ) -> tuple[float | None, str | None]:
    if trade_date is None:
        return None, None
    # Official close only: the last regular-session bar of the most recent
    # prior date that HAS regular-session bars. Extended-hours bars (e.g. a
    # Yahoo 19:00 ET bar stamped 00:00 UTC on the next calendar day) are
    # never used as the prior close.
    prior = ann.loc[(ann["trade_date"] < trade_date) & (ann["phase"] == "regular")]
    if prior.empty:
        return None, None
    day = sorted(prior["trade_date"].dropna().unique())[-1]
    regular = prior.loc[prior["trade_date"] == day]
    # Prefer the official daily close (closing auction) when the caller
    # supplies it; the last 1-minute bar can differ from the auction print.
    if "official_close" in regular.columns:
        official = pd.to_numeric(regular["official_close"], errors="coerce").dropna()
        if not official.empty and _finite(official.iloc[-1]):
            return _finite(official.iloc[-1]), str(day)
    close = _finite(regular.iloc[-1]["close"])
    return close, str(day)


def _apply_spread(snap: SymbolSnapshot, ann: pd.DataFrame) -> None:
    row = ann.iloc[-1]
    bid = _first_finite(row, _QUOTE_BID)
    ask = _first_finite(row, _QUOTE_ASK)
    if bid is not None or ask is not None:
        if bid is None or ask is None or bid <= 0 or ask < bid:
            snap.spread_source = "invalid"
            snap.warnings.append("bid/ask on the last bar is missing or crossed")
            return
        mid = (bid + ask) / 2.0
        snap.bid = bid
        snap.ask = ask
        snap.spread_abs = ask - bid
        snap.spread_pct = (snap.spread_abs / mid) if mid else None
        snap.spread_source = "bid_ask"
        return
    spread = _finite(row["spread"]) if "spread" in ann.columns else None
    if spread is None:
        snap.spread_source = "missing"
        return
    if spread < 0:
        snap.spread_source = "invalid"
        snap.warnings.append("spread on the last bar is negative")
        return
    snap.spread_abs = spread
    if "spread_pct" in ann.columns:
        snap.spread_pct = _finite(row["spread_pct"])
    elif snap.price not in (None, 0):
        snap.spread_pct = spread / snap.price
    snap.spread_source = "spread"


def _apply_vwap(snap: SymbolSnapshot, ann: pd.DataFrame, feats: pd.DataFrame) -> None:
    dev = pd.to_numeric(feats["vwap_deviation"], errors="coerce")
    snap.vwap_deviation = _finite(dev.iloc[-1]) if len(dev) else None
    if snap.vwap_deviation is not None and snap.price is not None and snap.vwap_deviation != -1:
        snap.vwap = snap.price / (1.0 + snap.vwap_deviation)
    raw_reclaim = pd.to_numeric(feats["vwap_reclaim"], errors="coerce").fillna(0).astype(int)
    raw_reject = pd.to_numeric(feats["vwap_rejection"], errors="coerce").fillna(0).astype(int)
    snap.feature_vwap_reclaim = int(raw_reclaim.iloc[-1]) if len(raw_reclaim) else None
    snap.feature_vwap_rejection = int(raw_reject.iloc[-1]) if len(raw_reject) else None
    # The feature groups VWAP by UTC date and shifts across the whole frame,
    # so the first bar of a UTC day can print a cross against yesterday's
    # deviation. Those seam flags are not a reclaim or a rejection.
    feature_day = ann["ts_utc"].dt.strftime("%Y-%m-%d")
    same_day = feature_day.eq(feature_day.shift(1))
    on_scan_date = ann["trade_date"].eq(snap.trade_date)
    snap.vwap_reclaim_bars_since = _bars_since((raw_reclaim == 1) & same_day & on_scan_date)
    snap.vwap_rejection_bars_since = _bars_since((raw_reject == 1) & same_day & on_scan_date)


def _apply_moving_average(snap: SymbolSnapshot, ann: pd.DataFrame,
                          config: ScannerConfig) -> None:
    spec = config.moving_average
    snap.ma_kind = spec.kind
    close = pd.to_numeric(ann["close"], errors="coerce")
    periods = tuple(sorted(int(p) for p in spec.periods))
    values: dict[str, float] = {}
    missing: list[str] = []
    for period in periods:
        label = f"{spec.kind}_{period}"
        if int(close.notna().sum()) < period:
            missing.append(f"{label} needs {period} closes, have {int(close.notna().sum())}")
            continue
        average = _average(close, spec.kind, period)
        value = _finite(average.iloc[-1])
        if value is None:
            missing.append(f"{label} is not defined on the last bar")
            continue
        values[label] = value
    snap.ma_values = values
    snap.ma_ready = not missing and bool(values)
    snap.ma_detail = "; ".join(missing) if missing else None


def _average(close: pd.Series, kind: str, period: int) -> pd.Series:
    if kind == "sma":
        return close.rolling(period).mean()
    return close.ewm(span=period, adjust=False).mean()


def _apply_prior_day_high(snap: SymbolSnapshot, ann: pd.DataFrame,
                          config: ScannerConfig) -> None:
    if snap.trade_date is None:
        return
    dates = sorted({d for d in ann["trade_date"].dropna().unique() if d < snap.trade_date})
    if not dates:
        return
    day = dates[-1]
    chunk = ann.loc[ann["trade_date"] == day]
    # The reference high is the prior regular session. Extended hours join
    # that reference only when asked. The scan day's high always includes
    # premarket, so a break before the open is visible.
    if config.previous_day_high.include_extended:
        prior_phases = {"premarket", "regular", "afterhours"}
        today_phases = prior_phases
    else:
        prior_phases = {"regular"}
        today_phases = {"premarket", "regular"}
    use = chunk.loc[chunk["phase"].isin(prior_phases)]
    today = ann.loc[ann["trade_date"] == snap.trade_date]
    today_highs = today.loc[today["phase"].isin(today_phases), "high"]
    if len(today_highs):
        snap.session_high = _finite(pd.to_numeric(today_highs, errors="coerce").max())
    if use.empty:
        snap.prior_day_date = str(day)
        return
    high = pd.to_numeric(use["high"], errors="coerce").max()
    snap.prior_day_high = _finite(high)
    snap.prior_day_date = str(day)


def _apply_opening_range(snap: SymbolSnapshot, ann: pd.DataFrame,
                         config: ScannerConfig) -> None:
    window = int(config.opening_range.window_minutes)
    today = ann.loc[ann["trade_date"] == snap.trade_date]
    if today.empty:
        snap.orb_state = "missing"
        snap.orb_detail = "no bars on the scan trade date"
        return
    if bool(today["is_daily"].all()):
        snap.orb_state = "missing"
        snap.orb_detail = "opening range needs intraday bars; the scan date is daily"
        return
    spacing = _bar_minutes(today)
    if spacing is not None and spacing > window:
        snap.orb_state = "missing"
        snap.orb_detail = (
            f"bar spacing ({spacing:g}m) is coarser than the "
            f"{window}m opening range"
        )
        return
    window_end = REGULAR_OPEN + window
    regular = today.loc[today["phase"] == "regular"]
    inside = regular.loc[
        (regular["minute_et"] >= REGULAR_OPEN) & (regular["minute_et"] < window_end)
    ]
    after = today.loc[
        ((today["phase"] == "regular") & (today["minute_et"] >= window_end))
        | (today["phase"] == "afterhours")
    ]
    last_minute = int(today.iloc[-1]["minute_et"])
    last_phase = str(today.iloc[-1]["phase"])
    elapsed = last_phase in {"afterhours", "closed"} or (
        last_phase == "regular" and last_minute >= window_end
    ) or len(after) > 0
    # A window that runs past the cash close can only elapse in after-hours.
    if window_end >= REGULAR_CLOSE and last_phase != "afterhours" and not (
        last_phase == "closed" and last_minute >= AFTERHOURS_CLOSE
    ):
        if last_phase == "regular":
            elapsed = False
    if inside.empty:
        snap.orb_state = "missing" if elapsed else "pending"
        snap.orb_detail = (
            "no bars inside the opening range"
            if elapsed else
            f"{window}m opening range is not complete"
        )
        return
    orb_high = float(pd.to_numeric(inside["high"], errors="coerce").max())
    orb_low = float(pd.to_numeric(inside["low"], errors="coerce").min())
    snap.orb_high = orb_high
    snap.orb_low = orb_low
    if not elapsed:
        snap.orb_state = "pending"
        snap.orb_detail = (
            f"{window}m opening range is still forming "
            f"(high {orb_high:.4f}, low {orb_low:.4f})"
        )
        return
    snap.orb_state = "ready"
    if after.empty:
        # The window has elapsed but every later bar was filtered out. The
        # latest close is then still the last bar of the range itself.
        later = inside.iloc[-1:]
    else:
        later = after
    closes = pd.to_numeric(later["close"], errors="coerce")
    last_close = snap.price
    snap.orb_ever_up = bool((closes > orb_high).any())
    snap.orb_ever_down = bool((closes < orb_low).any())
    snap.orb_hold_up = None if last_close is None else bool(last_close > orb_high)
    snap.orb_hold_down = None if last_close is None else bool(last_close < orb_low)
    snap.orb_detail = (
        f"{window}m opening range high {orb_high:.4f} low {orb_low:.4f}"
    )


def _bar_minutes(ann: pd.DataFrame) -> float | None:
    deltas = ann["ts_utc"].diff().dt.total_seconds() / 60.0
    positive = deltas[deltas > 0.5]
    if positive.empty:
        return None
    return float(positive.min())


def _bars_since(mask: pd.Series) -> int | None:
    hits = mask.fillna(False).to_numpy(dtype=bool).nonzero()[0]
    if len(hits) == 0:
        return None
    return int(len(mask) - 1 - hits[-1])


def _first_finite(row: pd.Series, names: tuple[str, ...]) -> float | None:
    for name in names:
        if name in row.index:
            value = _finite(row[name])
            if value is not None:
                return value
    return None


def _finite(value) -> float | None:
    try:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _iso(ts: pd.Timestamp) -> str:
    stamp = parse_timestamp(ts) if not isinstance(ts, pd.Timestamp) else ts
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    else:
        stamp = stamp.tz_convert("UTC")
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
