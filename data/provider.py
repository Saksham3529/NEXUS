"""
MARKET DATA PROVIDER ABSTRACTION
================================
The contract every data source implements, and the only thing the analysis
engine is ever allowed to depend on.

WHY THIS INTERFACE EXISTS
-------------------------
No exchange offers a free public market-data API, and no single source is
reliable forever. yfinance may rate-limit or change shape; a broker feed may
require a paid terminal; a licensed vendor may be the only legal option for
certain instruments.

If the engine called yfinance directly, every one of those outcomes would mean
rewriting the engine. So the engine depends on *this* interface, and swapping
the entire data source becomes a one-line change in config plus one new file.

THE ENGINE MUST NOT
    import yfinance, requests, curl_cffi, or anything that talks to a network.
    If it does, the abstraction has leaked and a provider swap will break the
    analysis in ways that are tedious to find.

WHAT A PROVIDER MAY AND MAY NOT DO
----------------------------------
May:  return real data, raise a typed ProviderError, return a partial result
      with explicit notes about what was missing.
May not: invent, interpolate or default a financial value. A provider that
      cannot supply ROCE returns MISSING, not 0.

CAPABILITIES ARE PART OF THE CONTRACT
------------------------------------
Providers are honest about what they actually cover. `yfinance` returns prices
reliably but fundamentals patchily, and no free source gives intraday depth for
a full trading day. The analysis modules read `capabilities` and refuse to
answer questions a source cannot support, instead of quietly producing a
confident-looking wrong answer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from data.models import Fundamentals, MarketContext, Quote


# ---------------------------------------------------------------------------
# Capabilities
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Capabilities:
    """
    What this provider can actually do.

    Values are one of:
        "yes"     - dependable
        "partial" - often incomplete, spotty across symbols
        "no"      - not available from this source
    """

    quotes: str = "yes"
    daily_history: str = "yes"
    intraday_history: str = "yes"
    fundamentals: str = "no"
    indices: str = "yes"
    #: How far back intraday bars go, in days.
    intraday_lookback_days: int = 60
    notes: str = ""

    def supports(self, what: str) -> bool:
        """True unless the capability is absent."""
        return getattr(self, what, "no") != "no"


# ---------------------------------------------------------------------------
# Abstract provider
# ---------------------------------------------------------------------------
class MarketDataProvider(ABC):
    """
    Base class for every market data source.

    Implementations must:
      * raise a typed `ProviderError` subclass for every failure mode,
      * never fabricate a value,
      * never let an exception escape that is not a ProviderError.
    """

    #: Short identifier used in config and in the `Quote.source` field.
    name: str = "abstract"

    #: What this provider covers. Subclasses must override.
    capabilities: Capabilities = Capabilities()

    # ------------------------------------------------------------------
    # Required
    # ------------------------------------------------------------------
    @abstractmethod
    def get_quote(self, symbol: str, exchange: str = "NSE") -> Quote:
        """
        Latest available price for one instrument.

        Raises:
            InvalidSymbol:      the symbol is malformed or unknown.
            NetworkUnavailable: could not reach the source.
            RateLimited:        the source is throttling us.
            DataUnavailable:    no price exists for this symbol right now.
        """

    @abstractmethod
    def get_history(
        self,
        symbol: str,
        exchange: str = "NSE",
        interval: str = "1d",
        period: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Historical OHLCV bars, ascending by time.

        Returns:
            A frame with lowercase columns `open`, `high`, `low`, `close`,
            `volume`; a DatetimeIndex; and only rows where price data existed.

            An empty frame is returned when the symbol is valid but the range
            holds no trading days - for example a weekend, or a market holiday.
            That is not an error; it is the honest answer. Raise
            `DataUnavailable` only when the request itself was unsatisfiable.

        Exactly one of `period` or `start`/`end` should be given.

        Raises:
            InvalidSymbol:  malformed or unknown symbol.
            DataUnavailable: the requested range cannot be served.
            RateLimited / NetworkUnavailable / OfflineMode: as above.
        """

    @abstractmethod
    def get_fundamentals(self, symbol: str, exchange: str = "NSE") -> Fundamentals:
        """
        Financial figures for one company.

        Implementations MUST return a `Fundamentals` even when almost nothing
        is known - populated with `MISSING` metrics and an honest
        `coverage_pct`. An exception means "the lookup itself failed", which is
        a different statement from "this company has no ROCE".
        """

    @abstractmethod
    def get_market_context(self, symbols: Optional[list[str]] = None) -> MarketContext:
        """
        State of the broader market.

        Args:
            symbols: index symbols to include. Defaults to NIFTY 50 and SENSEX.

        Never raises for an individual missing index. Record the gap in
        `MarketContext.notes` and carry on - a missing SENSEX must not cost the
        user their NIFTY reading.
        """

    # ------------------------------------------------------------------
    # Optional
    # ------------------------------------------------------------------
    def get_quotes(self, symbols: list[str], exchange: str = "NSE") -> dict[str, Quote | Exception]:
        """
        Several quotes at once. Used by the watchlist and portfolio screens.

        Returns:
            A mapping of ticker -> Quote, or ticker -> the ProviderError that
            occurred for it.

            Partial success is the normal case and is deliberately not an
            error. One dead symbol in a twenty-symbol watchlist must not blank
            the other nineteen; the UI shows what came back and marks what did
            not.

        The default implementation calls `get_quote` serially. Providers with a
        real batch endpoint should override it - but only if they do not
        multiply memory usage, which is why the default is not simply assumed
        to be wrong.
        """
        out: dict[str, Quote | Exception] = {}
        for ticker in symbols:
            try:
                out[ticker] = self.get_quote(ticker, exchange)
            except Exception as exc:  # noqa: BLE001 - per-symbol isolation is the point
                out[ticker] = exc
        return out

    def is_market_open(self) -> Optional[bool]:
        """
        Whether the market is currently open.

        Returns None when unknown, which is different from False and must not
        be rendered as "market closed". Free sources rarely publish a session
        state, and inferring one wrongly is worse than admitting ignorance.
        """
        return None

    def close(self) -> None:
        """Release any held resources. Optional."""

    # ------------------------------------------------------------------
    def describe(self) -> str:
        caps = self.capabilities
        return (
            f"{self.name}: quotes={caps.quotes} daily={caps.daily_history} "
            f"intraday={caps.intraday_history} fundamentals={caps.fundamentals}"
        )

    def __repr__(self) -> str:
        return f"<{self.describe()}>"