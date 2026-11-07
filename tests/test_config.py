"""Configuration and live-trading guard tests."""
import os

import pytest

from pal.config import Settings, guard_live_trading, load_settings


def test_defaults_are_safe():
    s = Settings()
    assert s.auth_required is True
    assert s.allow_live_trading is False
    assert s.host == "127.0.0.1"


def test_live_trading_guard_blocks(monkeypatch):
    monkeypatch.setenv("PAL_ALLOW_LIVE_TRADING", "true")
    s = load_settings()
    with pytest.raises(RuntimeError):
        guard_live_trading(s)


def test_live_trading_guard_allows_default(monkeypatch):
    monkeypatch.delenv("PAL_ALLOW_LIVE_TRADING", raising=False)
    guard_live_trading(load_settings())


def test_data_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    s = load_settings()
    assert s.data_dir == tmp_path
    assert s.resolved_db_path == tmp_path / "pal.sqlite3"
