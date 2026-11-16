"""Report which market-data credentials are set.

Reads environment variable names only. Does not print secret values, open a
network connection, or contact a broker. Paper trading does not use these
credentials. An unset optional key is reported by name and is not a failure
of the offline scanner, the dashboard, or a simulated paper replay.
"""
from __future__ import annotations


def credential_report() -> dict:
    from pal.data.alpaca_adapter import credentials as alpaca_credentials
    from pal.data.finnhub_free import api_key as finnhub_key

    alpaca_key, alpaca_secret = alpaca_credentials()
    alpaca_missing = [
        name for name, value in (
            ("ALPACA_API_KEY_ID", alpaca_key),
            ("ALPACA_API_SECRET_KEY", alpaca_secret),
        ) if not value
    ]
    finnhub_missing = [] if finnhub_key() else ["FINNHUB_API_KEY"]
    optional_missing = alpaca_missing + finnhub_missing
    sources = [
        {
            "source": "synthetic",
            "state": "ready",
            "requires_credentials": False,
            "missing_credentials": [],
            "blocking": False,
            "note": "Offline bars. No credential.",
        },
        {
            "source": "csv",
            "state": "ready",
            "requires_credentials": False,
            "missing_credentials": [],
            "blocking": False,
            "note": "Bars from a local file. No credential.",
        },
        {
            "source": "yfinance",
            "state": "ready",
            "requires_credentials": False,
            "missing_credentials": [],
            "blocking": False,
            "note": (
                "Free equity and futures bars, including premarket when "
                "requested. No API key. Unofficial source, private research only."
            ),
        },
        {
            "source": "stooq",
            "state": "ready",
            "requires_credentials": False,
            "missing_credentials": [],
            "blocking": False,
            "note": "Free daily equities. No API key. Needs outbound HTTPS.",
        },
        {
            "source": "alpaca",
            "state": "configured" if not alpaca_missing else "missing_credential",
            "requires_credentials": True,
            "missing_credentials": alpaca_missing,
            "blocking": False,
            "note": (
                "Free IEX quotes, trades, minute bars, and snapshots. "
                "Market data only. Set "
                + " and ".join(alpaca_missing)
                + "."
                if alpaca_missing else
                "Free IEX market data is configured. Market data only."
            ),
        },
        {
            "source": "finnhub_free",
            "state": "configured" if not finnhub_missing else "missing_credential",
            "requires_credentials": True,
            "missing_credentials": finnhub_missing,
            "blocking": False,
            "note": (
                "Free company news and share count. Set FINNHUB_API_KEY."
                if finnhub_missing else
                "Finnhub free tier is configured. News and share count only."
            ),
        },
    ]
    return {
        "live_trading": False,
        "brokerage_key_required": False,
        "paper_orders": "simulated",
        "blocking_credentials": [],
        "optional_missing": optional_missing,
        "not_required": [
            "ALPHA_VANTAGE_API_KEY",
            "POLYGON_API_KEY",
            "DATABENTO_API_KEY",
            "MASSIVE_API_KEY",
        ],
        "sources": sources,
    }
