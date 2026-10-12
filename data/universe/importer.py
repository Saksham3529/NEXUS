"""
IMPORT, VALIDATE, REPORT.

The order of operations matters and is not negotiable:

    fetch -> parse -> DEDUPE -> VALIDATE -> only then replace the saved master

Nothing is written until every check has passed. A refresh that fails at any point
leaves the previous universe exactly where it was, which is what keeps search
working while an exchange is unreachable.

VALIDATION IS DELIBERATELY STRICT, AND ALSO DELIBERATELY NOT STRICT
------------------------------------------------------------------
It refuses a master that is obviously not a security master - too few rows, no
identifiers at all, a single exchange missing - because serving that would show a
user a search box that silently cannot find TCS.

It does NOT refuse because a company looks unfamiliar, because a name looks similar
to another, or because a scrip code is not one NEXUS has seen before. Those would
be NEXUS second-guessing the exchange about which securities exist, and the whole
point of this layer is that the exchange decides.

THE COVERAGE REPORT IS MEASURED
------------------------------
Every number in it is counted from the loaded records. Nothing is hardcoded, and
the three genuine gaps - NSE SME, BSE SME, and an NSE trading-status column - are
reported as measured zeros with the reason attached, so a reader can tell "the
source has none of these" from "NEXUS did not look".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import config as cfg
from data.universe import parsers, sources
from data.universe.model import (
    CATEGORY_ORDINARY,
    CATEGORY_SME,
    EXCHANGE_BSE,
    EXCHANGE_NSE,
    LISTING_STATUSES,
    Listing,
    Universe,
    UniverseError,
)

#: Minimum listings a validated master must contain. Below this the import is
#: treated as broken rather than as a small exchange.
MIN_VALIDATED_LISTINGS = 500

#: An ISIN is 12 chars, the first two letters a country code, and the twelfth a
#: check digit. Verified with the standard Luhn-style weighted sum so a
#: transposed character is caught at import rather than silently grouping two
#: different securities under one identity.
_ISIN_SHAPE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def isin_checksum_ok(isin: str) -> bool:
    """
    Verify an ISIN's check digit.

    The letter values A=10..Z=35 are expanded to digits, then the whole string is
    weighted alternately by 1 and 2 from the right and must sum to a multiple of
    ten. An ISIN failing this is still STORED - the source gave it - but it is
    counted as a missing identifier rather than used to group listings.
    """
    if not isin or not _ISIN_SHAPE.match(isin):
        return False
    digits = []
    for char in isin:
        digits.extend(str(ord(char) - 55) if char.isalpha() else char)
    total = 0
    for position, digit in enumerate(reversed(digits[:-1])):
        value = int(digit)
        if position % 2 == 0:
            # Doubling, then REDUCING the product back to digits. Skipping the
            # reduction is the obvious mistake and it is a quiet one: it makes the
            # check wrong for every ISIN where doubling overflows 9, which is
            # 83% of a real NSE file. The failure mode is the worst kind - it
            # looks like corrupt source data rather than a bug.
            value *= 2
            value = value // 10 + value % 10
        total += value
    check = int(digits[-1])
    return (total + check) % 10 == 0


@dataclass
class ImportResult:
    """What one import did, in enough detail to be audited."""

    universe: Optional[Universe] = None
    added: int = 0
    replaced: bool = False
    rejected: list = field(default_factory=list)
    duplicates: int = 0
    source_dates: dict = field(default_factory=dict)
    source_files: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(
        timespec="seconds"))
    #: True when at least one exchange could not be read. A partial import is only
    #: ever saved when there was no previous master to protect.
    partial: bool = False
    partial_listings: int = 0
    #: Set when the import was refused. The previous master is untouched.
    error: str = ""
    hint: str = ""
    ok: bool = True

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "replaced": self.replaced,
            "partial": self.partial,
            "partial_listings": self.partial_listings,
            "added": self.added,
            "duplicates": self.duplicates,
            "rejected_count": len(self.rejected),
            "rejected": [{"row": row, "reason": reason, "identifier": ident}
                         for row, reason, ident in self.rejected[:50]],
            "rejected_truncated": len(self.rejected) > 50,
            "source_dates": dict(self.source_dates),
            "source_files": dict(self.source_files),
            "notes": list(self.notes),
            "at": self.at,
            "error": self.error,
            "hint": self.hint,
        }


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------
def refresh_from_official(*, timeout: int = 90, directory=None) -> ImportResult:
    """
    Download and import both exchanges' security masters.

    Failures are returned as an `ImportResult` with `ok: False` rather than raised,
    so the caller shows the reason and keeps the previous master. Raising would
    work too, but a returned result carries the notes about what the sources DO
    cover, which is more useful than an exception.
    """
    result = ImportResult()
    collected = []
    notes = []

    try:
        nse = sources.fetch_nse_equity(timeout=timeout)
        collected.append(nse)
        notes.extend(f"NSE: {n}" for n in nse.notes)
    except sources.SourceUnavailable as exc:
        # One exchange failing must not destroy the other's data. Import what
        # arrived, and say plainly what is missing.
        result.ok = False
        result.error = exc.message
        result.hint = exc.hint
        notes.append(f"NSE could not be read: {exc.message}")

    try:
        for bse in sources.fetch_bse_equity(timeout=timeout):
            collected.append(bse)
            notes.extend(f"BSE: {n}" for n in bse.notes)
    except sources.SourceUnavailable as exc:
        result.ok = False
        if not result.error:
            result.error = exc.message
            result.hint = exc.hint
        else:
            result.error += " " + exc.message
        notes.append(f"BSE could not be read: {exc.message}")

    if not collected:
        result.hint = result.hint or sources.manual_import_help()["how"]
        return result

    return _import_files(collected, result=result, directory=directory,
                         partial=not result.ok)


def import_file(payload: bytes, *, filename: str = "manual_import",
                directory=None) -> ImportResult:
    """
    Import a security-master file the user obtained themselves.

    The format is detected from the CONTENT, not the extension: an `.xls` that is
    really CSV, or a `.txt` that is really JSON, both work. That matters because
    the exchanges hand out these files under a variety of names.
    """
    result = ImportResult()
    fetched = sources.FetchedFile(
        key="manual",
        filename=filename,
        url="(imported by hand)",
        payload=payload,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        source_date=datetime.now(timezone.utc).date().isoformat(),
        date_evidence="imported by hand; the file's own as-of date was not read",
        notes=["Imported from a local file, not downloaded."],
    )
    if not payload.strip():
        result.ok = False
        result.error = f"{filename} is empty."
        result.hint = "Nothing to import. The previous universe has been kept."
        return result
    # `partial=True` is deliberate for a MANUAL import. A hand-supplied file is one
    # file by definition - the whole point is to import it when a download failed -
    # so demanding that it also contain the other exchange would make the feature
    # useless. A truncated file is still caught by the floor and the ISIN check, and
    # the coverage report will plainly show that one exchange is absent.
    return _import_files([fetched], result=result, directory=directory,
                         partial=True)


def _import_files(files: list, *, result: ImportResult, directory,
                  partial: bool) -> ImportResult:
    """Parse, dedupe, validate and - only if all of that passes - save."""
    listings = []
    for fetched in files:
        parsed, rejected = _parse(fetched)
        result.rejected.extend(rejected)
        listings.extend(parsed)

    if not listings:
        result.ok = False
        result.error = ("The file did not contain a single usable security "
                        "listing.")
        result.hint = (result.hint or "") + " " + sources.manual_import_help()["how"]
        return result

    collected, duplicates = _dedupe(listings)
    result.added = len(collected)
    result.duplicates = duplicates

    for fetched in files:
        result.source_dates[fetched.filename] = fetched.source_date
        result.source_files[fetched.filename] = fetched.url

    universe = Universe(
        listings=collected,
        source_dates=result.source_dates,
        source_files=result.source_files,
        last_refresh=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        last_attempt=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        last_error="" if result.ok else result.error,
    )

    problem = _validate(universe, partial=partial)
    if problem:
        # Nothing is written. The previous master is still on disk.
        result.ok = False
        result.error = problem
        result.hint = ("The previous stock universe has been kept, so searching "
                       "still works.")
        result.replaced = False
        return result

    if result.ok:
        from data.universe import store
        store.save(universe, directory)
        result.universe = universe
        result.replaced = True
        return result

    # A PARTIAL refresh - one exchange worked, the other did not.
    #
    # The rule: a partial import must NOT overwrite a good master, because doing so
    # would silently DELETE the exchange that failed. Silently losing half a
    # universe is worse than not refreshing at all, and it would present as "this
    # company is not listed" rather than as a failed download.
    #
    # But when there is NO previous master there is nothing to protect, and
    # discarding a working 2,600-listing NSE import would leave a first-run user
    # with no search at all because BSE rate-limited them. So the partial import is
    # saved, and `partial` is recorded on the universe so the UI can say plainly
    # that one exchange is missing.
    from data.universe import store
    existing = store.load(directory, use_cache=False)
    if existing is not None and len(existing) >= len(universe):
        result.hint = (
            (result.hint + " ") +
            f"The previous universe holds {len(existing)} listings, which is at "
            f"least as many as this partial import managed, so it has been kept. "
            f"Try the refresh again when {sources.BSE_STATUSES and 'BSE'} is "
            f"reachable.").strip()
        result.partial = True
        result.partial_listings = len(universe)
        return result

    universe.source_files["_partial"] = (
        "PARTIAL IMPORT - at least one exchange could not be read")
    store.save(universe, directory)
    result.universe = universe
    result.replaced = True
    result.partial = True
    result.partial_listings = len(universe)
    result.notes.append(
        "PARTIAL IMPORT SAVED. One exchange could not be read, and there was no "
        "previous universe to protect, so what did arrive was kept. Refresh again "
        "to complete it.")
    return result


def _parse(fetched: sources.FetchedFile):
    """Route one file to the right parser by CONTENT."""
    text = fetched.payload[:2048].lstrip()
    if text[:1] in (b"{", b"["):
        return parsers.parse_bse_equity(
            fetched.payload, source_file=fetched.filename,
            source_date=fetched.source_date,
            status_override=_status_from_name(fetched.filename))
    if text[:1] == b"<":
        raise UniverseError(
            f"{fetched.filename} begins with '<', so it is an HTML page rather "
            f"than a security master.",
            hint="The source may have returned an error page. The previous stock "
                 "universe has been kept.")
    return parsers.parse_nse_equity(
        fetched.payload, source_file=fetched.filename,
        source_date=fetched.source_date)


def _status_from_name(filename: str) -> Optional[str]:
    lowered = filename.lower()
    if "suspend" in lowered:
        return "suspended"
    if "active" in lowered:
        return "active"
    return None


def _dedupe(listings: list) -> tuple:
    """
    Collapse rows that are the SAME listing, and count how many that was.

    Keyed on exchange plus the exchange's own identifier - never on name. Two
    securities called "India Ltd" are two securities; one security listed twice in
    the same file is one security with a duplicated row.

    The first occurrence wins and its fields are kept, because NEXUS is not in a
    position to decide which of two contradictory rows is the correct one, and
    silently preferring the later one would rewrite history without saying so.
    """
    seen: dict = {}
    duplicates = 0
    for listing in listings:
        existing = seen.get(listing.key)
        if existing is None:
            seen[listing.key] = listing
            continue
        duplicates += 1
        # Fill a gap rather than overwriting: the first row is kept as the truth
        # and a missing field is borrowed from the duplicate.
        seen[listing.key] = Listing.merge_missing(existing, listing)
    return list(seen.values()), duplicates


def _validate(universe: Universe, *, partial: bool) -> str:
    """
    Returns "" if the universe is good enough to replace the saved one, else why.

    `partial` relaxes the both-exchanges requirement, because a refresh where one
    exchange failed should still save what did arrive - otherwise a single
    transient failure on BSE would leave the user with no NSE universe either.
    """
    total = len(universe)
    if total < MIN_VALIDATED_LISTINGS:
        return (f"Only {total} listings parsed, which is too few to be a security "
                f"master (NEXUS requires at least "
                f"{MIN_VALIDATED_LISTINGS}). Nothing was replaced.")

    nse = universe.count(exchange=EXCHANGE_NSE)
    bse = universe.count(exchange=EXCHANGE_BSE)

    if not partial and (nse == 0 or bse == 0):
        missing = []
        if nse == 0:
            missing.append("NSE")
        if bse == 0:
            missing.append("BSE")
        return (f"No listings were parsed for {' and '.join(missing)}. A refresh "
                f"that produced only one exchange is more likely to be a broken "
                f"source than a real change, so the previous universe was kept. "
                f"Import a security-master file manually if you need this one now.")

    if nse and not _identifiers_survived(universe):
        return ("Almost no NSE listing carried an ISIN, which means the ISIN "
                "column was not read. The file may be a price report rather than "
                "a security master. Nothing was replaced.")
    return ""


def _identifiers_survived(universe: Universe, floor: float = 0.50) -> bool:
    """
    Did the ISIN column actually get read?

    Checked as a FRACTION, not by looking for one famous ISIN.

    An earlier version asked "is RELIANCE's ISIN here?" as a smoke test. That was
    wrong twice over: a perfectly good security master from a different date, or a
    file that legitimately omits one company, would be rejected for a reason that
    has nothing to do with its quality. A fraction is what the check was actually
    trying to ask.

    The floor is deliberately low. Some real listings genuinely have no ISIN -
    71 of 8,921 in the live NSE + BSE import, about 0.8% - so a high threshold would
    reject good data.
    """
    counted = [listing for listing in universe.listings
               if listing.exchange == EXCHANGE_NSE]
    if not counted:
        return True            # nothing to judge; a BSE-only file is legitimate
    with_isin = sum(1 for listing in counted if listing.isin)
    return (with_isin / len(counted)) >= floor


# ---------------------------------------------------------------------------
# The coverage report
# ---------------------------------------------------------------------------
def coverage_report(universe: Optional[Universe]) -> dict:
    """
    Counts measured from the loaded records.

    Every figure here is computed by iterating the listings. There is no constant
    anywhere in this function, and the gaps that are zero are zero because the
    source does not contain them - each carries the reason so the reader is not
    left guessing.
    """
    if universe is None:
        from data.universe import store
        return {
            "loaded": False,
            "note": "No stock universe has been imported. Counts are zero because "
                    "nothing has been loaded - NOT because the exchanges have no "
                    "securities.",
            "counts": _empty_counts(),
            "gaps": _gaps(),
        }

    listings = universe.listings
    nse = [listing for listing in listings if listing.exchange == EXCHANGE_NSE]
    bse = [listing for listing in listings if listing.exchange == EXCHANGE_BSE]

    counts = {
        "nse_total": len(nse),
        "nse_mainboard": sum(1 for listing in nse
                             if listing.category == CATEGORY_ORDINARY),
        "nse_sme": sum(1 for listing in nse if listing.category == CATEGORY_SME),
        "nse_series": _series_breakdown(nse),
        "bse_total": len(bse),
        "bse_mainboard": sum(1 for listing in bse
                             if listing.category == CATEGORY_ORDINARY),
        "bse_sme": sum(1 for listing in bse if listing.category == CATEGORY_SME),
        "bse_groups": _series_breakdown(bse),
        "total_listings": len(listings),
        "unique_securities_by_isin": universe.securities,
        "dual_listed_securities": universe.dual_listed,
        "with_isin": sum(1 for listing in listings if listing.isin),
        "with_valid_isin": sum(1 for listing in listings
                               if listing.isin and isin_checksum_ok(listing.isin)),
        "without_isin": sum(1 for listing in listings if not listing.isin),
        "invalid_isin_checksum": sum(
            1 for listing in listings
            if listing.isin and not isin_checksum_ok(listing.isin)),
        "without_name": sum(1 for listing in listings if not listing.name),
        "provider_confirmed": universe.provider_confirmed_count(),
        "provider_unconfirmed": len(listings) - universe.provider_confirmed_count(),
        "listing_status_known": sum(1 for listing in listings
                                    if listing.listing_status),
        "listing_status_unknown": sum(1 for listing in listings
                                      if not listing.listing_status),
        "by_listing_status": {
            status: sum(1 for listing in listings if listing.listing_status == status)
            for status in LISTING_STATUSES
        },
        "by_category": {
            "ordinary": sum(1 for listing in listings
                            if listing.category == CATEGORY_ORDINARY),
            "sme": sum(1 for listing in listings if listing.category == CATEGORY_SME),
        },
    }

    return {
        "loaded": True,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_refresh": universe.last_refresh,
        "last_attempt": universe.last_attempt,
        "last_error": universe.last_error,
        "counts": counts,
        "source_dates": dict(universe.source_dates),
        "source_files": dict(universe.source_files),
        "gaps": _gaps(),
        "coverage_claims": _claims(counts),
        "note": "",
    }


def _series_breakdown(listings: list) -> dict:
    out: dict = {}
    for listing in listings:
        key = listing.series or "(none)"
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda item: -item[1]))


def _empty_counts() -> dict:
    return {
        "nse_total": 0, "nse_mainboard": 0, "nse_sme": 0, "nse_series": {},
        "bse_total": 0, "bse_mainboard": 0, "bse_sme": 0, "bse_groups": {},
        "total_listings": 0, "unique_securities_by_isin": 0,
        "dual_listed_securities": 0, "with_isin": 0, "with_valid_isin": 0,
        "without_isin": 0, "invalid_isin_checksum": 0, "without_name": 0,
        "provider_confirmed": 0, "provider_unconfirmed": 0,
        "listing_status_known": 0, "listing_status_unknown": 0,
        "by_listing_status": {status: 0 for status in LISTING_STATUSES},
        "by_category": {"ordinary": 0, "sme": 0},
    }


def _gaps() -> list:
    """
    What the sources genuinely do not provide. Stated, not glossed over.

    These are the three findings from reading the actual files rather than from the
    documentation, and each one is the reason a count above is zero.
    """
    return [
        {
            "field": "NSE SME",
            "status": "not available from the accessible source",
            "detail": "The official NSE equity master (EQUITY_L.csv) contains "
                      "series EQ, BE and BZ only. Separate SME files under "
                      "archives.nseindia.com return HTTP 404. NEXUS reports zero "
                      "NSE SME listings rather than guessing which companies "
                      "would qualify.",
        },
        {
            "field": "BSE SME",
            "status": "not labelled by the source",
            "detail": "BSE's ListofScripData feed labels segments 'Equity' and "
                      "'PreferenceShares' and does not identify SME separately. "
                      "Zero is recorded. Assigning companies to SME on the basis "
                      "of market capitalisation would be NEXUS guessing, so it "
                      "does not.",
        },
        {
            "field": "NSE trading status",
            "status": "no column in the source",
            "detail": "EQUITY_L.csv has no status column, so listing_status is "
                      "null for every NSE listing. NEXUS does not report NSE "
                      "companies as 'active' on the strength of their appearing "
                      "in a file. BSE status IS reported, because BSE publishes "
                      "one list per status.",
        },
    ]


def _claims(counts: dict) -> dict:
    """
    What NEXUS may honestly say about its coverage.

    Generated from the counts so it cannot drift away from the data.
    """
    return {
        "searchable_nse_listings": counts["nse_total"],
        "searchable_bse_listings": counts["bse_total"],
        "all_nse_stocks_supported": False,
        "all_bse_stocks_supported": False,
        "all_stocks_supported": False,
        "why": (
            "NEXUS holds what the two official security masters contained on "
            f"{counts['total_listings']} listings. It cannot claim every NSE and "
            "BSE stock: the NSE master publishes no SME series and no status "
            "column, and the BSE feed does not label SME. Those limits are "
            "reported above rather than papered over."),
    }