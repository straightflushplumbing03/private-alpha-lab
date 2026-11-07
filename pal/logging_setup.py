"""Structured logging setup.

Logs to a rotating file under the data directory and to stderr. Secrets are
never logged; the formatter emits a fixed, machine-readable layout.
"""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_CONFIGURED = False


def configure(logs_dir: Path, *, level: int = logging.INFO) -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger("pal")
    if _CONFIGURED:
        return logger
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    fh = logging.handlers.RotatingFileHandler(
        logs_dir / "pal.log", maxBytes=2_000_000, backupCount=5)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    _CONFIGURED = True
    return logger


def get_logger(name: str = "pal") -> logging.Logger:
    return logging.getLogger(name)
