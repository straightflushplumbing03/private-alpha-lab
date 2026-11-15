"""Provider budget guard.

The platform must never incur a paid data charge without explicit approval. Every
adapter that talks to a network provider declares whether it is *free* or
*paid*. A paid provider can only be used when the operator has (a) enabled paid
providers and (b) set a hard monthly cap, and the guard stops the call once the
recorded usage reaches that cap.

Defaults are the safest possible: no paid provider is enabled, and the cap is
zero, so any paid call is refused before it leaves the process.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


# Providers that cost money. Free sources are absent: synthetic, csv, stooq,
# yfinance, and Alpaca's free IEX feed. The name "iex" here is the paid IEX
# Cloud product, not Alpaca's free IEX feed. Finnhub's free news and profile
# endpoints are a separate client and are not this paid OHLCV adapter.
PAID_PROVIDERS = {
    "alpha_vantage", "polygon", "finnhub", "databento", "massive",
    "tiingo", "iex", "intrinio", "quandl", "nasdaq_data_link",
}


@dataclass
class BudgetDecision:
    allowed: bool
    reason: str
    provider: str
    paid: bool
    spent: float = 0.0
    cap: float = 0.0


@dataclass
class ProviderBudget:
    """Tracks and caps provider spend.

    ``monthly_cap_usd`` of 0 with ``allow_paid`` False means every paid call is
    refused. Even with ``allow_paid`` True, spend is capped at the configured
    amount and each call is checked against the remaining budget.
    """

    allow_paid: bool = field(default_factory=lambda: _env_bool("PAL_ALLOW_PAID_DATA", False))
    monthly_cap_usd: float = field(
        default_factory=lambda: _env_float("PAL_PAID_DATA_MONTHLY_CAP_USD", 0.0))
    daily_cap_usd: float = field(
        default_factory=lambda: _env_float("PAL_PAID_DATA_DAILY_CAP_USD", 0.0))
    db: object | None = None

    def check(self, provider: str, *, est_cost_usd: float = 0.0,
              allow_unlisted_paid: bool = False) -> BudgetDecision:
        provider = (provider or "").lower()
        paid = provider in PAID_PROVIDERS or (allow_unlisted_paid and est_cost_usd > 0)
        if not paid:
            return BudgetDecision(True, "free provider", provider, False)

        if not self.allow_paid:
            return BudgetDecision(
                False,
                "paid providers are disabled (set PAL_ALLOW_PAID_DATA=true and a "
                "positive cap to enable; this requires explicit operator approval)",
                provider, True, 0.0, self.monthly_cap_usd)

        if self.monthly_cap_usd <= 0:
            return BudgetDecision(
                False, "no monthly paid-data cap is configured (cap is 0)",
                provider, True, 0.0, 0.0)

        spent_month = self.spent(provider, window="month")
        spent_day = self.spent(provider, window="day")
        if spent_month + est_cost_usd > self.monthly_cap_usd:
            return BudgetDecision(
                False,
                f"monthly cap reached for {provider}: spent ${spent_month:.4f} "
                f"of ${self.monthly_cap_usd:.2f}",
                provider, True, spent_month, self.monthly_cap_usd)
        if self.daily_cap_usd > 0 and spent_day + est_cost_usd > self.daily_cap_usd:
            return BudgetDecision(
                False,
                f"daily cap reached for {provider}: spent ${spent_day:.4f} "
                f"of ${self.daily_cap_usd:.2f}",
                provider, True, spent_day, self.daily_cap_usd)
        return BudgetDecision(True, "within budget", provider, True,
                              spent_month, self.monthly_cap_usd)

    def record(self, provider: str, *, requests: int = 1, rows: int = 0,
               credits: float = 0.0, est_cost_usd: float = 0.0,
               endpoint: str = "", note: str = "") -> None:
        """Record a provider call. No-op when there is no database attached."""
        if self.db is None:
            return
        self.db.execute(
            "INSERT INTO provider_usage (provider, endpoint, requests, rows_returned, "
            "credits_used, estimated_cost, note) VALUES (?,?,?,?,?,?,?)",
            (provider.lower(), endpoint, requests, rows, credits, est_cost_usd, note),
        )

    def spent(self, provider: str | None = None, *, window: str = "month") -> float:
        if self.db is None:
            return 0.0
        if window == "day":
            clause = "ts >= datetime('now','-1 day')"
        else:
            clause = "ts >= datetime('now','-31 day')"
        if provider:
            row = self.db.query_one(
                f"SELECT COALESCE(SUM(estimated_cost),0) AS s FROM provider_usage "
                f"WHERE provider=? AND {clause}", (provider.lower(),))
        else:
            row = self.db.query_one(
                f"SELECT COALESCE(SUM(estimated_cost),0) AS s FROM provider_usage "
                f"WHERE {clause}")
        return float(row["s"]) if row else 0.0

    def usage_report(self) -> dict:
        if self.db is None:
            return {"providers": [], "monthly_cap_usd": self.monthly_cap_usd,
                    "allow_paid": self.allow_paid}
        rows = self.db.query(
            "SELECT provider, COUNT(*) AS calls, SUM(requests) AS requests, "
            "SUM(rows_returned) AS rows, SUM(estimated_cost) AS cost "
            "FROM provider_usage GROUP BY provider ORDER BY cost DESC")
        return {
            "allow_paid": self.allow_paid,
            "monthly_cap_usd": self.monthly_cap_usd,
            "daily_cap_usd": self.daily_cap_usd,
            "spent_month_usd": round(self.spent(window="month"), 6),
            "spent_day_usd": round(self.spent(window="day"), 6),
            "providers": [dict(r) for r in rows],
        }
