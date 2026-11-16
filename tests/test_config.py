"""Configuration and research-only guard tests."""
import json
from pathlib import Path

import pytest

from pal.config import SETTINGS_ENV_NAMES, Settings, assert_research_only, load_settings


def test_defaults_are_safe():
    s = Settings()
    assert s.auth_required is True
    assert s.host == "127.0.0.1"
    # No live-trading switch exists at all.
    assert not hasattr(s, "allow_live_trading")


def test_research_only_guard_trips_on_broker_sdk(monkeypatch):
    """If a broker SDK ever becomes importable, startup must abort."""
    import pal.config as config

    real = config.FORBIDDEN_BROKER_MODULES
    monkeypatch.setattr(config, "FORBIDDEN_BROKER_MODULES", ("sys",))
    with pytest.raises(RuntimeError):
        assert_research_only()
    monkeypatch.setattr(config, "FORBIDDEN_BROKER_MODULES", real)


def test_research_only_guard_ok_when_clean(monkeypatch):
    assert_research_only()


def test_env_example_names_every_runtime_variable():
    from pal.scanner.config import scan_env_names

    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text()
    missing = [name for name in (*SETTINGS_ENV_NAMES, *scan_env_names()) if name not in text]
    assert missing == []


def test_credential_report_names_missing_keys_and_hides_values(monkeypatch):
    from pal.data.source_status import credential_report

    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    report = credential_report()
    assert report["live_trading"] is False
    assert report["brokerage_key_required"] is False
    assert report["paper_orders"] == "simulated"
    assert report["blocking_credentials"] == []
    assert report["optional_missing"] == [
        "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY", "FINNHUB_API_KEY",
    ]
    monkeypatch.setenv("ALPACA_API_KEY_ID", "super-secret-key-id")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "super-secret-key")
    monkeypatch.setenv("FINNHUB_API_KEY", "super-secret-finnhub")
    hidden = credential_report()
    blob = json.dumps(hidden)
    assert "super-secret" not in blob
    assert hidden["optional_missing"] == []
    assert hidden["blocking_credentials"] == []


def test_data_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    s = load_settings()
    assert s.data_dir == tmp_path
    assert s.resolved_db_path == tmp_path / "pal.sqlite3"

