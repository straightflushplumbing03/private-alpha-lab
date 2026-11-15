"""WSGI entry point for production (Render, etc.)."""
import os
from pal.api.app import create_app
from pal.db import Database
from pal.config import Settings

def application():
    settings = Settings()
    # Force host/port for production
    settings.host = "0.0.0.0"
    settings.port = int(os.environ.get("PORT", 12000))
    db = Database(settings.db_path)
    return create_app(db, settings)

app = application()
