"""WSGI entry point for production (Render, etc.).

Gunicorn is started with ``--bind 0.0.0.0:$PORT`` and owns the listen socket.
``Settings`` is a frozen dataclass, so host and port are not assigned here;
those fields are only read by the development server in ``pal.cli``.
"""
from pal.api.app import create_app
from pal.config import Settings
from pal.db import Database


def application():
    settings = Settings()
    db = Database(settings.resolved_db_path)
    db.initialize()
    return create_app(db, settings)


app = application()
