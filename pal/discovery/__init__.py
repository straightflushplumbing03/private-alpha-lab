"""Pattern discovery package."""
from pal.discovery.engine import DiscoveryEngine, generate_combination_candidates
from pal.discovery.patterns import (
    ComboSignal,
    FeatureSignal,
    compare_single_vs_combo,
    discover_combinations,
    discover_single_features,
    forward_returns,
)

__all__ = [
    "DiscoveryEngine", "generate_combination_candidates",
    "discover_single_features", "discover_combinations",
    "compare_single_vs_combo", "forward_returns",
    "FeatureSignal", "ComboSignal",
]
