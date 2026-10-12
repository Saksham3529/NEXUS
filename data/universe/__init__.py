"""
THE STOCK UNIVERSE
===================

NEXUS's own list of what is actually listed on the NSE and BSE, built from the
exchanges' official security masters rather than from a hardcoded list.

WHAT LIVES HERE
---------------
    model.py       one Listing per exchange listing, with listing status kept
                   strictly separate from market-data availability
    parsers.py     pure bytes -> Listing, for the real NSE and BSE formats
    search.py      indexing and ranked search over the whole universe
    store.py       atomic local persistence
    sources.py     the ONLY file that touches the network
    importer.py    fetch -> parse -> dedupe -> validate -> replace, plus the
                   measured coverage report
    resolver.py    the one canonical resolver every feature uses

THE ONE RULE
------------
A security that is LISTED but that NEXUS's market-data provider cannot price is
still listed, and NEXUS says so. It never reports a real company as non-existent
because a third-party feed came up empty, and it never invents a symbol, an ISIN, a
scrip code or a trading status to fill a gap.
"""

from data.universe.model import (
    CATEGORY_ETF,
    CATEGORY_FUND,
    CATEGORY_ORDINARY,
    CATEGORY_REIT,
    CATEGORY_SLB,
    CATEGORY_SME,
    CATEGORY_WARRANT,
    DATA_AVAILABLE,
    DATA_CACHED,
    DATA_DELAYED,
    DATA_INSUFFICIENT_HISTORY,
    DATA_UNAVAILABLE,
    DATA_UNVERIFIED,
    Listing,
    Universe,
    UniverseError,
)
from data.universe.resolver import (
    current_universe,
    resolve,
    suggest_for,
    universe_status,
)
from data.universe.search import DEFAULT_LIMIT, search

__all__ = [
    "CATEGORY_ETF",
    "CATEGORY_FUND",
    "CATEGORY_ORDINARY",
    "CATEGORY_REIT",
    "CATEGORY_SLB",
    "CATEGORY_SME",
    "CATEGORY_WARRANT",
    "DATA_AVAILABLE",
    "DATA_CACHED",
    "DATA_DELAYED",
    "DATA_INSUFFICIENT_HISTORY",
    "DATA_UNAVAILABLE",
    "DATA_UNVERIFIED",
    "DEFAULT_LIMIT",
    "Listing",
    "Universe",
    "UniverseError",
    "current_universe",
    "resolve",
    "search",
    "suggest_for",
    "universe_status",
]