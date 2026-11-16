"""Point-in-time status of a float column used by a backtest.

Yahoo's current float, copied onto every historical bar, is not a share-count
history. A backtest that conditions on it must say so. A frame may opt in by
setting ``float_point_in_time`` to true on every row (a dated shares-outstanding
series the operator supplied). Anything else that actually reads ``float`` is
labelled ``float not point-in-time``.
"""
from __future__ import annotations

import pandas as pd

FLOAT_NOT_POINT_IN_TIME = "float not point-in-time"
FLOAT_FEATURES = frozenset({
    "float_proxy", "float_rotation", "float_below_25m", "float_below_50m",
})


def float_backtest_warning(frame: pd.DataFrame, feature_names) -> str | None:
    """Return the warning string when this backtest consumes a non-PIT float.

    ``None`` when the strategy does not read float, the column is absent, or
    the frame is explicitly marked point-in-time.
    """
    names = set(feature_names or ())
    if not names & FLOAT_FEATURES:
        return None
    if frame is None or "float" not in getattr(frame, "columns", []):
        return None
    if "float_point_in_time" in frame.columns:
        flag = pd.to_numeric(frame["float_point_in_time"], errors="coerce").fillna(0)
        if len(flag) and bool((flag != 0).all()):
            return None
    return FLOAT_NOT_POINT_IN_TIME
