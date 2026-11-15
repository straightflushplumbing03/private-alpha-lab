"""US equities scanner.

Research only. The scanner ranks symbols against configurable filters and
signals. It reads stored bars or caller-supplied frames. It does not fetch
from the network and it does not place orders.

See ``pal/scanner/README.md`` for the defaults and how to run a scan.
"""
from pal.scanner.config import ScannerConfig
from pal.scanner.engine import SCANNER_VERSION, ScanResult, ScannerEngine, SymbolResult
from pal.scanner.checks import CheckResult

__all__ = [
    "SCANNER_VERSION",
    "CheckResult",
    "ScanResult",
    "ScannerConfig",
    "ScannerEngine",
    "SymbolResult",
]
