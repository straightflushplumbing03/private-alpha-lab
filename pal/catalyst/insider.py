"""Conservative clustering of independent Form 4 purchase filings."""
from __future__ import annotations

from datetime import date, datetime, timedelta


def _day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def cluster_insider_purchases(
    catalysts,
    *,
    window_days: int = 14,
    price_tolerance: float = 0.10,
    min_independent_insiders: int = 2,
) -> list[dict]:
    """Find multiple distinct insiders filing direct code-P purchases near one price.

    A qualifying cluster requires both distinct reporting-owner names and
    distinct SEC accessions. This avoids counting multiple transactions from
    one filing as multiple independent insiders. SEC code P includes both
    open-market and private purchases, so the output preserves that caveat.
    """
    if window_days < 0 or not 0 <= price_tolerance < 1:
        raise ValueError("invalid clustering window or price tolerance")
    if min_independent_insiders < 2:
        raise ValueError("min_independent_insiders must be at least 2")

    rows = []
    for item in catalysts or []:
        row = item.to_dict() if hasattr(item, "to_dict") else dict(item)
        if row.get("type") != "insider.open_market_purchase":
            continue
        details = row.get("details") or {}
        owners = [str(x).strip() for x in details.get("owner_names", []) if str(x).strip()]
        accession = row.get("accession")
        if not owners or not accession:
            continue
        for transaction in details.get("transactions", []):
            if transaction.get("transaction_code") != "P":
                continue
            if transaction.get("ownership") != "direct":
                continue
            day = _day(transaction.get("trade_date"))
            try:
                shares = float(transaction.get("shares"))
                price = float(transaction.get("price"))
            except (TypeError, ValueError):
                continue
            if day is None or shares <= 0 or price <= 0:
                continue
            rows.append({
                "ticker": str(row.get("ticker") or "").upper(),
                "day": day, "price": price, "shares": shares,
                "owners": owners, "accession": str(accession),
                "source_url": row.get("source_url"),
            })

    rows.sort(key=lambda x: (x["ticker"], x["day"], x["price"]))
    output = []
    seen = set()
    for seed in rows:
        group = [
            r for r in rows
            if r["ticker"] == seed["ticker"]
            and seed["day"] <= r["day"] <= seed["day"] + timedelta(days=window_days)
            and abs(r["price"] / seed["price"] - 1.0) <= price_tolerance
        ]
        accessions = sorted({r["accession"] for r in group})
        owners = sorted({owner for r in group for owner in r["owners"]})
        if len(accessions) < min_independent_insiders or len(owners) < min_independent_insiders:
            continue
        key = (seed["ticker"], tuple(accessions))
        if key in seen:
            continue
        seen.add(key)
        total_shares = sum(r["shares"] for r in group)
        total_value = sum(r["shares"] * r["price"] for r in group)
        output.append({
            "ticker": seed["ticker"],
            "classification": "multiple_independent_form4_code_p_buyers",
            "purchase_type_caveat": "SEC code P means open-market or private purchase",
            "window_start": min(r["day"] for r in group).isoformat(),
            "window_end": max(r["day"] for r in group).isoformat(),
            "independent_insider_count": len(owners),
            "distinct_filing_count": len(accessions),
            "owners": owners,
            "accessions": accessions,
            "shares_bought": round(total_shares, 4),
            "estimated_purchase_value_usd": round(total_value, 2),
            "weighted_average_price": round(total_value / total_shares, 4),
            "min_price": round(min(r["price"] for r in group), 4),
            "max_price": round(max(r["price"] for r in group), 4),
            "source_urls": sorted({r["source_url"] for r in group if r["source_url"]}),
        })
    # Keep the broadest valid cluster; do not emit every overlapping subset.
    filtered = []
    for cluster in sorted(
        output,
        key=lambda x: (-x["distinct_filing_count"], x["ticker"], x["window_start"]),
    ):
        accessions = set(cluster["accessions"])
        if any(
            prior["ticker"] == cluster["ticker"]
            and accessions.issubset(set(prior["accessions"]))
            for prior in filtered
        ):
            continue
        filtered.append(cluster)
    return sorted(filtered, key=lambda x: (x["ticker"], x["window_start"]))
