"""
PROVIDER COVERAGE - measuring what the market-data provider can actually price.

WHY THIS IS SEPARATE AND EXPLICIT
---------------------------------
"Listed" and "the provider has data for it" are different facts, and conflating
them is how a stock directory ends up lying. A company can be trading on the
exchange every day while NEXUS's chosen provider - a free, unofficial feed - has
nothing for it, which is the normal case for thinly-traded and SME names.

So the security master records only what the EXCHANGE says, and this module
measures the rest - once, on request, never during a search.

WHAT IT RECORDS, AND WHAT IT DOES NOT
------------------------------------
It sets `provider_confirmed` on listings the provider returned a price for. It does
NOT remove a listing the provider could not price. The stock stays listed, stays
searchable, and reports `data_status: unavailable` when something actually tries to
use it. That is the difference between "this company is not listed" - which would be
a lie about a real company - and "NEXUS cannot price this one".

NO PRICES ARE STORED. Only the fact that a price was obtainable. A figure written
into the security master would go stale immediately and would then be reported as
though it were current.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class VerifyOutcome:
    """The result of one provider-coverage run."""

    checked: int = 0
    available: int = 0
    unavailable: int = 0
    errors: list = field(default_factory=list)
    unverified_remainder: int = 0
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(
        timespec="seconds"))
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "checked": self.checked,
            "available": self.available,
            "unavailable": self.unavailable,
            "error_count": len(self.errors),
            "errors": self.errors[:40],
            "errors_truncated": len(self.errors) > 40,
            "unverified_remainder": self.unverified_remainder,
            "at": self.at,
            "note": self.note,
        }


def verify_listings(universe, *, limit: int = 40, provider=None) -> VerifyOutcome:
    """
    Probe up to `limit` listings and record which ones the provider can price.

    Unconfirmed listings are probed FIRST, because the confirmed ones are already
    known to work and re-checking them would produce a number that means nothing.
    On a run where everything is confirmed this reports nothing and changes nothing.

    Failures are counted and reported, never raised past the caller: a provider
    outage should leave the universe as it was and say so, not break the endpoint.
    """
    outcome = VerifyOutcome()
    pending = [listing for listing in universe.listings if not listing.provider_confirmed]
    outcome.unverified_remainder = max(0, len(pending) - limit)
    batch = pending[:max(1, int(limit))]

    if provider is None:
        from web.api import _provider
        provider = _provider()

    for listing in batch:
        outcome.checked += 1
        try:
            quote = provider.get_quote(listing.symbol, listing.exchange)
        except Exception as exc:  # noqa: BLE001 - one failure is not the run's
            outcome.unavailable += 1
            if len(outcome.errors) < 60:
                outcome.errors.append({
                    "symbol": listing.symbol, "exchange": listing.exchange,
                    "isin": listing.isin, "name": listing.name,
                    "reason": f"{type(exc).__name__}: {str(exc)[:160]}",
                })
            continue

        price = getattr(quote, "price", None)
        if price is None or not _usable(price):
            outcome.unavailable += 1
            if len(outcome.errors) < 60:
                outcome.errors.append({
                    "symbol": listing.symbol, "exchange": listing.exchange,
                    "isin": listing.isin, "name": listing.name,
                    "reason": "the provider returned no usable price",
                })
            continue

        # The mapping is confirmed, and the conventional provider ticker is now a
        # KNOWN ticker rather than an assumed one.
        _confirm(listing, quote)
        outcome.available += 1

    outcome.note = (
        f"Checked {outcome.checked} of {len(pending)} unconfirmed listings: "
        f"{outcome.available} priced, {outcome.unavailable} not. "
        + (f"{outcome.unverified_remainder} still unverified - run again to "
           f"continue." if outcome.unverified_remainder else
           "Every listing has been checked."))
    return outcome


def _confirm(listing, quote) -> None:
    """
    Record that a listing's provider mapping is real.

    `Listing` is a frozen dataclass, so the two fields are written through
    `object.__setattr__` - the same pattern `store/state.py` uses for its frozen
    records. The PRICE is deliberately not stored: a figure written into a security
    master would be stale within the hour and would then be reported as though it
    were current, which is the exact failure this module exists to avoid.
    """
    object.__setattr__(listing, "provider_confirmed", True)
    ticker = getattr(quote, "provider_symbol", None)
    if ticker:
        object.__setattr__(listing, "provider_symbol", str(ticker))


def _usable(price) -> bool:
    try:
        value = float(price)
    except (TypeError, ValueError):
        return False
    return value == value and value not in (float("inf"), float("-inf")) and value > 0