"""Strategy package: specs, predefined hypotheses and the version registry."""
from pal.strategies.library import library
from pal.strategies.registry import StrategyRegistry
from pal.strategies.spec import Condition, StrategySpec

__all__ = ["StrategySpec", "Condition", "StrategyRegistry", "library"]
