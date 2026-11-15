"""Research scanners.

Two tools share this package. Neither fetches from the network nor places orders.

* The US equities scanner (``ScannerEngine``) ranks symbols against
  configurable filters and signals. It reads stored bars or caller-supplied
  frames. See ``pal/scanner/README.md``.
* The bar screener (``scan`` / ``Criterion``) tests loaded bars against
  declarative criteria. A required criterion whose input is missing is
  ``degraded``, never a silent pass. See ``pal/scanner/screener.py``.
"""
from pal.scanner.checks import CheckResult
from pal.scanner.config import ScannerConfig
from pal.scanner.engine import SCANNER_VERSION, ScanResult, ScannerEngine, SymbolResult
from pal.scanner.screener import (
    PRESETS,
    STATUS_DEGRADED,
    STATUS_MATCHED,
    STATUS_REJECTED,
    STATE_FAIL,
    STATE_PASS,
    STATE_UNKNOWN,
    Criterion,
    ScreenResult,
    criteria_for_preset,
    equity_liquid_criteria,
    equity_smallcap_criteria,
    futures_index_criteria,
    scan,
    screen_frame,
)
from pal.scanner.screen_store import ScreenStore
from pal.scanner.store import ScanStore

__all__ = [
    "PRESETS",
    "SCANNER_VERSION",
    "STATE_FAIL",
    "STATE_PASS",
    "STATE_UNKNOWN",
    "STATUS_DEGRADED",
    "STATUS_MATCHED",
    "STATUS_REJECTED",
    "CheckResult",
    "Criterion",
    "ScanResult",
    "ScanStore",
    "ScannerConfig",
    "ScannerEngine",
    "ScreenResult",
    "ScreenStore",
    "SymbolResult",
    "criteria_for_preset",
    "equity_liquid_criteria",
    "equity_smallcap_criteria",
    "futures_index_criteria",
    "scan",
    "screen_frame",
]
