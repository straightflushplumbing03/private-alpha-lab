"""Timestamp and cross-market alignment checks.

A discovery search refuses a frame that is unsorted, has duplicate timestamps,
or is joined to a future print of another symbol. Gaps are reported. They are
not repaired. Overnight closes are gaps, not missing-bar errors.
"""
from __future__ import annotations

import pandas as pd

SOURCE_LIMITS = (
    "Yahoo 1-minute bars cover about 7 days, 2/5/15/30-minute bars about 60 days, "
    "and 1-hour bars about 730 days. Daily bars are multi-year. "
    "Alpaca, when a key is present, is the free IEX feed only and is not the "
    "consolidated tape. NQ and MNQ from Yahoo are a continuous front month; "
    "rolls are not stitched. Level 2 depth was not purchased. "
    "Historical option chains are not available from these free sources."
)


def _utc(series) -> pd.Series:
    return pd.to_datetime(series, utc=True, errors="coerce")


def median_bar_minutes(frame: pd.DataFrame) -> float:
    ts = _utc(frame["ts"])
    delta = ts.sort_values().diff().dt.total_seconds() / 60.0
    delta = delta[delta > 0]
    if delta.empty:
        return float("nan")
    return float(delta.median())


def cash_sessions(frame: pd.DataFrame) -> int:
    ts = _utc(frame["ts"]).dropna()
    if ts.empty:
        return 0
    days = ts.dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    return int(days.nunique())


def inspect_frame(frame: pd.DataFrame, other: pd.DataFrame | None = None, *,
                  symbol: str = "", other_symbol: str = "",
                  interval: str = "") -> dict:
    """Alignment report. ``ok`` is false when the frame cannot be searched."""
    issues: list[str] = []
    warnings: list[str] = []
    if frame is None or frame.empty:
        return {"ok": False, "issues": ["empty frame"], "warnings": [],
                "source_limits": SOURCE_LIMITS, "symbol": symbol, "interval": interval}
    ts = _utc(frame["ts"])
    if ts.isna().any():
        issues.append("one or more timestamps could not be parsed as UTC")
    dup = int(ts.duplicated().sum()) if ts.notna().any() else 0
    if dup:
        issues.append(f"{dup} duplicate timestamps")
    ordered = ts.dropna()
    backwards = 0
    if len(ordered) > 1:
        backwards = int((ordered.diff().dt.total_seconds().fillna(0) < 0).sum())
    if backwards:
        issues.append("timestamps are not monotonic")
    minutes = median_bar_minutes(frame)
    gap_count = 0
    if minutes == minutes and minutes > 0 and len(ordered) > 2:
        delta = ordered.sort_values().diff().dt.total_seconds() / 60.0
        gap_count = int((delta > minutes * 3).sum())
        if gap_count:
            warnings.append(
                f"{gap_count} gaps longer than 3 times the median bar "
                f"({minutes:.2f} minutes). Session closes look like gaps."
            )
    naive = False
    sample = str(frame["ts"].iloc[0])
    if "Z" not in sample and "+" not in sample and "-" not in sample[10:]:
        naive = True
        warnings.append(
            "the first timestamp has no timezone suffix; it was interpreted as UTC"
        )
    cross = {"other_symbol": other_symbol or None, "matched_bars": 0,
             "match_rate": None, "lookahead_violations": 0}
    if other is not None and not other.empty:
        cross = _asof_report(ts, other, tolerance_minutes=minutes if minutes == minutes else 60.0)
        if cross["lookahead_violations"]:
            issues.append(
                f"{cross['lookahead_violations']} {other_symbol or 'other'} prints "
                "are timestamped after the bar they were joined to"
            )
        if cross["match_rate"] is not None and cross["match_rate"] < 0.5:
            warnings.append(
                f"only {cross['match_rate']:.1%} of bars have a {other_symbol or 'other'} "
                "print at or before the bar within two bar-widths"
            )
    sessions = cash_sessions(frame)
    if sessions < 30:
        warnings.append(
            f"{sessions} cash sessions in this frame. That is not a multi-year sample."
        )
    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "symbol": symbol,
        "interval": interval,
        "rows": int(len(frame)),
        "duplicate_timestamps": dup,
        "backward_steps": backwards,
        "median_bar_minutes": None if minutes != minutes else round(minutes, 4),
        "gaps_over_3x_median": gap_count,
        "naive_timestamp": naive,
        "cash_sessions": sessions,
        "cross_market": cross,
        "source_limits": SOURCE_LIMITS,
        "coverage_start": None if ts.dropna().empty else str(ts.dropna().iloc[0]),
        "coverage_end": None if ts.dropna().empty else str(ts.dropna().iloc[-1]),
    }


def _asof_report(left_ts: pd.Series, other: pd.DataFrame, *,
                 tolerance_minutes: float) -> dict:
    left = pd.DataFrame({"ts": left_ts}).dropna().sort_values("ts")
    right_ts = _utc(other["ts"])
    right = pd.DataFrame({"other_ts": right_ts}).dropna().sort_values("other_ts")
    if left.empty or right.empty:
        return {"matched_bars": 0, "match_rate": 0.0, "lookahead_violations": 0,
                "within_tolerance": 0}
    tol = pd.Timedelta(minutes=max(tolerance_minutes * 2, 1))
    merged = pd.merge_asof(
        left, right, left_on="ts", right_on="other_ts",
        direction="backward", tolerance=tol,
    )
    violations = int((merged["other_ts"] > merged["ts"]).fillna(False).sum())
    matched = merged["other_ts"].notna()
    return {
        "matched_bars": int(matched.sum()),
        "match_rate": round(float(matched.mean()), 4) if len(merged) else 0.0,
        "lookahead_violations": violations,
        "within_tolerance": int(matched.sum()),
    }
