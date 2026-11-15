"""Production WSGI entry point.

Render starts the service with ``gunicorn --bind 0.0.0.0:$PORT wsgi:app``.
``Settings`` is frozen, so the entry point must build the app without
assigning ``host`` or ``port`` after construction.
"""
import dataclasses
import importlib
import sys

import pytest
from flask import Flask

from pal.config import Settings


def test_wsgi_app_serves_health_and_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("PAL_DATA_DIR", str(tmp_path))
    sys.modules.pop("wsgi", None)
    wsgi = importlib.import_module("wsgi")

    assert isinstance(wsgi.app, Flask)
    client = wsgi.app.test_client()

    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.get_json()
    assert body["status"] == "ok"
    assert body["live_trading"] is False

    page = client.get("/")
    assert page.status_code == 200
    assert b"PRIVATE ALPHA LAB" in page.data

    # Database path is resolved from the data dir. ``Settings.db_path`` itself
    # stays unset, which is what used to crash ``Path(None)`` at startup.
    settings = Settings()
    assert settings.db_path is None
    assert (tmp_path / "pal.sqlite3").exists()
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.host = "0.0.0.0"
