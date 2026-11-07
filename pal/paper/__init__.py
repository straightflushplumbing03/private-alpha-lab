"""Paper trading package (simulation only — no broker interface)."""
from pal.paper.simulator import PaperExecution, PaperRunResult, PaperTrader

__all__ = ["PaperTrader", "PaperExecution", "PaperRunResult"]
