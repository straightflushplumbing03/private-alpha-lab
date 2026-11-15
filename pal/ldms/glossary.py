"""LDMS glossary.

Plain-English definitions of the trading terms the strategy uses. Ambiguous
abbreviations from the source discussion are preserved with their meaning marked
unverified rather than invented. The glossary is extensible.
"""
from __future__ import annotations

# Verified, plain-English definitions.
TERMS: dict[str, str] = {
    "ICT": "Inner Circle Trader, a set of market-structure concepts that read "
           "price around liquidity and imbalance. The term names the methodology.",
    "HTF": "Higher timeframe, a coarser bar interval (for example 1 hour) used "
           "for context. The LDMS default reference is 15 minutes.",
    "LTF": "Lower timeframe, a finer bar interval (for example 1 minute) used "
           "for precise entries.",
    "OB": "Order block: the last opposite-direction candle before a strong "
          "directional move, treated as a zone where resting orders may sit.",
    "FVG": "Fair value gap: a three-candle imbalance where the middle candle "
           "moves so fast that a price range is left untraded.",
    "BOS": "Break of structure: price closes beyond the most recent confirmed "
           "swing point, continuing the current direction.",
    "MSS": "Market structure shift: a break of structure against the prior "
           "direction, suggesting the trend is changing.",
    "VWAP": "Volume weighted average price: the average price of the session "
            "weighted by volume, a common intraday fair-value line.",
    "RVOL": "Relative volume: today's volume divided by the recent average, so "
            "2x means twice the normal volume.",
    "ATR": "Average true range: the average size of a bar's range, used to "
           "measure volatility and size stops.",
    "ERL": "External range liquidity: liquidity beyond the current range "
           "extremes (the highs and lows of the wider swing).",
    "IRL": "Internal range liquidity: liquidity inside the current range, at "
           "the intermediate highs and lows.",
    "liquidity pool": "A price area where many resting orders are likely "
                      "clustered, such as a previous day's high or a cluster of "
                      "equal highs.",
    "liquidity sweep": "A move through a liquidity pool that then reverses, "
                       "taking the resting orders before continuing.",
    "displacement": "A fast, wide-bodied move in one direction, evidence of "
                    "one-sided intent.",
    "compression": "A period of unusually small ranges, storing energy for a "
                   "later expansion.",
    "expansion": "A sudden increase in range as price leaves a compressed area.",
    "NO TRADE": "A deliberate decision to stand aside when no setup meets the "
                "criteria. It is a valid and expected output.",
}

# Ambiguous abbreviations named in the source discussion. Their meaning is not
# established from a reliable definition, so no expansion is invented.
UNVERIFIED: dict[str, str] = {
    "LP": "Abbreviation from the source discussion. Meaning not verified; "
          "possibly 'liquidity pool' but this is unconfirmed.",
    "MTB": "Abbreviation from the source discussion. Meaning not verified.",
    "BRB": "Abbreviation from the source discussion. Meaning not verified.",
    "PRB": "Abbreviation from the source discussion. Meaning not verified.",
    "RBR": "Abbreviation from the source discussion. Meaning not verified.",
    "RCLB": "Abbreviation from the source discussion. Meaning not verified.",
    "LIQV": "Abbreviation from the source discussion. Meaning not verified; "
            "possibly related to liquidity but unconfirmed.",
}


def glossary() -> dict:
    """Return the glossary, separated into verified and unverified terms."""
    return {
        "verified": dict(sorted(TERMS.items())),
        "unverified": dict(sorted(UNVERIFIED.items())),
        "note": ("Unverified abbreviations are preserved as-is. Their meaning is "
                 "not invented; a reliable definition is required before they "
                 "are used in code."),
    }


def define(term: str) -> str | None:
    """Look up a term, including the unverified set."""
    key = term.strip().upper()
    if key in TERMS:
        return TERMS[key]
    for k, v in TERMS.items():
        if k.lower() == term.strip().lower():
            return v
    if key in UNVERIFIED:
        return UNVERIFIED[key]
    return None
