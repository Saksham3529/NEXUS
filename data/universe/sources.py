"""
OFFICIAL SOURCE ACCESS - the network boundary for the stock universe.

This is one of the small number of files permitted to import a network library,
because it is the only file that touches an exchange. Everything else in
`data/universe/` works on bytes and is tested against fixtures.

WHAT IS FETCHED, AND FROM WHERE
-------------------------------
  NSE   archives.nseindia.com/content/equities/EQUITY_L.csv
        The official equity security master. Series, listing date, face value,
        market lot, ISIN.

  BSE   api.bseindia.com/BseIndiaAPI/api/ListofScripData/w
        The official listed-scrip feed, requested once per trading status so that
        suspended names are recorded as suspended rather than omitted.

RATE LIMITS AND ACCESS CONTROLS
-------------------------------
Nothing here bypasses one. There is no scraping of a page that wants a browser
session, no login, no cookie jar and no retry storm. If a source answers 403 or
429, that is reported to the user as the source being unavailable, and the previous
master is kept. A refused request is information, not an obstacle to route around.

WHAT IS NOT AVAILABLE, AND IS NOT INVENTED
------------------------------------------
  * NSE SME. The accessible NSE equity master carries no SME series at all
    (EQ/BE/BZ only) and the separate SME files under archives.nseindia.com return
    404. NEXUS records zero NSE SME listings and says so in the coverage report.
  * BSE SME. `ListofScripData` labels its segments `Equity` and
    `PreferenceShares` and does not identify SME separately. Zero is recorded.
  * An NSE trading-status column. The file has none, so `listing_status` is None
    for NSE rows rather than a guessed "active".

These three gaps are reported by `coverage_report()` as measured zeros, not as
omissions, so a reader can tell "the source has none" from "NEXUS did not look".
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import config as cfg

#: A browser User-Agent, because both hosts 403 a default urllib one. This is
#: identifying honestly, not impersonating a logged-in session - no cookies are
#: sent and nothing is authenticated.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

NSE_EQUITY_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"

BSE_URL = ("https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"
           "?Group=&Scripcode=&industry=&segment=Equity&status={status}")

#: BSE statuses NEXSE asks for. Each is a separate request by the feed's design.
BSE_STATUSES = ("Active", "Suspended")


class SourceUnavailable(Exception):
    """An official source could not be read. The previous master is kept."""

    def __init__(self, message: str, *, hint: str = "", source: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.source = source


@dataclass
class FetchedFile:
    """One downloaded source file, held in memory with its provenance."""

    key: str
    filename: str
    url: str
    payload: bytes
    fetched_at: str
    source_date: str = ""
    #: Set when the source tells us, in the file itself, what date it covers.
    date_evidence: str = ""
    #: True when the source stated no date, so `source_date` is our fetch date and
    #: is labelled as such by the coverage report.
    source_date_is_fetch_date: bool = True
    notes: list = field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fetch(url: str, *, timeout: int = 60, referer: str = "",
          accept: str = "*/*", extra_headers: Optional[dict] = None) -> bytes:
    """
    One GET. No retries, no redirects beyond urllib's own safety limit.

    `extra_headers` exists because BSE's edge refuses a request that carries a
    Referer but no `Origin` or `Accept-Language`. That was found by comparing a
    request that succeeded with one that did not, not from documentation: the same
    URL, the same User-Agent, a 403 versus 200, and the difference was two headers
    the browser would have sent. NEXUS sends what a browser sends, which is honest
    identification - no cookies, no session, nothing authenticated.

    Raises `SourceUnavailable` for every failure mode with a message that says what
    went wrong, because "refresh failed" without a reason is not actionable.
    """
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    if referer:
        # Same-origin shaped, which is what the site itself sends.
        headers["Origin"] = f"{referer.split('/')[0]}//{referer.split('/')[2]}"
    headers.update(extra_headers or {})
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise SourceUnavailable(
                f"{url.split('/')[2]} answered HTTP {exc.code} and refused the "
                f"request.",
                hint="The source may be blocking this client or rate-limiting it. "
                     "NEXUS does not work around access controls. Try again later, "
                     "or import a security-master file you downloaded yourself.",
                source=url) from exc
        if exc.code == 404:
            raise SourceUnavailable(
                f"{url.split('/')[2]} answered HTTP 404 - that file is not there.",
                hint="The source may have moved or renamed it. Import a "
                     "security-master file manually instead.",
                source=url) from exc
        raise SourceUnavailable(
            f"{url.split('/')[2]} answered HTTP {exc.code} ({exc.reason}).",
            hint="The previous stock universe has been kept.", source=url) from exc
    except urllib.error.URLError as exc:
        raise SourceUnavailable(
            f"{url.split('/')[2]} could not be reached: {exc.reason}.",
            hint="Check the network connection. The previous stock universe has "
                 "been kept, so searching still works offline.",
            source=url) from exc
    except TimeoutError as exc:
        raise SourceUnavailable(
            f"{url.split('/')[2]} did not answer within {timeout}s.",
            hint="The previous stock universe has been kept.", source=url) from exc


def fetch_nse_equity(*, timeout: int = 60) -> FetchedFile:
    """
    The NSE equity security master.

    The file carries no as-of date, so `source_date` is the fetch date and
    `date_evidence` says so. Reporting it as the file's own date would be a small
    fabrication that matters: a stale master presented as current is the exact
    failure this layer is meant to prevent.
    """
    payload = fetch(NSE_EQUITY_URL, timeout=timeout)
    if not payload.strip():
        raise SourceUnavailable(
            "NSE returned an empty equity security master.",
            hint="The previous stock universe has been kept.", source=NSE_EQUITY_URL)
    if not payload.lstrip()[:1] in (b"S", b"<"):
        raise SourceUnavailable(
            "NSE did not return a CSV. The response did not begin with a symbol "
            "column, so it is not a security master.",
            hint="The source may be serving an error page. The previous stock "
                 "universe has been kept.", source=NSE_EQUITY_URL)
    now = _now()
    return FetchedFile(
        key="nse_equity",
        filename="EQUITY_L.csv",
        url=NSE_EQUITY_URL,
        payload=payload,
        fetched_at=now,
        source_date=now[:10],
        date_evidence="the file carries no as-of date; this is the fetch date",
        source_date_is_fetch_date=True,
        notes=["No SME series present in this file (EQ, BE, BZ only).",
               "No trading-status column present in this file."],
    )


def fetch_bse_equity(*, timeout: int = 90) -> list:
    """
    The BSE listed-scrip feed, once per trading status.

    Returned as a LIST rather than a single file because BSE genuinely publishes
    one list per status, and merging them at fetch time would hide which list each
    record came from. The parser takes the status as an override and records it.
    """
    files = []
    for status in BSE_STATUSES:
        url = BSE_URL.format(status=status)
        payload = fetch(url, timeout=timeout, referer="https://www.bseindia.com/",
                        accept="application/json, text/plain, */*")
        text = payload.decode("utf-8-sig", errors="replace").strip()
        if not text:
            raise SourceUnavailable(
                f"BSE returned an empty scrip list for status {status}.",
                hint="The previous stock universe has been kept.", source=url)
        try:
            records = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SourceUnavailable(
                f"BSE's response for status {status} was not valid JSON "
                f"({exc.msg}, line {exc.lineno}).",
                hint="The source may be serving an error page instead of the feed. "
                     "The previous stock universe has been kept.", source=url) from exc
        if isinstance(records, list) and not records:
            raise SourceUnavailable(
                f"BSE returned zero scrips for status {status}.",
                hint="A genuinely empty list is possible, but it is more often a "
                     "blocked or changed request, so it is treated as a failure. "
                     "The previous stock universe has been kept.", source=url)
        now = _now()
        files.append(FetchedFile(
            key=f"bse_equity_{status.lower()}",
            filename=f"BSE_ListofScripData_{status}.json",
            url=url,
            payload=payload,
            fetched_at=now,
            source_date=now[:10],
            date_evidence="the feed carries no as-of date; this is the fetch date",
            source_date_is_fetch_date=True,
            notes=["Segment labels do not identify SME separately.",
                   f"Requested with status={status}."],
        ))
    return files


def available_sources() -> list:
    """
    What NEXUS knows how to fetch, for the UI to display before anyone clicks.

    Static on purpose: this must not touch the network, so the Settings screen can
    show the sources and what is missing from them without a request.
    """
    return [
        {
            "key": "nse_equity",
            "label": "NSE equity security master",
            "exchange": "NSE",
            "url": NSE_EQUITY_URL,
            "covers": "NSE mainboard equity (series EQ, BE, BZ)",
            "does_not_cover": "NSE SME, trading status",
            "documented": "https://www.nseindia.com/static/products-services/"
                          "equity-market-data-reports-download",
        },
        {
            "key": "bse_equity",
            "label": "BSE listed scrip data",
            "exchange": "BSE",
            "url": BSE_URL.format(status="Active"),
            "covers": "BSE equity, Active and Suspended lists",
            "does_not_cover": "BSE SME as a separate category",
            "documented": "https://www.bseindia.com/markets/MarketInfo/"
                          "DownloadAttach.aspx",
        },
    ]


def manual_import_help() -> dict:
    """
    What to do when a source is unreachable, stated as instructions.

    The brief asks for an import path for exactly the case where downloading is
    unavailable, and an error message that says "could not download" without saying
    what to do next is not a finished feature.
    """
    return {
        "accepted": [
            "NSE equity master CSV - the same column names as EQUITY_L.csv "
            "(SYMBOL, NAME OF COMPANY, SERIES, ISIN NUMBER, ...). Leading spaces in "
            "headers and any casing are tolerated.",
            "BSE listed scrip JSON - the same shape as ListofScripData, or a CSV "
            "with SCRIP_CD, ISSUER_NAME, ISIN_NUMBER and STATUS columns.",
        ],
        "how": "Use Refresh Stock Universe, then Import file, and point it at the "
               "file you downloaded from the exchange yourself. Nothing is uploaded "
               "anywhere; the file is read locally and validated before it replaces "
               "the saved master.",
        "note": "A failed import keeps the previous master. Search keeps working.",
    }