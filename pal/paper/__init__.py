"""Paper trading package.

Two clearly separated modes:

* **Historical replay** (:mod:`pal.paper.simulator`) — replays recorded bars,
  simulates fills, no network access.
* **Forward observation** (:mod:`pal.paper.forward`) — consumes a permitted
  market-data feed and records *hypothetical* signals. Never touches a broker.

Neither mode can submit a real order: no order-routing code exists.
"""
from pal.paper.forward import HYPOTHETICAL_LABEL, ForwardObservation, ForwardObserver
from pal.paper.simulator import PaperExecution, PaperRunResult, PaperTrader

__all__ = [
    "PaperTrader", "PaperExecution", "PaperRunResult",
    "ForwardObserver", "ForwardObservation", "HYPOTHETICAL_LABEL",
]

