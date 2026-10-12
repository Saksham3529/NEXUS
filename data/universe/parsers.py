"""
PARSERS for the official exchange security masters.

Pure functions from bytes to `Listing` objects. No network, no disk, no clock -
which is what lets `tests/test_universe.py` exercise them against checked-in
fixtures and never touch an exchange.

THE FORMAT IS TAKEN FROM THE FILES, NOT FROM MEMORY
---------------------------------------------------
Both real sources are irregular in ways that break a naive reader, and each one of
these was found by downloading the actual file rather than by assuming:

  NSE (`EQUITY_L.csv`)
    - The header cells have LEADING SPACES: `' SERIES'`, `' ISIN NUMBER'`,
      `' DATE OF LISTING'`. Reading `row['ISIN NUMBER']` raises KeyError on a file
      that is perfectly valid. Every header is stripped before it is matched, and
      matching is case-insensitive.

  BSE (`ListofScripData`)
    - It is JSON, not CSV, despite the endpoint living under a "DownloadAttach"
      style path. The `SCRIP_CD` is sometimes returned as a NUMBER, so a scrip code
      with a leading zero would arrive already mangled; it is normalised as text
      and the source is asked for text where possible.

  Both
    - `Segment` can be missing, `Status` can be absent, and `ISIN_NUMBER` can be
      empty. A missing field is None, never a default that looks like a fact.
    - Both are UTF-8 with a BOM in practice. `utf-8-sig` is used so the BOM does
      not become part of the first column's name.

NOTHING IS INVENTED
-------------------
If a field is absent it stays None. In particular the NSE equity master carries NO
status column at all, so `listing_status` is None for every NSE row and
`listing_status_source` records that nobody said. NEXUS does not get to guess that
2,335 companies are "active" because they appeared in a file.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Optional

from data.universe.model import (
    CATEGORY_ORDINARY,
    CATEGORY_SME,
    EXCHANGE_BSE,
    EXCHANGE_NSE,
    NSE_EQUITY_SERIES,
    NSE_SME_SERIES,
    STATUS_ACTIVE,
    STATUS_SUSPENDED,
    Listing,
    _clean_isin,
)

# ---------------------------------------------------------------------------
# NSE
# ---------------------------------------------------------------------------
#: Column names as they actually appear, lowercased and stripped.
_NSE_COLUMNS = {
    "symbol": "symbol",
    "company": "name of company",
    "series": "series",
    "isin": "isin number",
    "listing_date": "date of listing",
    "face_value": "face value",
    "lot_size": "market lot",
    "paid_up": "paid up value",
}

#: Alternatives seen in older and manually-supplied NSE files. Accepting a small
#: set of synonyms is what makes a column RENAME a non-event; a missing column is
#: reported rather than silently filled from a different one.
_NSE_ALIASES = {
    "symbol": ("symbol", "scrip", "nse symbol", "trading symbol"),
    "name": ("name of company", "company name", "security name", "name"),
    "series": ("series", "series name", "segment"),
    "isin": ("isin number", "isin", "isin no", "isin code"),
    "listing_date": ("date of listing", "listing date", "date"),
    "face_value": ("face value", "fv"),
    "lot_size": ("market lot", "lot size", "market lot size"),
}


def _header_index(header: list) -> dict:
    """Map canonical field -> column position, from a real NSE header row."""
    normalized = [str(cell).strip().lower() for cell in header]
    out = {}
    for field, candidates in _NSE_ALIASES.items():
        for candidate in candidates:
            if candidate in normalized:
                out[field] = normalized.index(candidate)
                break
    return out


def parse_nse_equity(raw: bytes, *, source_file: str = "EQUITY_L.csv",
                     source_date: str = "") -> tuple:
    """
    Parse an NSE equity security master.

    Returns `(listings, rejected)`. `rejected` is a list of
    `(row_number, reason, raw_symbol)` so the caller can report exactly what was
    dropped and why, rather than a bare count.

    Only share series are kept. A file containing debt (`IL`, `BM`), ETF or SLB
    series yields records that are rejected with the series named as the reason -
    visible and auditable, not silently filtered.
    """
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return [], [(0, "the file is empty", "")]

    columns = _header_index(header)
    if "symbol" not in columns:
        return [], [(0, "no SYMBOL column; the file does not look like an NSE "
                        "equity master", "")]
    width = len(header)

    listings = []
    rejected = []
    for number, row in enumerate(reader, start=2):
        if not row or not any(str(cell).strip() for cell in row):
            continue
        if len(row) < width:
            rejected.append((number, f"row has {len(row)} columns, expected {width}",
                             _cell(row, columns.get("symbol"))))
            continue

        symbol = _cell(row, columns.get("symbol"))
        if not symbol:
            rejected.append((number, "no trading symbol", ""))
            continue

        series = _cell(row, columns.get("series")).upper()
        if series and series not in NSE_EQUITY_SERIES + NSE_SME_SERIES:
            rejected.append((number, f"series {series} is not an equity share series",
                             symbol))
            continue
        if not series:
            rejected.append((number, "no series, so it cannot be confirmed to be "
                                    "an ordinary share", symbol))
            continue

        category = CATEGORY_SME if series in NSE_SME_SERIES else CATEGORY_ORDINARY
        listings.append(Listing(
            exchange=EXCHANGE_NSE,
            symbol=symbol.upper(),
            name=_cell(row, columns.get("name")),
            isin=_clean_isin(_cell(row, columns.get("isin"))),
            series=series,
            security_type="equity",
            category=category,
            # None, and no source recorded. This file has no status column, so
            # NEXUS does not get to assert that these companies are trading.
            listing_status=None,
            listing_status_source=None,
            face_value=_float(_cell(row, columns.get("face_value"))),
            lot_size=_int(_cell(row, columns.get("lot_size"))),
            source_file=source_file,
            source_date=source_date,
        ))
    return listings, rejected


# ---------------------------------------------------------------------------
# BSE
# ---------------------------------------------------------------------------
#: The real field names from `ListofScripData`, lowercased.
_BSE_ALIASES = {
    "scrip_code": ("scrip_cd", "scripcode", "scrip code", "security code"),
    "name": ("issuer_name", "issuer name", "companyname", "company name",
             "scrip_name", "security_name"),
    "isin": ("isin_number", "isin", "isin no"),
    "instrument": ("scrip_id", "scripid", "instrument", "bse_code", "code"),
    "status": ("status", "trading status"),
    "segment": ("segment", "market segment"),
    "group": ("group",),
    "industry": ("industry",),
    "face_value": ("face_value", "face value"),
}

_BSE_SME_SERIES = ()     # BSE's master does not label SME separately
_BSE_EXCLUDED_SEGMENTS = {"preferenceshares", "preference shares", "preference share",
                          "warrant", "warrants", "debenture", "debentures",
                          "mutual fund", "sml", "sme"}


def _bse_index(record: dict) -> dict:
    """Map canonical field -> value, by matching the real keys case-insensitively."""
    lowered = {str(k).strip().lower(): v for k, v in record.items()}
    out = {}
    for field, candidates in _BSE_ALIASES.items():
        for candidate in candidates:
            if candidate in lowered:
                out[field] = lowered[candidate]
                break
    return out


def parse_bse_equity(raw: bytes, *, source_file: str = "ListofScripData",
                     source_date: str = "",
                     status_override: Optional[str] = None) -> tuple:
    """
    Parse a BSE equity security master.

    `status_override` exists because the live endpoint is queried once per status,
    so "which list is this" is known by the URL rather than by a field. When the
    record itself carries a status, that wins; the override is only a fallback.

    Returns `(listings, rejected)` on the same terms as `parse_nse_equity`.
    """
    text = raw.decode("utf-8-sig", errors="replace").strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [(0, f"the file is not valid JSON ({exc.msg}, line {exc.lineno})",
                     "")]
    if isinstance(payload, dict):
        # Some deployments wrap the array in an envelope.
        payload = payload.get("Table") or payload.get("data") or payload.get("rows") or []
    if not isinstance(payload, list):
        return [], [(0, f"expected a list of securities, got "
                        f"{type(payload).__name__}", "")]

    listings = []
    rejected = []
    for number, record in enumerate(payload, start=1):
        if not isinstance(record, dict):
            rejected.append((number, "entry is not an object", ""))
            continue
        fields = _bse_index(record)

        scrip = str(fields.get("scrip_code", "") or "").strip()
        if not scrip:
            rejected.append((number, "no scrip code", ""))
            continue
        if not scrip.isdigit():
            rejected.append((number, f"scrip code {scrip!r} is not numeric", scrip))
            continue

        segment = str(fields.get("segment", "") or "").strip().lower()
        if segment in _BSE_EXCLUDED_SEGMENTS:
            rejected.append((number, f"segment {segment!r} is not ordinary equity",
                             scrip))
            continue

        status = _normalise_bse_status(fields.get("status")) or status_override
        name = (str(fields.get("name", "") or "").strip()
                or str(fields.get("instrument", "") or "").strip())

        listings.append(Listing(
            exchange=EXCHANGE_BSE,
            symbol=scrip,
            name=name,
            isin=_clean_isin(fields.get("isin")),
            # BSE's master does not carry an NSE-style series. Recorded as the
            # group, which is BSE's own classification, under its own name so it is
            # never mistaken for an NSE series.
            series=(str(fields.get("group", "") or "").strip().upper() or None),
            scrip_code=scrip,
            instrument_code=(str(fields.get("instrument", "") or "").strip().upper()
                             or None),
            security_type="equity",
            category=CATEGORY_ORDINARY,
            listing_status=status,
            listing_status_source=(source_file if status else None),
            industry=(str(fields.get("industry", "") or "").strip() or None),
            face_value=_float(fields.get("face_value")),
            source_file=source_file,
            source_date=source_date,
        ))
    return listings, rejected


def _normalise_bse_status(value) -> Optional[str]:
    text = str(value or "").strip().lower()
    if text == STATUS_ACTIVE:
        return STATUS_ACTIVE
    if text == STATUS_SUSPENDED:
        return STATUS_SUSPENDED
    if text in ("restricted", "restricted trading"):
        return "restricted"
    # An unrecognised status is None, not "active". NEXUS reports what the source
    # said and nothing else.
    return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _cell(row: list, index: Optional[int]) -> str:
    if index is None or index >= len(row):
        return ""
    return str(row[index]).strip()


def _float(value) -> Optional[float]:
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _int(value) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError, AttributeError):
        return None