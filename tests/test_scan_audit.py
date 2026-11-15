"""Degraded inputs, strict mode, presets, and append-only scan history."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from pal.scanner import ScannerConfig, ScannerEngine, ScanStore

ET = ZoneInfo("America/New_York")


def _et(date, hour, minute) -> str:
    stamp = datetime.fromisoformat(f"{date}T{hour:02d}:{minute:02d}").replace(tzinfo=ET)
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _bar(date, hour, minute, price, volume, **extra):
    row = {
        "ts": _et(date, hour, minute),
        "open": price, "high": price, "low": price, "close": price, "volume": volume,
    }
    row.update(extra)
    return row


def _frame(rows):
    import pandas as pd
    return pd.DataFrame(rows)


def _one(frame, config, symbol="ABCD"):
    result = ScannerEngine(config).scan(frames={symbol: frame})
    assert result.n_symbols == 1
    return result.results[0]


def test_missing_float_is_degraded_but_still_eligible_by_default():
    cfg = ScannerConfig.from_mapping({
        "price": {"enabled": True},
        "float_shares": {"enabled": True},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "spread": {"enabled": False},
        "freshness": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    assert cfg.strict_missing is False
    row = _one(_frame([_bar("2024-06-04", 10, 0, 2.0, 1000)]), cfg)
    assert row.degraded is True
    assert row.missing_inputs == ["float"]
    assert row.eligible is True
    assert "float" not in row.blockers


def test_strict_mode_refuses_a_match_without_float():
    cfg = ScannerConfig.from_mapping({
        "strict_missing": True,
        "price": {"enabled": True},
        "float_shares": {"enabled": True},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "spread": {"enabled": False},
        "freshness": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    row = _one(_frame([_bar("2024-06-04", 10, 0, 2.0, 1000)]), cfg)
    assert row.degraded is True
    assert row.missing_inputs == ["float"]
    assert row.eligible is False
    assert row.blockers == ["float"]


def test_float_present_is_not_degraded():
    cfg = ScannerConfig.from_mapping({
        "strict_missing": True,
        "float_shares": {"mode": "required", "missing": "fail"},
        "price": {"enabled": True},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "spread": {"enabled": False},
        "freshness": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    row = _one(_frame([_bar("2024-06-04", 10, 0, 2.0, 1000, **{"float": 8_000_000})]), cfg)
    assert row.missing_inputs == []
    assert row.degraded is False
    assert row.eligible is True


def test_freshness_without_as_of_is_not_a_missing_input():
    cfg = ScannerConfig.from_mapping({
        "freshness": {"enabled": True},
        "price": {"enabled": True},
        "float_shares": {"enabled": False},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "spread": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    row = _one(_frame([_bar("2024-06-04", 10, 0, 2.0, 1000)]), cfg)
    assert "freshness" not in row.missing_inputs
    assert row.degraded is False
    assert row.eligible is True


def test_smallcap_preset_refuses_missing_premarket_and_accepts_a_complete_name():
    preset = ScannerConfig.preset("equity-smallcap")
    assert preset.strict_missing is True
    assert preset.float_shares.mode == "required"
    incomplete = _one(_frame([
        _bar("2024-06-03", 10, 0, 1.5, 100_000, high=1.55),
        _bar("2024-06-04", 10, 0, 1.9, 300_000, **{"float": 8_000_000}),
    ]), preset)
    assert incomplete.degraded is True
    assert "premarket_volume" in incomplete.missing_inputs
    assert incomplete.eligible is False

    complete = _one(_frame([
        _bar("2024-06-03", 10, 0, 1.5, 100_000, high=1.55),
        _bar("2024-06-04", 8, 0, 1.6, 1_500_001, **{"float": 8_000_000}),
        _bar("2024-06-04", 10, 0, 1.9, 200_000),
    ]), preset)
    assert complete.missing_inputs == []
    assert complete.degraded is False
    assert complete.eligible is True


def test_liquid_preset_does_not_require_float_or_premarket():
    cfg = ScannerConfig.preset("equity-liquid")
    assert cfg.strict_missing is False
    assert cfg.float_shares.enabled is False
    assert cfg.premarket_volume.enabled is False
    row = _one(_frame([
        _bar("2024-06-03", 10, 0, 20.0, 100_000),
        _bar("2024-06-04", 10, 0, 21.0, 250_000),
    ]), cfg)
    assert row.eligible is True
    assert row.degraded is False
    with pytest.raises(KeyError):
        ScannerConfig.preset("futures-index")


def test_strict_missing_env(monkeypatch):
    monkeypatch.setenv("PAL_SCAN_STRICT_MISSING", "on")
    assert ScannerConfig.from_env().strict_missing is True


def test_scan_history_is_append_only(db):
    frame = _frame([_bar("2024-06-04", 10, 0, 2.0, 1000, **{"float": 1_000_000})])
    cfg = ScannerConfig.from_mapping({
        "price": {"enabled": True},
        "float_shares": {"enabled": False},
        "premarket_volume": {"enabled": False},
        "rel_volume": {"enabled": False},
        "momentum": {"enabled": False},
        "spread": {"enabled": False},
        "freshness": {"enabled": False},
        "vwap_reclaim": {"enabled": False},
        "vwap_rejection": {"enabled": False},
        "moving_average": {"enabled": False},
        "previous_day_high": {"enabled": False},
        "opening_range": {"enabled": False},
    })
    report = ScannerEngine(cfg).scan(frames={"ABCD": frame}).to_dict()
    store = ScanStore(db)
    scan_id = store.record(report, preset="equity-smallcap")
    saved = store.get(scan_id)
    assert saved["n_symbols"] == 1
    assert saved["results"][0]["symbol"] == "ABCD"
    assert saved["results"][0]["eligible"] is True
    assert saved["preset"] == "equity-smallcap"
    assert store.recent(10)[0]["scan_id"] == scan_id

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM scans WHERE scan_id=?", (scan_id,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE scans SET status='rewritten' WHERE scan_id=?", (scan_id,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM scan_results WHERE scan_id=?", (scan_id,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE scan_results SET score=0 WHERE scan_id=?", (scan_id,))
    assert store.get(scan_id)["results"][0]["symbol"] == "ABCD"


def test_service_save_and_cli_history(monkeypatch, tmp_path, capsys, market):
    from pal.api.services import ResearchService
    from pal.cli import main

    frame = _frame([_bar("2024-06-04", 10, 0, 2.0, 1000)])
    payload = ResearchService(market.db).scan_market(
        frames={"ZZ": frame},
        config={"price": {"enabled": True}, "float_shares": {"enabled": False},
                "premarket_volume": {"enabled": False}, "rel_volume": {"enabled": False},
                "momentum": {"enabled": False}, "spread": {"enabled": False},
                "freshness": {"enabled": False}, "vwap_reclaim": {"enabled": False},
                "vwap_rejection": {"enabled": False}, "moving_average": {"enabled": False},
                "previous_day_high": {"enabled": False}, "opening_range": {"enabled": False}},
        save=True, preset=None)
    assert payload["results"][0]["eligible"] is True
    history = ResearchService(market.db).scan_history(scan_id=payload["scan_id"])
    assert history["results"][0]["symbol"] == "ZZ"

    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    assert main(["init"]) == 0
    assert main([
        "fetch", "--adapter", "synthetic", "--symbol", "QQQ", "--interval", "5m",
        "--start", "2024-06-03", "--end", "2024-06-04",
    ]) == 0
    capsys.readouterr()
    assert main(["scan", "--symbols", "QQQ", "--save", "--json"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["scan_id"].startswith("scan_")
    assert saved["status"] in {"ok", "degraded"}
    assert isinstance(saved["n_degraded"], int)
    assert main(["scan-history", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["scans"][0]["scan_id"] == saved["scan_id"]
    assert main(["scan-history", "--scan-id", saved["scan_id"]]) == 0
    one = json.loads(capsys.readouterr().out)
    assert one["results"][0]["symbol"] == "QQQ"
