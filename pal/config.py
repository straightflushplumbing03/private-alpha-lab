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
    # Mark the session cookie Secure. Modern browsers treat http://localhost as
    # a trustworthy origin, so the default keeps local development working while
    # still refusing to send the cookie over plain HTTP to a real host.
    secure_cookies: bool = field(
        default_factory=lambda: _env_bool("PAL_SECURE_COOKIES", True)
    )
    # Optional extra allowed Origin hosts for state-changing requests (comma
    # separated). Same-origin is always allowed; this is for reverse proxies.
    allowed_origins: str = field(
        default_factory=lambda: os.environ.get("PAL_ALLOWED_ORIGINS", "")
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
    alpaca_key: str = field(
        default_factory=lambda: os.environ.get("ALPACA_API_KEY_ID", "")
    )
    alpaca_secret: str = field(
        default_factory=lambda: os.environ.get("ALPACA_API_SECRET_KEY", "")
    )
    databento_key: str = field(
        default_factory=lambda: os.environ.get("DATABENTO_API_KEY", "")
    )
    massive_key: str = field(
        default_factory=lambda: os.environ.get("MASSIVE_API_KEY", "")
    )

    # SEC EDGAR fair-access identity. Empty means the EDGAR client default
    # (a descriptive User-Agent). Override with a real contact address when
    # running catalyst scans at any volume. PAL_SEC_USER_AGENT wins; the
    # EDGAR_USER_AGENT alias is accepted so existing shell profiles work.
    sec_user_agent: str = field(default_factory=lambda: (
        os.environ.get("PAL_SEC_USER_AGENT")
        or os.environ.get("EDGAR_USER_AGENT")
        or ""
    ).strip())
    # A catalyst older than this many hours is flagged stale. It is still
    # returned: staleness is a flag, not a reason to hide the filing.
    catalyst_freshness_hours: float = field(
        default_factory=lambda: _env_float("PAL_CATALYST_FRESHNESS_HOURS", 72.0)
    )
    catalyst_lookback_days: int = field(
        default_factory=lambda: _env_int("PAL_CATALYST_LOOKBACK_DAYS", 30)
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


# Every environment variable the application reads, plus ``PORT`` which the
# production process command uses. ``PAL_CATALYST_LIVE`` only enables an
# optional networked catalyst probe. There is no live-trading variable.
SETTINGS_ENV_NAMES = (
    "PAL_DATA_DIR",
    "PAL_HOST",
    "PAL_PORT",
    "PAL_DEBUG",
    "PAL_AUTH_REQUIRED",
    "PAL_SESSION_SECRET",
    "PAL_SESSION_TTL_SECONDS",
    "PAL_LOGIN_MAX_ATTEMPTS",
    "PAL_LOGIN_LOCKOUT_SECONDS",
    "PAL_SECURE_COOKIES",
    "PAL_ALLOWED_ORIGINS",
    "PAL_BOOTSTRAP_EMAIL",
    "PAL_BOOTSTRAP_PASSWORD",
    "PAL_BOOTSTRAP_ROLE",
    "PAL_BOOTSTRAP_RESET",
    "PAL_DATA_PROVIDER",
    "PAL_ALLOW_PAID_DATA",
    "PAL_PAID_DATA_MONTHLY_CAP_USD",
    "PAL_PAID_DATA_DAILY_CAP_USD",
    "ALPHA_VANTAGE_API_KEY",
    "POLYGON_API_KEY",
    "FINNHUB_API_KEY",
    "ALPACA_API_KEY_ID",
    "ALPACA_API_SECRET_KEY",
    "DATABENTO_API_KEY",
    "MASSIVE_API_KEY",
    "PAL_SEC_USER_AGENT",
    "EDGAR_USER_AGENT",
    "PAL_CATALYST_FRESHNESS_HOURS",
    "PAL_CATALYST_LOOKBACK_DAYS",
    "PAL_CATALYST_LIVE",
    "PAL_GIT_COMMIT",
    "PORT",
)


# Broker SDKs that must never be importable in this environment. Live order
# routing is impossible by construction: there is no order router, no broker
# client and no configuration switch that can enable one. This guard is a
# tripwire, not a permission check — it can only ever abort startup.
FORBIDDEN_BROKER_MODULES = (
    "ib_insync", "ibapi", "alpaca", "alpaca_trade_api", "tradier", "robinhood",
    "tda_api", "tda", "schwab", "tastytrade", "oandapyV20", "ccxt", "binance",
)


def assert_research_only() -> None:
    """Abort if a live-trading capability has somehow appeared in the process.

    There is no switch that turns live trading on. This function only detects an
    accidental introduction of a broker SDK; it never grants permission.
    """
    import importlib.util

    present = [m for m in FORBIDDEN_BROKER_MODULES
               if importlib.util.find_spec(m) is not None]
    if present:
        raise RuntimeError(
            "Research-only guard tripped: broker SDK(s) present in the "
            f"environment: {present}. Private Alpha Lab must never route live "
            "orders. Remove the dependency."
        )
