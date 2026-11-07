"""Application configuration.

All configuration is read from environment variables with safe defaults.
No secrets are ever written to source or to the database. Use a ``.env``
file (git-ignored) or the process environment.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _default_data_dir() -> Path:
    return Path(os.environ.get("PAL_DATA_DIR", Path.cwd() / "var"))


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    data_dir: Path = field(default_factory=_default_data_dir)
    db_path: Path | None = None
    host: str = field(default_factory=lambda: os.environ.get("PAL_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("PAL_PORT", 12000))
    debug: bool = field(default_factory=lambda: _env_bool("PAL_DEBUG", False))

    # Auth
    auth_required: bool = field(default_factory=lambda: _env_bool("PAL_AUTH_REQUIRED", True))
    session_secret: str = field(
        default_factory=lambda: os.environ.get("PAL_SESSION_SECRET", "")
    )
    session_ttl_seconds: int = field(
        default_factory=lambda: _env_int("PAL_SESSION_TTL_SECONDS", 8 * 3600)
    )
    login_max_attempts: int = field(
        default_factory=lambda: _env_int("PAL_LOGIN_MAX_ATTEMPTS", 8)
    )
    login_lockout_seconds: int = field(
        default_factory=lambda: _env_int("PAL_LOGIN_LOCKOUT_SECONDS", 900)
    )

    # Live trading is not implemented; the flag exists only to make an
    # accidental future introduction fail loudly.
    allow_live_trading: bool = field(
        default_factory=lambda: _env_bool("PAL_ALLOW_LIVE_TRADING", False)
    )

    # Data providers
    data_provider: str = field(
        default_factory=lambda: os.environ.get("PAL_DATA_PROVIDER", "synthetic")
    )
    alpha_vantage_key: str = field(
        default_factory=lambda: os.environ.get("ALPHA_VANTAGE_API_KEY", "")
    )
    polygon_key: str = field(
        default_factory=lambda: os.environ.get("POLYGON_API_KEY", "")
    )
    finnhub_key: str = field(
        default_factory=lambda: os.environ.get("FINNHUB_API_KEY", "")
    )

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path or (self.data_dir / "pal.sqlite3")

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    def ensure_dirs(self) -> None:
        for p in (
            self.data_dir,
            self.backups_dir,
            self.logs_dir,
            self.exports_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    return Settings()


def guard_live_trading(settings: Settings) -> None:
    """Refuse to run if someone flips the live-trading switch.

    There is no live order router in this codebase. This guard exists so that
    the absence of the capability is explicit and enforced rather than implied.
    """
    if settings.allow_live_trading:
        raise RuntimeError(
            "Live trading is not implemented in Private Alpha Lab. "
            "PAL_ALLOW_LIVE_TRADING must remain false. No brokerage orders "
            "can be routed by this application."
        )
