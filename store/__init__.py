"""
STORE
=====
User state: the watchlist and the open-portfolio book.

Separate from `data/` because `storage/` - the directory this reads and writes -
is the runtime state directory, and putting code in it would recreate the
collision Phase 1 removed.

Read the module docstring in `store/state.py` for why corrupt files are moved
aside rather than treated as empty, and for why there is no broker connection.
"""

from store.state import (
    MAX_POSITIONS,
    MAX_WATCHLIST,
    POSITIONS_FILE,
    SCHEMA_VERSION,
    WATCHLIST_FILE,
    Position,
    StateError,
    StateStore,
    WatchItem,
    get_store,
    reset_store,
)

__all__ = [
    "MAX_POSITIONS",
    "MAX_WATCHLIST",
    "POSITIONS_FILE",
    "SCHEMA_VERSION",
    "WATCHLIST_FILE",
    "Position",
    "StateError",
    "StateStore",
    "WatchItem",
    "get_store",
    "reset_store",
]