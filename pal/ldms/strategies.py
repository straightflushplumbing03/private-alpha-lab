"""The three LDMS strategy variants and their ablation set.

Every variant is a declarative :class:`StrategySpec` over the ``ldms_*``
features, so it plugs into the existing discovery, backtest, validation and
paper-trading layers unchanged. Risk is structural where possible: the stop is
the swept extreme or the order-block/FVG boundary, and the target is the next
opposing liquidity pool, with a minimum planned reward/risk.

These are hypotheses. None is assumed to have an edge; the validation layer
decides. The ablation builder exists so the "with and without VWAP", "with and
without relative volume" and "OB-only versus FVG-only" comparisons required by
the research plan can be run as separate, individually versioned experiments.
"""
from __future__ import annotations

from pal.strategies.spec import Condition, StrategySpec

FAMILY_REVERSAL = "ldms_sweep_reversal"
FAMILY_CONTINUATION = "ldms_continuation"
FAMILY_COMPRESSION = "ldms_compression_expansion"

# Default minimum planned reward/risk. The brief asks for at least 2:1.
MIN_RR = 2.0


def _sweep_reversal(direction: int, *, vwap: bool = True, rvol: bool = True,
                    entry_model: str = "fvg", min_rr: float = MIN_RR,
                    asset_class: str = "equity") -> StrategySpec:
    """Strategy A — liquidity sweep reversal.

    Sweep of a confirmed swing extreme, reclaim, opposite displacement, a
    structure break, then a retracement into the resulting imbalance. Long
    example in the brief; short is the mirror.
    """
    long = direction > 0
    tag = "L" if long else "S"
    feat = {
        "sweep": f"ldms_sweep_{'bull' if long else 'bear'}_recent",
        "disp": f"ldms_displacement_{'up' if long else 'down'}_recent",
        "bos": f"ldms_bos_{'up' if long else 'down'}_recent",
        "fvg": f"ldms_in_fvg_{'bull' if long else 'bear'}",
        "ob": f"ldms_in_ob_{'bull' if long else 'bear'}",
        "stop": f"ldms_sweep_stop_{'bull' if long else 'bear'}",
        "target": f"ldms_target_{'up' if long else 'down'}",
    }
    entry = [
        Condition(feat["sweep"], "==", 1),
        Condition(feat["disp"], "==", 1),
        Condition(feat["bos"], "==", 1),
    ]
    if entry_model == "fvg":
        entry.append(Condition(feat["fvg"], "==", 1))
    elif entry_model == "ob":
        entry.append(Condition(feat["ob"], "==", 1))
    elif entry_model == "confluence":
        entry.append(Condition(feat["fvg"], "==", 1))
        entry.append(Condition(feat["ob"], "==", 1))
    else:
        raise ValueError(f"unknown entry_model: {entry_model}")
    if vwap:
        entry.append(Condition("vwap_deviation", ">" if long else "<", 0.0))
    if rvol:
        entry.append(Condition("rel_volume", ">=", 1.2))
    return StrategySpec(
        key=f"ldms_sweep_reversal_{tag}_{entry_model}"
            f"{'_vwap' if vwap else ''}{'_rvol' if rvol else ''}",
        direction=direction,
        family=FAMILY_REVERSAL,
        asset_class=asset_class,
        entry=entry,
        exit=[Condition(f"ldms_bos_{'down' if long else 'up'}_recent", "==", 1)],
        stop_feature=feat["stop"],
        target_feature=feat["target"],
        min_reward_risk=min_rr,
        max_hold_bars=60,
        description=(f"LDMS sweep reversal ({'long' if long else 'short'}), "
                     f"{entry_model} entry"
                     f"{' + VWAP' if vwap else ''}{' + RVOL' if rvol else ''}."),
        hypothesis=("A sweep of a confirmed swing extreme, followed by opposite "
                    "displacement and a structure break, then a retracement into "
                    "the resulting imbalance, continues in the displacement "
                    "direction with reward/risk of at least "
                    f"{min_rr:g}."),
    )


def _continuation(direction: int, *, vwap: bool = True, rvol: bool = True,
                  entry_model: str = "fvg", htf: bool = True,
                  min_rr: float = 1.5, asset_class: str = "equity") -> StrategySpec:
    """Strategy B — liquidity continuation.

    Established directional structure, price retracing into an imbalance or
    order block, then re-accelerating toward the next liquidity pool. This does
    not treat the liquidity event as a reversal.
    """
    long = direction > 0
    tag = "L" if long else "S"
    feat = {
        "bos": f"ldms_bos_{'up' if long else 'down'}_recent",
        "fvg": f"ldms_in_fvg_{'bull' if long else 'bear'}",
        "ob": f"ldms_in_ob_{'bull' if long else 'bear'}",
        "fvg_lo": f"ldms_fvg_{'bull' if long else 'bear'}_{'low' if long else 'high'}",
        "ob_lo": f"ldms_ob_{'bull' if long else 'bear'}_{'low' if long else 'high'}",
        "target": f"ldms_target_{'up' if long else 'down'}",
        "htf": f"ldms_htf_trend_{'up' if long else 'down'}",
    }
    entry = [Condition(feat["bos"], "==", 1)]
    if entry_model == "fvg":
        entry.append(Condition(feat["fvg"], "==", 1))
    elif entry_model == "ob":
        entry.append(Condition(feat["ob"], "==", 1))
    elif entry_model == "confluence":
        entry.append(Condition(feat["fvg"], "==", 1))
        entry.append(Condition(feat["ob"], "==", 1))
    else:
        raise ValueError(f"unknown entry_model: {entry_model}")
    if vwap:
        entry.append(Condition("vwap_deviation", ">" if long else "<", 0.0))
    if rvol:
        entry.append(Condition("rel_volume", ">=", 1.2))
    if htf:
        entry.append(Condition(feat["htf"], "==", 1))
    stop_feat = feat["fvg_lo"] if entry_model == "fvg" else feat["ob_lo"]
    return StrategySpec(
        key=f"ldms_continuation_{tag}_{entry_model}"
            f"{'_vwap' if vwap else ''}{'_rvol' if rvol else ''}"
            f"{'_htf' if htf else ''}",
        direction=direction,
        family=FAMILY_CONTINUATION,
        asset_class=asset_class,
        entry=entry,
        exit=[],
        stop_feature=stop_feat,
        target_feature=feat["target"],
        min_reward_risk=min_rr,
        max_hold_bars=60,
        description=(f"LDMS liquidity continuation ({'long' if long else 'short'}), "
                     f"{entry_model} retracement"
                     f"{' + VWAP' if vwap else ''}{' + RVOL' if rvol else ''}"
                     f"{' + HTF' if htf else ''}."),
        hypothesis=("After a break of structure, a retracement into the resulting "
                    "imbalance or order block continues toward the next opposing "
                    "liquidity pool rather than reversing."),
    )


def _compression_expansion(direction: int, *, vwap: bool = True, rvol: bool = True,
                           min_rr: float = MIN_RR,
                           asset_class: str = "equity") -> StrategySpec:
    """Strategy C — liquidity compression and expansion.

    Tight consolidation (compression), then an expansion bar that breaks
    structure, then a controlled retracement entry. It does not chase the
    extended candle: the entry waits for the retracement into the imbalance.
    """
    long = direction > 0
    tag = "L" if long else "S"
    feat = {
        "compression": "ldms_compression_recent",
        "expansion": "ldms_expansion_recent",
        "bos": f"ldms_bos_{'up' if long else 'down'}_recent",
        "fvg": f"ldms_in_fvg_{'bull' if long else 'bear'}",
        "fvg_lo": f"ldms_fvg_{'bull' if long else 'bear'}_{'low' if long else 'high'}",
        "target": f"ldms_target_{'up' if long else 'down'}",
    }
    entry = [
        Condition(feat["compression"], "==", 1),
        Condition(feat["expansion"], "==", 1),
        Condition(feat["bos"], "==", 1),
        Condition(feat["fvg"], "==", 1),
    ]
    if vwap:
        entry.append(Condition("vwap_deviation", ">" if long else "<", 0.0))
    if rvol:
        entry.append(Condition("rel_volume", ">=", 1.5))
    return StrategySpec(
        key=f"ldms_compression_expansion_{tag}"
            f"{'_vwap' if vwap else ''}{'_rvol' if rvol else ''}",
        direction=direction,
        family=FAMILY_COMPRESSION,
        asset_class=asset_class,
        entry=entry,
        exit=[],
        stop_feature=feat["fvg_lo"],
        target_feature=feat["target"],
        min_reward_risk=min_rr,
        max_hold_bars=60,
        description=(f"LDMS compression/expansion ({'long' if long else 'short'})"
                     f"{' + VWAP' if vwap else ''}{' + RVOL' if rvol else ''}."),
        hypothesis=("A breakout from a compressed range that breaks structure and "
                    "then retraces into its imbalance continues toward the next "
                    "liquidity pool, rather than failing back into the range."),
    )


def ldms_library(*, asset_class: str = "equity") -> dict[str, StrategySpec]:
    """The three LDMS families, long and short, at their base configuration."""
    specs = [
        _sweep_reversal(1, asset_class=asset_class),
        _sweep_reversal(-1, asset_class=asset_class),
        _continuation(1, asset_class=asset_class),
        _continuation(-1, asset_class=asset_class),
        _compression_expansion(1, asset_class=asset_class),
        _compression_expansion(-1, asset_class=asset_class),
    ]
    return {s.key: s for s in specs}


def ablation_variants(*, asset_class: str = "equity") -> list[StrategySpec]:
    """Named single-factor ablations for the required comparisons.

    Each ablation changes exactly one factor from the base variant so the effect
    of VWAP, relative volume, higher-timeframe alignment and the entry model
    (FVG versus OB versus confluence) can be measured independently.
    """
    out: list[StrategySpec] = []
    for direction in (1, -1):
        out.append(_sweep_reversal(direction, vwap=False, rvol=False,
                                   entry_model="fvg", asset_class=asset_class))
        out.append(_sweep_reversal(direction, vwap=True, rvol=False,
                                   entry_model="fvg", asset_class=asset_class))
        out.append(_sweep_reversal(direction, vwap=False, rvol=True,
                                   entry_model="fvg", asset_class=asset_class))
        out.append(_sweep_reversal(direction, entry_model="ob",
                                   asset_class=asset_class))
        out.append(_sweep_reversal(direction, entry_model="confluence",
                                   asset_class=asset_class))
        out.append(_continuation(direction, htf=False, asset_class=asset_class))
        out.append(_continuation(direction, entry_model="ob",
                                 asset_class=asset_class))
        out.append(_continuation(direction, entry_model="confluence",
                                 asset_class=asset_class))
        out.append(_continuation(direction, vwap=False, rvol=False,
                                 asset_class=asset_class))
        out.append(_compression_expansion(direction, vwap=False, rvol=False,
                                          asset_class=asset_class))
    # De-duplicate by key (some ablations coincide with the base config).
    seen: dict[str, StrategySpec] = {}
    for s in out:
        seen[s.key] = s
    return list(seen.values())
