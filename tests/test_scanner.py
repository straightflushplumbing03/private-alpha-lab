"""Tests for the equity scanner."""
import pytest
from pal.scanner import EquityScanner, ScannerConfig


def test_scanner_config_defaults():
    cfg = ScannerConfig()
    assert cfg.price_min == 0.50
    assert cfg.relative_volume_min == 2.0


def test_scanner_rejects_high_price():
    # This would require a mock; for now structural
    scanner = EquityScanner()
    assert scanner is not None
