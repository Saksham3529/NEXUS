"""
NEXUS PAPER TRADING - a realistic virtual trading simulator.

WHAT THIS IS
------------
A learning environment. You are given Rs 1,00,000 of virtual money, you take
positions against real market prices fetched from NEXUS's existing provider, and
the bookkeeping is exact: cash, cost basis, weighted average entry, transaction
charges, slippage, realised and unrealised P/L. A loss is accounted for by the
same code path, with the same arithmetic, as a gain.

WHAT THIS IS NOT
----------------
Not a broker. Not a Demat account. Not a payment system. Not advice.

    - There is NO broker API anywhere in this package.
    - There is NO exchange route, NO order gateway, NO authentication to anything.
    - There is NO deposit, NO withdrawal and NO way to move virtual money anywhere.
    - There is NO code path that can settle, deliver or transfer anything.

If you read `paper/broker.py` and find a network import, something has gone badly
wrong, because there isn't one. `tests/test_paper.py` asserts that.

SIMULATED, AND LABELLED AS SUCH
-------------------------------
Execution prices are simulated. Charges are modelled from Indian published rates
(`data/costs.py`), and slippage is an explicitly stated adverse-fill assumption.
These are a *model*, not a broker's contract note. Every assumption used for a
fill is stored on the trade, so a trade from last week still shows the numbers it
was actually executed under.

The prices are NOT simulated. They come from the real provider, labelled with the
real freshness: LIVE, DELAYED, CACHED, MARKET CLOSED or DATA UNAVAILABLE. A cached
price is never presented as a live one.

NOTHING HERE IS A GUARANTEE. A simulator cannot promise an outcome, and NEXUS does
not.
"""

from paper.broker import (
    PaperOrderRejected,
    OrderTicket,
    ReferencePrice,
    SimulationAssumptions,
    SimulationBroker,
    mark_to_market,
)

__all__ = [
    "PaperOrderRejected",
    "OrderTicket",
    "ReferencePrice",
    "SimulationAssumptions",
    "SimulationBroker",
    "mark_to_market",
]