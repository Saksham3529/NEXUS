"""
PROVIDER ERRORS
===============
A small, closed hierarchy of things that can go wrong when asking for market
data.

WHY THESE EXIST AS TYPES RATHER THAN STRINGS
--------------------------------------------
The specification requires NEXUS to survive every one of these situations
without the whole application dying, and to tell the user something
understandable. That means the failure has to be *distinguishable* from
another failure - "the network is down" and "that symbol does not exist" and
"we were rate-limited" call for completely different responses:

    NetworkUnavailable  -> retry later, the analysis is still valid
    InvalidSymbol       -> fix your input, do not retry
    RateLimited         -> slow down, back off, use the cache
    DataUnavailable     -> the symbol is real but has no data for this request
    ProviderUnavailable -> the library is missing or the source is down

Collapsing these into one `Exception` forces the caller into `str(e)` and a
chain of substring guesses. Keeping them typed keeps the recovery logic honest.

Every one carries a message already phrased for a human, because it will end up
on screen. Exceptions that only make sense to a developer are worse than none.
"""

from __future__ import annotations


class ProviderError(Exception):
    """Base class for every market-data failure."""

    #: Short label suitable for a UI badge.
    kind = "provider_error"

    def __init__(self, message: str, *, symbol: str | None = None, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.symbol = symbol
        #: Optional next step for the user, kept separate from the message so
        #: callers can render it separately or omit it.
        self.hint = hint

    def as_dict(self) -> dict:
        return {"kind": self.kind, "message": self.message, "symbol": self.symbol, "hint": self.hint}


class NetworkUnavailable(ProviderError):
    """No connectivity, DNS failure, or the request timed out."""

    kind = "network_unavailable"


class InvalidSymbol(ProviderError):
    """The symbol is malformed, or the source does not list it."""

    kind = "invalid_symbol"


class RateLimited(ProviderError):
    """The source is throttling us. Back off; do not hammer it."""

    kind = "rate_limited"


class DataUnavailable(ProviderError):
    """
    The symbol is valid but has no data for this particular request.

    Distinct from InvalidSymbol on purpose. Asking for ten years of 1-minute
    bars is not a bad symbol - it is a request the source cannot fill, and the
    honest answer is "that history is not available", not "RELIANCE does not
    exist".
    """

    kind = "data_unavailable"


class ProviderUnavailable(ProviderError):
    """The provider itself is unusable - library missing, or source down."""

    kind = "provider_unavailable"


class OfflineMode(ProviderError):
    """A network call was attempted while OFFLINE_MODE is on."""

    kind = "offline"