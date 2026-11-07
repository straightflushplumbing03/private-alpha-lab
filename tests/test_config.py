"""Configuration and research-only guard tests."""
import pytest

from pal.config import Settings, assert_research_only, load_settings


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


def test_data_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    s = load_settings()
    assert s.data_dir == tmp_path
    assert s.resolved_db_path == tmp_path / "pal.sqlite3"

