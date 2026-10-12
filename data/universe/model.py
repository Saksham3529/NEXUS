"""
THE STOCK MASTER - the data model.

One `Listing` is one security ON ONE EXCHANGE. That is the unit everything else is
built on, and keeping it that way is what stops two separate mistakes:

  1. Merging two different companies because their names look alike. "Vedanta
     Limited", "Vedanta Aluminium Metal Limited", "Vedanta Iron and Steel Limited"
     and "Vedanta Power Limited" are four distinct securities that happen to share
     a word. ISIN is the only thing that identifies a security, and only within a
     source that actually supplies it.

  2. Losing the exchange. NSE's `TCS` and BSE's scrip `532540` are the same
     security with one ISIN, but they are DIFFERENT listings with DIFFERENT
     provider tickers. A model that stored one row per company would have to invent
     a way to say which one was meant.

So: `Security` groups by ISIN for display, `Listing` is what you actually trade,
and a dual-listed company shows one row with an NSE + BSE badge that expands to two
selectable listings.

LISTING STATUS AND DATA AVAILABILITY ARE DIFFERENT THINGS
--------------------------------------------------------
They live in different fields and are never derived from one another.

A company can be listed and trading on the exchange while the market-data provider
NEXUS happens to use has nothing for it. That is overwhelmingly the common case for
SME and thinly-traded names. Calling such a stock "does not exist" because a
provider query 404'd is the single most misleading thing this layer could do, and
the `data_status` field exists specifically to stop it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import config as cfg
from data.symbols import EXCHANGE_BSE, EXCHANGE_NSE, YF_SUFFIX

# ---------------------------------------------------------------------------
# Instrument categories
# ---------------------------------------------------------------------------
# The ordinary-stock search returns ORDINARY only. Debt, mutual funds, warrants,
# ETFs, REITs and SLBs are deliberately NOT in it: searching for a stock must never
# return a bond or a unit trust, and a fund whose "price" is a NAV is not a trade.
#
# They get their own categories so that IF NEXUS ever supports them, they can be
# searched deliberately instead of contaminating an equity search.
CATEGORY_ORDINARY = "ordinary"
CATEGORY_SME = "sme"
CATEGORY_DEBT = "debt"
CATEGORY_FUND = "fund"
CATEGORY_WARRANT = "warrant"
CATEGORY_SLB = "slb"
CATEGORY_ETF = "etf"
CATEGORY_REIT = "reit"

ALL_CATEGORIES = (CATEGORY_ORDINARY, CATEGORY_SME, CATEGORY_DEBT, CATEGORY_FUND,
                  CATEGORY_WARRANT, CATEGORY_SLB, CATEGORY_ETF, CATEGORY_REIT)

#: The categories an ordinary stock search will return.
DEFAULT_CATEGORIES = (CATEGORY_ORDINARY, CATEGORY_SME)

#: NSE series that are ordinary shares. Anything else in the file - debt series
#: like IL and BM, ETFs like MERRISEC, SLBs like M&B - is left out of the equity
#: search on purpose. `EQ`, `BE` and `BZ` are all share series; `BE`/`BZ` differ
#: only in which trading segment they sit in, not in what they are.
NSE_EQUITY_SERIES = ("EQ", "BE", "BZ")
#: SME series on NSE. Declared even though the accessible NSE equity master carries
#: none, so a future or manually-supplied file that has them is handled correctly
#: instead of being silently misfiled as mainboard.
NSE_SME_SERIES = ("SM", "SMST")

# ---------------------------------------------------------------------------
# Listing status - what the EXCHANGE says
# ---------------------------------------------------------------------------
# Deliberately does NOT include "active". Where a source supplies no status, the
# field is None and `listing_status_source` records that nobody said. Inventing
# "ACTIVE" from a file that has no status column would be fabricating a fact about
# a real company, and it is the sort of fact nobody would notice being wrong until
# it mattered.
STATUS_ACTIVE = "active"
STATUS_SUSPENDED = "suspended"
STATUS_RESTRICTED = "restricted"
LISTING_STATUSES = (STATUS_ACTIVE, STATUS_SUSPENDED, STATUS_RESTRICTED)

# ---------------------------------------------------------------------------
# Data status - what the PROVIDER says
# ---------------------------------------------------------------------------
# This is the existing `analysis.verdict` vocabulary, reused rather than reinvented
# so one word means one thing across the whole application.
DATA_AVAILABLE = "available"
DATA_DELAYED = "delayed"
DATA_CACHED = "cached"
DATA_UNAVAILABLE = "unavailable"
DATA_UNVERIFIED = "unverified"      # never probed; no claim is being made
DATA_INSUFFICIENT_HISTORY = "insufficient_history"

DATA_STATES = (DATA_AVAILABLE, DATA_DELAYED, DATA_CACHED, DATA_UNAVAILABLE,
               DATA_UNVERIFIED, DATA_INSUFFICIENT_HISTORY)


@dataclass(frozen=True)
class Listing:
    """
    One security as listed on one exchange.

    Every identifier is kept in the form the EXCHANGE uses. A provider ticker is
    stored separately, in `provider_symbol`, because it is a different thing in a
    different namespace: `TCS` is what a human types, `TCS.NS` is what the current
    provider happens to want. Conflating them is how "RELIANCE" quietly becomes a
    delisted ticker.

    Optional fields are Optional and default to None. None means "the source did not
    supply this", which is a fact. A made-up scrip code or a guessed ISIN is not a
    fact, and there is no code path that produces one.
    """

    exchange: str                     # "NSE" or "BSE"
    symbol: str                       # NSE trading symbol, or the BSE scrip code
    name: str                         # company / security name as the source gives it
    isin: Optional[str] = None       # the cross-exchange identity
    series: Optional[str] = None      # NSE series: EQ, BE, BZ, SM...
    scrip_code: Optional[str] = None  # BSE scrip code, e.g. "532540"
    instrument_code: Optional[str] = None   # BSE scrip_id / instrument symbol
    security_type: str = "equity"     # the source's own instrument label, lowercased
    category: str = CATEGORY_ORDINARY
    listing_status: Optional[str] = None
    #: Which file established `listing_status`. None when nobody said.
    listing_status_source: Optional[str] = None
    face_value: Optional[float] = None
    lot_size: Optional[int] = None
    industry: Optional[str] = None
    #: The provider ticker, ONLY when it has been confirmed to exist. A generated
    #: guess is stored as None - see `provider_confirmed`.
    provider_symbol: Optional[str] = None
    #: True only after a real request to the provider returned data for it. An
    #: unconfirmed mapping is still SHOWN (with `.NS`/`.BO` appended, because that
    #: is the convention) but is labelled as a mapping rather than a fact.
    provider_confirmed: bool = False
    source_file: str = ""
    source_date: str = ""

    # -- identity ---------------------------------------------------------
    @property
    def key(self) -> str:
        """The canonical identity of this LISTING: exchange plus its own symbol."""
        return f"{self.exchange}:{self.symbol}"

    @property
    def display_code(self) -> str:
        """What to show as "the ticker" - a BSE scrip code reads better as a code."""
        return self.scrip_code or self.symbol

    @property
    def security_key(self) -> str:
        """
        The cross-exchange identity.

        Prefers the ISIN, which is the only identifier that genuinely identifies a
        security across exchanges. Falls back to the listing key when the source
        supplied no ISIN, because those securities are real and must remain
        searchable - they are simply not known to be the same as anything else.
        """
        return f"isin:{self.isin}" if self.isin else f"listing:{self.key}"

    @property
    def exchanges(self) -> str:
        return self.exchange

    def provider_ticker(self) -> str:
        """
        The ticker to hand the provider, confirmed or conventional.

        Never raises and never invents an identifier the exchange did not give:
        an absent symbol simply produces an absent ticker.
        """
        if self.provider_symbol:
            return self.provider_symbol
        if self.symbol:
            return f"{self.symbol}{YF_SUFFIX.get(self.exchange, '')}"
        return ""

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "exchange": self.exchange,
            "symbol": self.symbol,
            "name": self.name,
            "isin": self.isin,
            "series": self.series,
            "scrip_code": self.scrip_code,
            "instrument_code": self.instrument_code,
            "security_type": self.security_type,
            "category": self.category,
            "listing_status": self.listing_status,
            "listing_status_source": self.listing_status_source,
            "face_value": self.face_value,
            "lot_size": self.lot_size,
            "industry": self.industry,
            "provider_symbol": self.provider_symbol,
            "provider_ticker": self.provider_ticker(),
            "provider_confirmed": self.provider_confirmed,
            "source_file": self.source_file,
            "source_date": self.source_date,
        }

    @classmethod
    def merge_missing(cls, first: "Listing", second: "Listing") -> "Listing":
        """
        Two rows for the SAME listing: keep `first`, borrow anything it lacks.

        Used when one file lists a security twice. `first` wins every field it has,
        because NEXUS is not in a position to decide which of two contradictory
        rows is correct, and quietly preferring the second one would rewrite the
        record without saying so. Only absent fields are filled - a real value is
        never overwritten by another real value.
        """
        def pick(name):
            mine = getattr(first, name)
            theirs = getattr(second, name)
            return mine if mine not in (None, "") else theirs

        return cls(
            exchange=first.exchange,
            symbol=first.symbol,
            name=first.name or second.name,
            isin=pick("isin"),
            series=pick("series"),
            scrip_code=pick("scrip_code"),
            instrument_code=pick("instrument_code"),
            security_type=first.security_type or second.security_type,
            category=first.category or second.category,
            listing_status=pick("listing_status"),
            listing_status_source=pick("listing_status_source"),
            face_value=pick("face_value"),
            lot_size=pick("lot_size"),
            industry=pick("industry"),
            provider_symbol=pick("provider_symbol"),
            provider_confirmed=bool(first.provider_confirmed
                                    or second.provider_confirmed),
            source_file=first.source_file or second.source_file,
            source_date=first.source_date or second.source_date,
        )

    @classmethod
    def from_dict(cls, raw: dict) -> "Listing":
        """Rebuild from the stored form, tolerating a record written by an older build."""
        return cls(
            exchange=str(raw.get("exchange", EXCHANGE_NSE)).upper(),
            symbol=str(raw.get("symbol", "")).strip(),
            name=str(raw.get("name", "")).strip(),
            isin=_clean_isin(raw.get("isin")),
            series=(str(raw["series"]).strip().upper()
                    if raw.get("series") else None),
            scrip_code=(str(raw["scrip_code"]).strip()
                        if raw.get("scrip_code") else None),
            instrument_code=(str(raw["instrument_code"]).strip()
                             if raw.get("instrument_code") else None),
            security_type=str(raw.get("security_type") or "equity").lower(),
            category=str(raw.get("category") or CATEGORY_ORDINARY).lower(),
            listing_status=(str(raw["listing_status"]).strip().lower()
                            if raw.get("listing_status") else None),
            listing_status_source=(str(raw["listing_status_source"]).strip()
                                  if raw.get("listing_status_source") else None),
            face_value=_to_float(raw.get("face_value")),
            lot_size=_to_int(raw.get("lot_size")),
            industry=(str(raw["industry"]).strip() if raw.get("industry") else None),
            provider_symbol=(str(raw["provider_symbol"]).strip()
                             if raw.get("provider_symbol") else None),
            provider_confirmed=bool(raw.get("provider_confirmed", False)),
            source_file=str(raw.get("source_file") or ""),
            source_date=str(raw.get("source_date") or ""),
        )


@dataclass
class Universe:
    """
    The loaded stock master, plus everything about where it came from.

    `listings` is the flat list, one row per exchange listing. The indexes are built
    once at load time and are the reason search stays fast: a substring scan over
    7,700 records on every keystroke would be wasteful, and 7,700 records is small
    enough that a scan would in fact be fine - but the indexes also make the exact
    lookups that dominate real use (symbol, ISIN, scrip) O(1).
    """

    listings: list = field(default_factory=list)
    #: filename -> ISO date from the source, when the source supplied one
    source_dates: dict = field(default_factory=dict)
    source_files: dict = field(default_factory=dict)
    last_refresh: str = ""
    last_attempt: str = ""
    last_error: str = ""
    #: schema version, so a future format change can be detected rather than
    #: misread. Mirrors store/state.py's approach.
    version: int = cfg.UNIVERSE_SCHEMA_VERSION

    # ---------------------------------------------------------------- indexes
    def __post_init__(self):
        self._by_key: dict = {}
        self._by_isin: dict = {}
        self._by_symbol: dict = {}
        self._by_scrip: dict = {}
        self._by_instrument: dict = {}
        self._search_text: list = []
        self._reindex()

    def _reindex(self) -> None:
        self._by_key = {}
        self._by_isin = {}
        self._by_symbol = {}
        self._by_scrip = {}
        self._by_instrument = {}
        for listing in self.listings:
            self._by_key[listing.key] = listing
            if listing.isin:
                self._by_isin.setdefault(listing.isin, []).append(listing)
            # Both exchanges register the bare symbol, so "TCS" finds the NSE row
            # and "532540" finds the BSE row, without either shadowing the other.
            if listing.symbol:
                self._by_symbol.setdefault(listing.symbol.upper(), []).append(listing)
            if listing.scrip_code:
                self._by_scrip.setdefault(listing.scrip_code, []).append(listing)
            if listing.instrument_code:
                self._by_instrument.setdefault(
                    listing.instrument_code.upper(), []).append(listing)
        from data.universe.search import build_search_fields, build_search_text
        # `_search_text` is one string per listing, used for suggestion scanning.
        self._search_text = [build_search_text(listing) for listing in self.listings]
        # `_search_fields` is the PRE-NORMALISED form: identifier tokens and the
        # name, already folded and stripped.
        #
        # This is a performance decision with a measurable cause. Folding a string
        # means a Unicode normalisation pass and a regex substitution, and `_score`
        # used to do that for four identifiers plus the name on EVERY listing for
        # EVERY keystroke: 8,921 listings x 5 folds = ~45,000 Unicode passes per
        # character typed. That measured at roughly half a second per keystroke,
        # which is unusable in a search box.
        #
        # Done once at index time instead, a scan is a few string comparisons over
        # data that is already in memory.
        self._search_fields = [build_search_fields(listing) for listing in self.listings]

    # ---------------------------------------------------------------- counts
    def count(self, *, exchange: Optional[str] = None, category: Optional[str] = None,
              listing_status: Optional[str] = None) -> int:
        total = 0
        for listing in self.listings:
            if exchange and listing.exchange != exchange.upper():
                continue
            if category and listing.category != category.lower():
                continue
            if listing_status and listing.listing_status != listing_status.lower():
                continue
            total += 1
        return total

    @property
    def securities(self) -> int:
        """Distinct securities, by ISIN where the source supplied one."""
        return len({listing.security_key for listing in self.listings})

    @property
    def dual_listed(self) -> int:
        """Securities that appear on more than one exchange."""
        grouped: dict = {}
        for listing in self.listings:
            grouped.setdefault(listing.security_key, set()).add(listing.exchange)
        return sum(1 for exchanges in grouped.values() if len(exchanges) > 1)

    def provider_confirmed_count(self) -> int:
        return sum(1 for listing in self.listings if listing.provider_confirmed)

    # ------------------------------------------------------------- accessors
    def listing(self, exchange: str, symbol: str) -> Optional[Listing]:
        return self._by_key.get(f"{str(exchange).upper()}:{str(symbol).strip()}")

    def by_symbol(self, symbol: str) -> list:
        return list(self._by_symbol.get(str(symbol).strip().upper(), ()))

    def by_isin(self, isin: str) -> list:
        cleaned = _clean_isin(isin)
        return list(self._by_isin.get(cleaned, ())) if cleaned else []

    def by_scrip(self, scrip_code: str) -> list:
        return list(self._by_scrip.get(str(scrip_code).strip(), ()))

    def by_instrument(self, code: str) -> list:
        return list(self._by_instrument.get(str(code).strip().upper(), ()))

    def listings_for(self, security_key: str) -> list:
        return [listing for listing in self.listings
                if listing.security_key == security_key]

    def text_at(self, index: int) -> str:
        return self._search_text[index]

    def fields_at(self, index: int) -> tuple:
        """
        The pre-normalised search fields for one listing.

        Returns `(identifiers, name, name_without_suffixes)`, where `identifiers` is
        a list of `(token, weight)` - weight preserving the symbol > scrip code >
        instrument code > ISIN preference among equal tiers.
        """
        return self._search_fields[index]

    def __len__(self) -> int:
        return len(self.listings)

    # ------------------------------------------------------------ serialising
    def as_dict(self) -> dict:
        return {
            "version": self.version,
            "last_refresh": self.last_refresh,
            "last_attempt": self.last_attempt,
            "last_error": self.last_error,
            "source_dates": dict(self.source_dates),
            "source_files": dict(self.source_files),
            "listings": [listing.as_dict() for listing in self.listings],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Universe":
        if not isinstance(raw, dict):
            raise UniverseError(
                f"The saved universe must be an object, got {type(raw).__name__}.")
        version = raw.get("version")
        if version != cfg.UNIVERSE_SCHEMA_VERSION:
            raise UniverseError(
                f"The saved universe was written by a different build of NEXUS "
                f"(found version {version!r}, expected "
                f"{cfg.UNIVERSE_SCHEMA_VERSION!r}).",
                hint="Refresh the stock universe to rebuild it, or move the file "
                     "aside. Nothing has been discarded.")
        listings = []
        for index, item in enumerate(raw.get("listings") or []):
            try:
                listings.append(Listing.from_dict(item))
            except (TypeError, ValueError) as exc:
                raise UniverseError(
                    f"Listing {index + 1} in the saved universe is unreadable: {exc}",
                    hint="Refresh the stock universe to rebuild it.") from exc
        return cls(
            listings=listings,
            source_dates=dict(raw.get("source_dates") or {}),
            source_files=dict(raw.get("source_files") or {}),
            last_refresh=str(raw.get("last_refresh") or ""),
            last_attempt=str(raw.get("last_attempt") or ""),
            last_error=str(raw.get("last_error") or ""),
            version=cfg.UNIVERSE_SCHEMA_VERSION,
        )


class UniverseError(Exception):
    """An import, load or refresh failure the user needs to be told about."""

    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


# ---------------------------------------------------------------------------
def _clean_isin(value) -> Optional[str]:
    """
    Normalise an ISIN, or return None.

    An ISIN is 12 characters: two country letters, nine alphanumeric, one check
    digit. The check digit is verified in `validate_isin` at import time; here the
    job is only to strip whitespace and separators a spreadsheet may have left in.

    Anything that is not 12 usable characters returns None rather than a truncated
    string. A half-ISIN is worse than no ISIN: it would group two unrelated
    securities under one identity.
    """
    if value is None:
        return None
    text = str(value).strip().upper().replace(" ", "").replace("-", "")
    if not text or not text.isalnum():
        return None
    return text if len(text) == 12 else None


def _to_float(value) -> Optional[float]:
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _to_int(value) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError, AttributeError):
        return None