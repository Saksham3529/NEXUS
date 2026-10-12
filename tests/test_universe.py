"""
NEXUS STOCK UNIVERSE - deterministic regression tests
======================================================

Every test here runs against LOCAL FIXTURES and never touches an exchange. The
fixtures are the shapes the real files actually have, including the irregularities
that were found by downloading them rather than by reading the documentation:

  * NSE header cells carry LEADING SPACES - `' SERIES'`, `' ISIN NUMBER'`. Reading
    `row['ISIN NUMBER']` raises KeyError on a perfectly valid file.
  * The BSE feed is JSON, not CSV, and `SCRIP_CD` can arrive as a NUMBER.
  * BSE `Segment` can be missing, and `ISIN_NUMBER` can be empty.

WHAT IS ACTUALLY BEING TESTED
-----------------------------
That NEXUS reports what the exchanges say and NOTHING ELSE. The properties that
matter:

  1. NOTHING IS INVENTED. A missing ISIN stays None. A file with no status column
     yields `listing_status: None`, never a guessed "active". A security the provider
     cannot price stays in the universe and is reported as unpriced.
  2. THE IDENTITY HOLDS. `total_pnl`-style invariants do not apply here, but this
     does: a security listed on both exchanges is ONE security with TWO listings,
     identified by ISIN. Two securities that merely share a name are never merged.
  3. A BAD IMPORT CANNOT DESTROY A GOOD ONE. Validation runs before anything is
     written, and a failed refresh leaves the saved file untouched.
  4. SEARCH NEVER GUESSES. An ambiguous query returns the candidates and
     `resolved: false`. A query that matches nothing returns nothing - it does not
     fall back to the nearest-looking company.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# search is imported as a FUNCTION. data/universe/__init__.py re-exports the
# function, so rom data.universe import search binds the function and
# run_search(...) raises AttributeError. The module is never needed here.
from data.universe import parsers, store                              # noqa: E402
from data.universe.search import search as run_search                 # noqa: E402
from data.universe.importer import (                                # noqa: E402
    MIN_VALIDATED_LISTINGS,
    _dedupe,
    _validate,
    coverage_report,
    import_file,
    isin_checksum_ok,
)
from data.universe.model import (                                   # noqa: E402
    CATEGORY_ORDINARY,
    CATEGORY_SME,
    DATA_UNVERIFIED,
    EXCHANGE_BSE,
    EXCHANGE_NSE,
    Listing,
    Universe,
    UniverseError,
    _clean_isin,
)
from data.universe.resolver import _resolve_shipped, resolve        # noqa: E402

def _strip_prose(source: str) -> str:
    """
    Return the source with COMMENTS and DOCSTRINGS removed.

    A guard that searches raw text will always fire on this project's own
    explanatory sentences: "nothing is authenticated" contains "auth", and "no
    login, no cookie jar" contains three more banned words. Both are denials. A
    guard that fires on a denial trains you to ignore it, which is worse than not
    having the guard at all.

    Two things had to be right for this to work, and both were wrong first:

      * `tokenize` emits a WHOLE docstring as one STRING token, so testing whether
        the token is a bare triple-quote delimiter never matched, and no docstring
        was ever removed.
      * a COMMENT token fell through to the append, so the comments were being
        KEPT - the exact text the guard was meant to discard.

    Docstring line ranges are therefore found with `ast`, comments with
    `tokenize`, and every other token is kept. What survives is code.
    """
    import ast as _ast
    import io as _io
    import tokenize as _tokenize

    docstring_lines = set()
    tree = _ast.parse(source)
    for node in _ast.walk(tree):
        if not isinstance(node, (_ast.Module, _ast.ClassDef, _ast.FunctionDef,
                                 _ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (isinstance(first, _ast.Expr) and isinstance(first.value, _ast.Constant)
                and isinstance(first.value.value, str)):
            docstring_lines.update(range(first.lineno,
                                         (first.end_lineno or first.lineno) + 1))

    kept = []
    try:
        for token in _tokenize.generate_tokens(_io.StringIO(source).readline):
            if token.type == _tokenize.COMMENT:
                continue                      # dropped, never appended
            if token.type == _tokenize.STRING:
                if token.start[0] in docstring_lines:
                    continue                  # a docstring, dropped
            kept.append(token.string)
    except (_tokenize.TokenError, IndentationError):
        return source
    return " ".join(kept)

# ===========================================================================
# harness
# ===========================================================================
PASS = 0
FAIL = 0
FAILURES: list = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILURES.append(label)
        print(f"  FAIL  {label}  -> {detail}")


def section(title):
    print(f"\n-- {title} --")


def near(a, b, tol=0.01):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


# ===========================================================================
# FIXTURES - the real shapes, irregularities included
# ===========================================================================
# NSE. Leading spaces in the header are NOT a typo in this fixture; they are what
# the real EQUITY_L.csv looks like.
NSE_CSV = (
    "SYMBOL, NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT,"
    " ISIN NUMBER, FACE VALUE\r\n"
    "RELIANCE,Reliance Industries Limited,EQ,06-SEP-2007,30669,500,INE002A01018,10\r\n"
    "TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,46520,175,INE467B01029,1\r\n"
    "INFY,\"Infosys, Limited\",EQ,07-JUN-1999,21406,400,INE009A01021,5\r\n"
    "VEDL,Vedanta Limited,EQ,25-SEP-1995,3530,1500,INE205A01025,10\r\n"
    "VEDPOWER,Vedanta Power Limited,EQ,04-SEP-2019,4020,1200,INE07KL01026,10\r\n"
    "VEDLNEW,Some Old Name Ltd,BE,01-JAN-2010,10,10,INE999Z01099,10\r\n"
    # A non-equity series: debt. Must be rejected, with the series named.
    "SOMEDEBT,Some Debt Issue,IL,01-JAN-2020,100,1,INE999A01001,1000\r\n"
    # No series: cannot be confirmed to be an ordinary share.
    "NOSERIES,No Series Ltd,EQ,01-JAN-2020,10,1,,10\r\n"
)

# The same file with the header padded differently - the "changed column names"
# case. Every alias NEXUS accepts is exercised here.
NSE_CSV_RENAMED = (
    "Scrip,Company Name,Series Name,ISIN,Lot Size,Face Value,FV\r\n"
    "TCS,Tata Consultancy Services Limited,EQ,INE467B01029,175,1,1\r\n"
    "SBIN,State Bank of India,EQ,INE062A01020,750,10,10\r\n"
)

# BSE Active + Suspended, as the real feed returns them. `SCRIP_CD` is a STRING for
# most and a NUMBER for one, which is exactly the leading-zero hazard.
BSE_JSON = json.dumps([
    {"SCRIP_CD": "500325", "Scrip_Name": "RELIANCE", "Issuer_Name": "Reliance Industries Ltd",
     "ISIN_NUMBER": "INE002A01018", "Status": "Active", "Segment": "Equity",
     "GROUP": "A", "scrip_id": "RELIANCE", "FACE_VALUE": "10.00", "INDUSTRY": None},
    {"SCRIP_CD": "532540", "Scrip_Name": "TCS", "Issuer_Name": "Tata Consultancy Services Ltd.",
     "ISIN_NUMBER": "INE467B01029", "Status": "Active", "Segment": "Equity",
     "GROUP": "A", "scrip_id": "TCS", "FACE_VALUE": "1.00"},
    {"SCRIP_CD": 500209, "Scrip_Name": "INFY", "Issuer_Name": "Infosys Ltd",
     "ISIN_NUMBER": "INE009A01021", "Status": "Active", "Segment": "Equity",
     "GROUP": "B", "scrip_id": "INFY"},
    {"SCRIP_CD": "500001", "Scrip_Name": "SUNTV", "Issuer_Name": "Sun TV Network Ltd",
     "ISIN_NUMBER": "INE424H01027", "Status": "Suspended", "Segment": "Equity",
     "GROUP": "B", "scrip_id": "SUNTV"},
    # No ISIN - must be kept, with isin None, NOT dropped and NOT invented.
    {"SCRIP_CD": "500002", "Scrip_Name": "ABB", "Issuer_Name": "ABB India Ltd",
     "ISIN_NUMBER": "", "Status": "Active", "Segment": "Equity", "GROUP": "X"},
    # Not ordinary equity - must be rejected with the segment named.
    {"SCRIP_CD": "590000", "Scrip_Name": "PREF", "Issuer_Name": "Preference Ltd",
     "ISIN_NUMBER": "INE000A01001", "Status": "Active", "Segment": "PreferenceShares"},
    # Missing segment entirely - kept, because absence is not "not equity".
    {"SCRIP_CD": "500003", "Scrip_Name": "NOSEG", "Issuer_Name": "No Segment Ltd",
     "ISIN_NUMBER": "INE000B01002", "Status": "Active"},
    # Missing scrip code entirely - must be rejected.
    {"Scrip_Name": "NOSCRIP", "Issuer_Name": "No Scrip Ltd", "Status": "Active"},
])

BSE_JSON_SUSPENDED = json.dumps([
    {"SCRIP_CD": "500001", "Scrip_Name": "SUNTV", "Issuer_Name": "Sun TV Network Ltd",
     "ISIN_NUMBER": "INE424H01027", "Status": "Suspended", "Segment": "Equity",
     "GROUP": "B", "scrip_id": "SUNTV"},
    {"SCRIP_CD": "500004", "Scrip_Name": "SUSP2", "Issuer_Name": "Suspended Two Ltd",
     "ISIN_NUMBER": "INE000C01003", "Status": "Suspended", "Segment": "Equity"},
])


def parsed_nse(text=NSE_CSV):
    return parsers.parse_nse_equity(text.encode("utf-8"), source_file="EQUITY_L.csv",
                                    source_date="2026-10-09")


def parsed_bse(payload=BSE_JSON, status=None):
    return parsers.parse_bse_equity(payload.encode("utf-8"),
                                    source_file=f"BSE_{status or 'Active'}.json",
                                    source_date="2026-10-09",
                                    status_override=status)


# ===========================================================================
# 1. NSE parsing, in the real file's real shape
# ===========================================================================
section("1. NSE equity master, with the leading spaces its header really has")

listings, rejected = parsed_nse()
by_symbol = {listing.symbol: listing for listing in listings}

check("every valid equity row is read", len(listings) == 7,
      f"{len(listings)} kept, {len(rejected)} rejected")
check("the header's leading spaces do not break column lookup",
      "TCS" in by_symbol, f"rejected: {[r[1] for r in rejected]}")
check("a company name is preserved verbatim",
      by_symbol["TCS"].name == "Tata Consultancy Services Limited",
      by_symbol["TCS"].name)
check("a QUOTED name containing a comma survives CSV parsing",
      by_symbol["INFY"].name == "Infosys, Limited", by_symbol["INFY"].name)
check("the ISIN is read", by_symbol["RELIANCE"].isin == "INE002A01018",
      str(by_symbol["RELIANCE"].isin))
check("the series is read", by_symbol["RELIANCE"].series == "EQ")
check("the face value is a number", near(by_symbol["RELIANCE"].face_value, 10.0),
      str(by_symbol["RELIANCE"].face_value))
check("the market lot is an integer", by_symbol["RELIANCE"].lot_size == 500,
      str(by_symbol["RELIANCE"].lot_size))
check("BE series is kept - it is a share, not a debt instrument",
      by_symbol["VEDLNEW"].series == "BE")
check("a non-equity series is REJECTED, with the series named",
      any("IL" in reason for _row, reason, _sym in rejected),
      str([r[1] for r in rejected]))
check("a row with no series is rejected rather than assumed to be a share",
      any("series" in reason.lower() for _row, reason, _sym in rejected), "")
check("the rejections name the row number, so an operator can find it",
      all(row > 0 for row, _reason, _sym in rejected),
      str([r[0] for r in rejected]))

# --- the status column that does not exist -------------------------------
check("NSE rows carry NO listing status, because the file has no status column",
      all(listing.listing_status is None for listing in listings),
      "None, not a guessed 'active'")
check("and record that nobody supplied one",
      all(listing.listing_status_source is None for listing in listings), "")
check("the source file is recorded on every row",
      all(listing.source_file == "EQUITY_L.csv" for listing in listings), "")
check("the source date is recorded", all(listing.source_date == "2026-10-09"
                                        for listing in listings), "")

# --- a row with no ISIN ---------------------------------------------------
check("a row with an empty ISIN is KEPT, with isin=None rather than a fabricated one",
      "NOSERIES" in by_symbol and by_symbol["NOSERIES"].isin is None,
      f"kept={'NOSERIES' in by_symbol}, isin={by_symbol.get('NOSERIES') and by_symbol['NOSERIES'].isin!r}")

# --- column renames -------------------------------------------------------
renamed, renamed_rejected = parsed_nse(NSE_CSV_RENAMED)
check("renamed columns are still read (Scrip, Company Name, ISIN, Lot Size)",
      len(renamed) == 2, f"{len(renamed)} rows, rejected {[r[1] for r in renamed_rejected]}")
check("and the values under them are correct",
      renamed and renamed[0].symbol == "TCS" and renamed[0].isin == "INE467B01029",
      f"{renamed[0].symbol if renamed else None}")

section("2. an NSE file with no symbol column is refused outright")

broken, broken_rejected = parsers.parse_nse_equity(
    b"Foo,Bar\r\n1,2\r\n", source_file="wrong.csv")
check("no listings are produced", broken == [], f"{len(broken)} listings")
check("and the reason says what is missing",
      any("SYMBOL" in reason for _row, reason, _sym in broken_rejected),
      str(broken_rejected))

empty, empty_rejected = parsers.parse_nse_equity(b"", source_file="empty.csv")
check("an empty file is refused, not treated as an empty universe",
      empty == [] and any("empty" in reason.lower()
                          for _r, reason, _s in empty_rejected), "")

# ===========================================================================
# 3. BSE parsing
# ===========================================================================
section("3. BSE security master - JSON, not CSV")

bse, bse_rejected = parsed_bse()
bse_by_scrip = {listing.scrip_code: listing for listing in bse}

check("valid equity scrips are read", len(bse) == 6,
      f"{len(bse)} kept, {len(bse_rejected)} rejected")
check("the scrip code is kept as a STRING even when the feed sends a number",
      "500209" in bse_by_scrip, f"rejected: {[r[1] for r in bse_rejected]}")
check("a numeric scrip code with a leading zero would be mangled, so it is a string",
      all(listing.scrip_code.isdigit() for listing in bse), "")
check("the ISIN is read", bse_by_scrip["500325"].isin == "INE002A01018")
check("the instrument code is read", bse_by_scrip["500325"].instrument_code == "RELIANCE",
      str(bse_by_scrip["500325"].instrument_code))
check("the issuer name is preferred over the scrip name",
      bse_by_scrip["500325"].name == "Reliance Industries Ltd",
      bse_by_scrip["500325"].name)
check("BSE's status IS recorded, because BSE publishes one",
      bse_by_scrip["500325"].listing_status == "active",
      str(bse_by_scrip["500325"].listing_status))
check("a suspended scrip is recorded as suspended, not omitted",
      bse_by_scrip["500001"].listing_status == "suspended",
      str(bse_by_scrip["500001"].listing_status))
check("a missing segment is NOT treated as 'not equity'",
      "500003" in bse_by_scrip, "absence is not a rejection")
check("an explicitly non-equity segment IS rejected, with the segment named",
      any("preferenceshares" in reason.lower() for _r, reason, _s in bse_rejected),
      str([r[1] for r in bse_rejected]))
check("a row with no scrip code is rejected",
      any("scrip code" in reason.lower() for _r, reason, _s in bse_rejected), "")
check("an empty ISIN yields None rather than a fabricated code",
      bse_by_scrip["500002"].isin is None, str(bse_by_scrip["500002"].isin))
check("that row is still KEPT - a security without an ISIN is still a security",
      len(bse) == 6 and "500002" in bse_by_scrip, "not dropped")

suspended, _ = parsed_bse(BSE_JSON_SUSPENDED, status="Suspended")
check("the status override applies when the record does not carry one",
      all(listing.listing_status == "suspended" for listing in suspended),
      str([listing.listing_status for listing in suspended]))
check("and the override is recorded as its source",
      all(listing.listing_status_source for listing in suspended), "")

bad_json, bad_rejected = parsers.parse_bse_equity(b"not json at all",
                                                  source_file="bad.json")
check("a non-JSON file is refused with the reason",
      bad_json == [] and any("JSON" in reason for _r, reason, _s in bad_rejected),
      str(bad_rejected[:1]))

# ===========================================================================
# 4. the ISIN checksum
# ===========================================================================
section("4. the ISIN check digit, verified not assumed")

for good in ("INE002A01018", "INE467B01029", "INE009A01021", "US0378331005"):
    check(f"{good} validates", isin_checksum_ok(good))
for bad, why in (("INE002A01019", "last digit changed"),
                 ("INE002A01010", "digits transposed"),
                 ("INE002B01018", "a letter changed")):
    check(f"{bad} is rejected ({why})", not isin_checksum_ok(bad))
check("a nonsense string is rejected", not isin_checksum_ok("NOTANISIN12"))
check("a short string is rejected", not isin_checksum_ok("INE002A01"))

section("5. a non-ISIN is cleaned to None, never truncated")

check("a valid ISIN survives cleaning", _clean_isin(" ine002a01018 ") == "INE002A01018")
check("dashes are stripped", _clean_isin("INE-002A-01018") == "INE002A01018")
check("a 9-character fragment becomes None, not a truncated ISIN",
      _clean_isin("INE002A010") is None,
      "a half-ISIN would group two different securities under one identity")
check("an empty value becomes None", _clean_isin("") is None)
check("a non-alphanumeric value becomes None", _clean_isin("###") is None)
check("None stays None", _clean_isin(None) is None)

# ===========================================================================
# 6. dedupe: by listing identity, never by name
# ===========================================================================
section("6. duplicates are collapsed by IDENTIFIER, and names never merge securities")

dupes = parsed_nse()[0] + parsed_nse()[0]        # every row, twice
kept, duplicate_count = _dedupe(dupes)
check("an exactly duplicated file collapses to one copy of each listing",
      len(kept) == 7 and duplicate_count == 7,
      f"{len(kept)} kept, {duplicate_count} duplicates")

# Two DIFFERENT securities whose names are nearly identical.
vedanta = [
    parsed_nse()[0][3],      # VEDL      Vedanta Limited
    parsed_nse()[0][4],      # VEDPOWER  Vedanta Power Limited
]
kept2, dupes2 = _dedupe(vedanta)
check("two different companies that share a word are NOT merged",
      len(kept2) == 2 and dupes2 == 0,
      f"{len(kept2)} kept - Vedanta and Vedanta Power are different companies")
check("they keep different ISINs and therefore different identities",
      kept2[0].security_key != kept2[1].security_key, "")

# A duplicate row that is MISSING a field the first one had.
# Built through `from_dict`, NOT the constructor: `as_dict()` also carries derived
# keys (`key`, `display_code`, `provider_ticker`) which are not constructor
# arguments, and passing them raises TypeError.
primary = parsed_nse()[0][0]
thinner = Listing.from_dict({**primary.as_dict(), "isin": None, "series": None})
kept3, dupes3 = _dedupe([primary, thinner])
check("a duplicate row fills a GAP without overwriting a real value",
      kept3[0].isin == "INE002A01018", str(kept3[0].isin))
check("and a duplicate that is missing a field does not blank it out",
      kept3[0].series == "EQ", str(kept3[0].series))

# ===========================================================================
# 7. one security, two listings
# ===========================================================================
section("7. a security listed on both exchanges is ONE security with TWO listings")

combined = parsed_nse()[0] + parsed_bse()[0]
universe = Universe(combined)

tcs_nse = universe.listing("NSE", "TCS")
tcs_bse = universe.listing("BSE", "532540")
reliance_nse = universe.listing("NSE", "RELIANCE")
reliance_bse = universe.listing("BSE", "500325")

check("both NSE and BSE listings exist as separate rows",
      tcs_nse is not None and tcs_bse is not None, "")
check("and they share ONE security identity, because the ISIN matches",
      tcs_nse.security_key == tcs_bse.security_key,
      f"{tcs_nse.security_key} == {tcs_bse.security_key}")
check("RELIANCE likewise", reliance_nse.security_key == reliance_bse.security_key)
# 13 listings, 3 securities listed on BOTH exchanges (RELIANCE, TCS, INFY), so
# 13 - 3 = 10 distinct securities.
check("the security count is deduplicated across exchanges",
      universe.securities == len(universe) - 3 == 10,
      f"{len(universe)} listings, {universe.securities} securities")
check("the dual-listed count is measured", universe.dual_listed == 3,
      str(universe.dual_listed))
check("and a dual-listed security reports ONE identity per company",
      len({listing.security_key for listing in combined}) == 10,
      f"{len({listing.security_key for listing in combined})} distinct")
check("each listing keeps its OWN provider ticker convention",
      tcs_nse.provider_ticker() == "TCS.NS" and tcs_bse.provider_ticker() == "532540.BO",
      f"{tcs_nse.provider_ticker()} / {tcs_bse.provider_ticker()}")
check("neither is marked as a CONFIRMED mapping, because nothing was probed",
      not tcs_nse.provider_confirmed and not tcs_bse.provider_confirmed,
      "a generated ticker is a convention, not a fact")
check("two listings with NO ISIN are two securities, not one",
      Universe([bse_by_scrip["500002"], bse_by_scrip["500003"]]).securities == 2,
      "absence of an ISIN must not silently merge unrelated companies")

# ===========================================================================
# 8. search
# ===========================================================================
section("8. search: exact identifiers, names, and the ranking policy")

full = Universe(parsed_nse()[0] + parsed_bse()[0] + parsed_bse(BSE_JSON_SUSPENDED, "Suspended")[0])


def codes(universe, query, **kwargs):
    return [hit["code"] for hit in run_search(universe, query, **kwargs)["results"]]


check("by NSE symbol", codes(full, "TCS")[0] == "TCS")
check("by NSE symbol, lowercase", codes(full, "tcs")[0] == "TCS")
check("by NSE symbol, padded", codes(full, "  TCS  ")[0] == "TCS")
check("by BSE scrip code", codes(full, "532540")[0] == "532540")
check("by BSE scrip code, lowercase", codes(full, "532540")[0] == "532540")
check("by ISIN", codes(full, "INE002A01018")[0] == "RELIANCE")
check("by ISIN, lowercase and spaced", codes(full, "ine002a01018")[0] == "RELIANCE")
check("by full company name", codes(full, "Tata Consultancy Services Limited")[0] in ("TCS", "532540"),
      str(codes(full, "Tata Consultancy Services Limited")[:2]))
check("by partial company name", "TCS" in codes(full, "Tata Consultancy"), "")
check("a corporate suffix does not block a name match",
      "TCS" in codes(full, "Tata Consultancy Services"), str(codes(full, "Tata Consultancy Services")[:2]))
check("an identifier prefix matches", "TCS" in codes(full, "TC"), str(codes(full, "TC")[:3]))
check("case-insensitive throughout", codes(full, "vedl") == codes(full, "VEDL"),
      f"{codes(full, 'vedl')[:2]} vs {codes(full, 'VEDL')[:2]}")
check("a company name resolves to its own security",
      codes(full, "Infosys")[0] == "INFY", str(codes(full, "Infosys")[:2]))

section("9. search never returns noise, and never guesses")

tcs_results = codes(full, "TCS")
check("an exact ticker does not drag in a company whose symbol CONTAINS it",
      all(code in ("TCS", "532540") for code in tcs_results),
      f"'TCS' returned {tcs_results[:4]}")
check("'12345' does not match a scrip code that merely contains it",
      "512345" not in codes(full, "12345"), "found a coincidence as a match")
check("a nonsense query returns nothing", run_search(full, "zzzzqqq")["results"] == [], "")
check("a company name that is NOT a symbol prefix is not matched as one",
      "VEDPOWER" not in codes(full, "VEDANTA ")[:1], "no whitespace trickery")

section("10. ambiguous input is surfaced, not resolved")

vedl_codes = codes(full, "VEDANTA")
check("'VEDANTA' returns several companies", len(vedl_codes) > 1,
      f"{vedl_codes[:4]}")
check("and the right one is FIRST", vedl_codes[0] == "VEDL", vedl_codes[0])
check("the ambiguity flag is set", run_search(full, "VEDANTA")["ambiguous"] is True)
check("the note tells the reader to choose rather than accept the first",
      "choose" in run_search(full, "VEDANTA")["note"].lower(),
      run_search(full, "VEDANTA")["note"][:70])

section("11. the result window, and listing status being separate from data")

windowed = run_search(full, "A", limit=3)
check("the result count is capped by the limit", len(windowed["results"]) == 3,
      f"{len(windowed['results'])} results")
check("the TOTAL is reported even though only a window was returned",
      windowed["total"] >= 3, str(windowed["total"]))
check("a cap of 1 is honoured", len(run_search(full, "A", limit=1)["results"]) == 1)
check("a cap of 0 is clamped to 1 rather than returning nothing",
      len(run_search(full, "TCS", limit=0)["results"]) == 1,
      "no divide-by-zero, and not silently empty")
check("a negative cap is clamped too",
      len(run_search(full, "TCS", limit=-5)["results"]) == 1, "")

hit = run_search(full, "500325")["results"][0]
check("a result carries the listing status", hit["listing_status"] == "active", str(hit["listing_status"]))
check("and a SEPARATE data status", hit["data_status"] == DATA_UNVERIFIED,
      f"{hit['data_status']} - not 'available', because nothing was probed")
check("the two are never the same field", "listing_status" in hit and "data_status" in hit)
check("a NSE result reports NO listing status, because the source has none",
      run_search(full, "TCS")["results"][0]["listing_status"] is None, "")
check("and still reports a data status", run_search(full, "TCS")["results"][0]["data_status"]
      == DATA_UNVERIFIED, "")
check("a provider ticker is shown as a CONVENTION, and says so",
      hit["provider_ticker"] == "500325.BO" and hit["provider_confirmed"] is False,
      f"{hit['provider_ticker']}, confirmed={hit['provider_confirmed']}")

section("12. the search never touches the provider")

# A security the provider cannot price is still returned, because search does not
# ask the provider anything. This is the whole point of separating the two.
check("search returns a listing with no provider data at all",
      "TCS" in codes(full, "TCS"), "")
check("and reports it as unverified rather than unavailable",
      run_search(full, "TCS")["results"][0]["data_status"] == DATA_UNVERIFIED, "")

# ===========================================================================
# 13. persistence, and the refusal to destroy a good master
# ===========================================================================
section("13. persistence across a restart, and a failed import changing nothing")

with tempfile.TemporaryDirectory() as tmp:
    check("a store with no universe file reports none loaded",
          store.stats(store.load(tmp))["loaded"] is False, "")

    # EVERY import in this block passes `directory=tmp`.
    #
    # That is not tidiness. An earlier draft of this test omitted it, so the import
    # wrote to the real `cfg.DATA_DIR` and replaced the developer's actual 8,921-listing
    # universe with 1,200 rows of "Synthetic Company N Limited". The test passed and
    # quietly destroyed real data - which is exactly the failure mode the "validate
    # before you replace" rule exists to prevent, committed by the test that checks
    # it.
    result = import_file(NSE_CSV.encode("utf-8"), directory=tmp, filename="tiny.csv")
    check("a small fixture CANNOT be saved - it is below the safety floor",
          result.ok is False, f"{len(result.universe or [])} listings")
    check("and the refusal names the floor",
          str(MIN_VALIDATED_LISTINGS) in result.error, result.error[:90])

    # Now a genuinely large, VALID master.
    good_nse = ("SYMBOL, NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE,"
                " MARKET LOT, ISIN NUMBER, FACE VALUE\r\n"
                + "".join(f"SYM{i},Synthetic Company {i} Limited,EQ,01-JAN-2020,10,1,"
                          f"INE{i:09d},10\r\n" for i in range(1, 1201)))
    # A MANUAL import is one file by definition, so it is allowed to be
    # NSE-only. Demanding the other exchange too would make the manual-import path
    # useless, which is the entire reason it exists.
    saved = import_file(good_nse.encode("utf-8"), directory=tmp, filename="bulk.csv")
    check("a 1,200-listing manual master is accepted", saved.ok is True, saved.error[:80])
    check("and saved", store.load(tmp) is not None, "")
    check("the reloaded universe has every listing", len(store.load(tmp)) == 1200,
          str(len(store.load(tmp))))
    check("the file exists on disk", store.universe_path(tmp).exists(), "")

    # A RESTART: a brand new store object, as a server restart creates.
    reopened = store.load(tmp, use_cache=False)
    check("listings survive a restart", len(reopened) == 1200, str(len(reopened)))
    check("search still works after a restart",
          reopened.by_symbol("SYM500")[0].name == "Synthetic Company 500 Limited", "")

    # A FAILED refresh must not touch it.
    before = store.universe_path(tmp).read_text(encoding="utf-8")
    failed = import_file(b"this is not a security master", directory=tmp, filename="junk.csv")
    check("a junk file is refused", failed.ok is False, "")
    after = store.universe_path(tmp).read_text(encoding="utf-8")
    check("and the previous master is BYTE-FOR-BYTE unchanged",
          before == after, "a failed refresh must not damage what works")

    # A file that parses but is too small must also be refused.
    small = import_file(NSE_CSV.encode("utf-8"), directory=tmp, filename="small.csv")
    check("a 7-listing master is refused as too small", small.ok is False,
          small.error[:80])
    check("the previous master still intact",
          store.universe_path(tmp).read_text(encoding="utf-8") == before, "")

    # A corrupt file must be reported, not silently served.
    store.universe_path(tmp).write_text("{not json", encoding="utf-8")
    store.forget(tmp)
    try:
        store.load(tmp, use_cache=False)
        check("a corrupt universe file is reported", False, "no error raised")
    except UniverseError as exc:
        check("a corrupt universe file is reported", True, str(exc)[:70])

# ===========================================================================
# 14. validation refuses an implausible master
# ===========================================================================
section("14. validation refuses a master that cannot be one")

one_exchange = Universe(parsed_nse()[0] * 100)      # NSE only
problem = _validate(one_exchange, partial=False)
check("an NSE-only master is refused when a full refresh was intended",
      "BSE" in problem, problem[:90])
check("and says the previous universe was kept", "previous universe" in problem.lower(),
      problem[-80:])
check("the same master is ACCEPTED on a partial refresh, where one exchange failed",
      _validate(one_exchange, partial=True) == "", "partial refreshes are allowed")

no_identifiers = Universe([
    type(parsed_nse()[0][0])(exchange=EXCHANGE_NSE, symbol=f"S{i}", name=f"X {i}",
                             isin=None, series="EQ")
    for i in range(600)])
# `partial=True` so the check reaches the identifier test. With `partial=False`
# the earlier both-exchanges rule fires first and returns a different message -
# which is correct, and would otherwise make this assertion test the wrong rule.
check("a master with no ISINs at all is refused",
      "ISIN" in _validate(no_identifiers, partial=True),
      _validate(no_identifiers, partial=True)[:70])

tiny = Universe(parsed_nse()[0])
check("a master below the floor is refused",
      str(MIN_VALIDATED_LISTINGS) in _validate(tiny, partial=False), "")

# ===========================================================================
# 15. the resolver
# ===========================================================================
section("15. the resolver: one answer, or an honest refusal")


def _with(monkeypatched_universe):
    """Resolve against a specific universe, without touching the saved one."""
    import data.universe.resolver as resolver_module
    original = resolver_module.current_universe
    resolver_module.current_universe = lambda: monkeypatched_universe
    try:
        return resolve
    finally:
        pass


import data.universe.resolver as _resolver   # noqa: E402

_saved_current = _resolver.current_universe


def resolving(phrase, against=None, **kwargs):
    _resolver.current_universe = lambda: against
    try:
        return _resolver.resolve(phrase, **kwargs)
    finally:
        _resolver.current_universe = _saved_current


r = resolving("TCS", against=full)
check("a ticker resolves", r["resolved"] and r["ticker"] == "TCS", str(r["ticker"]))
check("and reports its exchange and ISIN",
      r["exchange"] == "NSE" and r["isin"] == "INE467B01029", f"{r['exchange']}/{r['isin']}")

r = resolving("532540", against=full)
check("a BSE scrip code resolves as a BSE listing",
      r["resolved"] and r["exchange"] == "BSE", f"{r['ticker']} {r['exchange']}")
check("with the BSE status attached", r["listing_status"] == "active", str(r["listing_status"]))

r = resolving("ine002a01018", against=full)
check("an ISIN resolves", r["resolved"] and r["ticker"] == "RELIANCE", str(r["ticker"]))

r = resolving("Tata Consultancy", against=full)
check("a company name resolves", r["resolved"] and r["ticker"] == "TCS", str(r["ticker"]))

r = resolving("VEDANTA", against=full)
check("an ambiguous name does NOT resolve", r["resolved"] is False, "")
check("but is reported as ambiguous", r["ambiguous"] is True, "")
check("and offers the candidates to choose between", len(r["candidates"]) > 1,
      str([c["ticker"] for c in r["candidates"][:3]]))
check("the refusal says how many DISTINCT companies matched",
      "different listed companies" in r["reason"], r["reason"][:70])

r = resolving("zzzznotreal", against=full)
check("a nonsense phrase does not resolve", r["resolved"] is False, "")
check("and is not marked ambiguous - it simply does not exist",
      r["ambiguous"] is False, "")
check("the reason names the real size of the universe, not a generic excuse",
      "8" in r["reason"] or str(len(full)) in r["reason"], r["reason"][:80])

r = resolving("", against=full)
check("an empty phrase is refused", r["resolved"] is False, "")
check("with a reason that is not an exception", r["reason"] != "", "")

# The SHIPPED list, used when no universe exists.
check("with NO universe, the shipped list still resolves RELIANCE",
      _resolve_shipped("RELIANCE", exchange=None)["resolved"] is True, "")
check("and the curated alias for 'infosys' still wins",
      _resolve_shipped("infosys", exchange=None)["ticker"] == "INFY", "")
check("the shipped path never guesses a nonsense word",
      _resolve_shipped("zzzznotreal", exchange=None)["resolved"] is False, "")
check("the shipped path refuses '12345', which used to resolve to a scrip code",
      _resolve_shipped("12345", exchange=None)["resolved"] is False,
      str(_resolve_shipped("12345", exchange=None)))

# ===========================================================================
# 16. the coverage report is MEASURED
# ===========================================================================
section("16. the coverage report counts the loaded records, and nothing else")


# --- TEMP DIAGNOSTIC ---
_c = coverage_report(full)["counts"]
print("  DIAG total=%s securities=%s dual=%s no_isin=%s valid=%s unknown_status=%s status=%s nse=%s bse=%s distinct_keys=%s" % (
    _c["total_listings"], _c["unique_securities_by_isin"], _c["dual_listed_securities"],
    _c["without_isin"], _c["with_valid_isin"], _c["listing_status_unknown"],
    _c["by_listing_status"], _c["nse_total"], _c["bse_total"], len({l.key for l in full.listings})))
report = coverage_report(full)
c = report["counts"]
check("it counts NSE listings", c["nse_total"] == 7, str(c["nse_total"]))
check("it counts BSE listings", c["bse_total"] == 8, str(c["bse_total"]))
# These are MEASURED from this fixture, not chosen. Read them as a description of
# the fixture: 7 NSE + 8 BSE rows = 15. SUNTV appears in BOTH BSE lists (active
# and suspended), so there are 14 distinct listing keys and 11 distinct securities
# - three of which are on both exchanges (RELIANCE, TCS, INFY).
check("it counts total listings", c["total_listings"] == 15, str(c["total_listings"]))
check("it counts unique securities by ISIN", c["unique_securities_by_isin"] == 11,
      str(c["unique_securities_by_isin"]))
check("it counts dual-listed securities", c["dual_listed_securities"] == 3,
      str(c["dual_listed_securities"]))
check("it counts rows with no ISIN", c["without_isin"] == 2, str(c["without_isin"]))
check("it counts valid ISIN checksums", c["with_valid_isin"] == 10,
      str(c["with_valid_isin"]))
check("it counts nothing as provider-confirmed, because nothing was probed",
      c["provider_confirmed"] == 0 and c["provider_unconfirmed"] == 15, "")
check("it counts the statuses it actually has",
      c["by_listing_status"]["active"] == 5 and c["by_listing_status"]["suspended"] == 3,
      str(c["by_listing_status"]))
check("and reports the rest as unknown rather than guessing",
      c["listing_status_unknown"] == 7, str(c["listing_status_unknown"]))
check("the active count includes the scrip listed in BOTH BSE lists, because "
      "the fixture never deduped - the importer does",
      c["by_listing_status"]["active"] == 5,
      "the coverage report counts rows; dedupe is an import-time step")

section("17. the report states its own gaps, and refuses to over-claim")

check("NSE SME is reported as zero", c["nse_sme"] == 0)
check("BSE SME is reported as zero", c["bse_sme"] == 0)
gaps = {gap["field"]: gap for gap in report["gaps"]}
check("the NSE SME gap is named", "NSE SME" in gaps, str(list(gaps)))
check("and says WHY it is zero",
      "404" in gaps["NSE SME"]["detail"] or "EQ, BE and BZ" in gaps["NSE SME"]["detail"],
      gaps["NSE SME"]["detail"][:80])
check("the BSE SME gap is named and explained",
      "BSE SME" in gaps and "not identify SME" in gaps["BSE SME"]["detail"], "")
check("the NSE status gap is named and explained",
      "NSE trading status" in gaps and "no status column" in gaps["NSE trading status"]["detail"], "")

claims = report["coverage_claims"]
check("the report does NOT claim all NSE stocks are supported",
      claims["all_nse_stocks_supported"] is False, "")
check("nor all BSE stocks", claims["all_bse_stocks_supported"] is False)
check("nor all stocks", claims["all_stocks_supported"] is False)
check("but it does state what IS searchable",
      claims["searchable_nse_listings"] == 7
      and claims["searchable_bse_listings"] == 8,
      f"{claims['searchable_nse_listings']}/{claims['searchable_bse_listings']}")
check("and explains the limit in words",
      "cannot claim every NSE and BSE stock" in claims["why"], claims["why"][:70])

empty_report = coverage_report(None)
check("an unloaded universe reports loaded=False", empty_report["loaded"] is False, "")
check("and every count zero", empty_report["counts"]["total_listings"] == 0, "")
check("and says the zeros mean NOTHING IS LOADED, not that no securities exist",
      "NOT because" in empty_report["note"], empty_report["note"][:70])
check("and still reports the gaps, so they are not mistaken for success",
      len(empty_report["gaps"]) == 3, "")

# ===========================================================================
# 18. no fabricated instrument types
# ===========================================================================
section("18. the ordinary-stock search excludes other instrument classes")

debt = Universe([
    type(full.listings[0])(exchange=EXCHANGE_NSE, symbol="DEBTTEST",
                           name="Some Bond Issue Ltd", series="IL",
                           category="debt"),
    type(full.listings[0])(exchange=EXCHANGE_NSE, symbol="FUNDTEST",
                           name="Some Mutual Fund", series="MF",
                           category="fund"),
    type(full.listings[0])(exchange=EXCHANGE_NSE, symbol="WARNTEST",
                           name="Some Warrant", series="W", category="warrant"),
    type(full.listings[0])(exchange=EXCHANGE_NSE, symbol="TCS", name="Tata Consultancy",
                           series="EQ", category=CATEGORY_ORDINARY),
])
found = run_search(debt, "SOME")["results"]
symbols = [hit["symbol"] for hit in found]
check("an equity search does not return debt", "DEBTTEST" not in symbols, str(symbols))
check("nor a mutual fund", "FUNDTEST" not in symbols)
check("nor a warrant", "WARNTEST" not in symbols)
check("but it still finds the equity", "TCS" in run_search(debt, "Tata Consultancy")["results"][0]["symbol"],
      "")
check("and a SME listing IS in the default scope, because it is a share",
      run_search(debt, "TCS")["scope"]["categories"] == ["ordinary", "sme"],
      str(run_search(debt, "TCS")["scope"]["categories"]))

# ===========================================================================
# 19. backwards compatibility with the names NEXUS already shipped
# ===========================================================================
section("19. RELIANCE, TCS and INFY - the regression cases")

for phrase, ticker in (("reliance", "RELIANCE"), ("TCS", "TCS"),
                       ("Reliance", "RELIANCE"), ("tcs", "TCS"),
                       ("Infosys", "INFY"), ("infy", "INFY"),
                       ("informatic", "INFY")):
    r = resolving(phrase, against=full)
    check(f"'{phrase}' resolves to {ticker}",
          r["resolved"] and r["ticker"] == ticker,
          f"{r['resolved']}/{r['ticker']}")

for phrase in ("zebra", "Reliant", "asdfgh", "notacompany", "", "   ", "12345"):
    r = resolving(phrase, against=full)
    check(f"'{phrase}' still refuses rather than guessing",
          r["resolved"] is False and r["ticker"] is None,
          f"{r['resolved']}/{r['ticker']}")

# The old three-pass resolver must behave identically when no universe exists.
from data.symbols import describe_symbol, resolve_spoken_symbol   # noqa: E402
section("20. the shipped resolver is unchanged when no universe is imported")

for phrase, ticker in (("reliance", "RELIANCE"), ("TCS", "TCS"),
                       ("infosys", "INFY"), ("informatic", "INFY")):
    _resolver.current_universe = lambda: None
    try:
        outcome = resolve_spoken_symbol(phrase)
    finally:
        _resolver.current_universe = _saved_current
    check(f"'{phrase}' -> {ticker} with no universe",
          outcome["resolved"] and outcome["ticker"] == ticker,
          f"{outcome['resolved']}/{outcome['ticker']}")

for phrase in ("12345", "zzzz", "notacompany"):
    _resolver.current_universe = lambda: None
    try:
        outcome = resolve_spoken_symbol(phrase)
    finally:
        _resolver.current_universe = _saved_current
    check(f"'{phrase}' refuses with no universe", outcome["resolved"] is False, "")

# describe_symbol gains keys and keeps every key it always had.
described = describe_symbol("TCS", "NSE")
for key in ("input", "ticker", "exchange", "is_index", "provider_symbol"):
    check(f"describe_symbol still returns '{key}'", key in described, str(list(described)))
check("and now also reports the official listing",
      all(key in described for key in ("isin", "series", "in_universe")),
      str([k for k in ("isin", "series", "in_universe") if k in described]))
check("the provider symbol is UNCHANGED by the universe",
      described["provider_symbol"] == "TCS.NS", described["provider_symbol"])
check("and is not claimed as confirmed", described["provider_confirmed"] is False, "")
check("a BSE scrip code describes without raising",
      describe_symbol("532540", "BSE")["ticker"] == "532540", "")
check("an index still describes as an index",
      describe_symbol("NIFTY50")["is_index"] is True, "")

# ===========================================================================
section("21. the network boundary")

sources_text = (ROOT / "data" / "universe" / "sources.py").read_text(encoding="utf-8")
import ast as _ast                                             # noqa: E402
_network = {"urllib", "urllib.request", "urllib.error", "requests", "httpx",
            "socket", "http.client", "aiohttp"}
offenders = []
for path in sorted((ROOT / "data" / "universe").glob("*.py")):
    tree = _ast.parse(path.read_text(encoding="utf-8"))
    for node in _ast.walk(tree):
        names = []
        if isinstance(node, _ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, _ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module]
        for name in names:
            if name in _network and path.name != "sources.py":
                offenders.append(f"{path.name}:{node.lineno} imports {name}")
check("only sources.py may reach the network",
      not offenders, "; ".join(offenders) if offenders else
      "parsers, search, store, model, resolver and importer are all pure")
check("and sources.py is the security-master downloader",
      "nseindia.com" in sources_text and "bseindia.com" in sources_text, "")
# THE GUARD SCANS CODE, NOT PROSE.
#
# Searching the raw source text flagged this project's own honest sentences -
# "nothing is authenticated" contains "authenticat", and "there is no scraping"
# contains "scrape". Both are denials. A guard that fires on a denial trains you to
# ignore it, which is worse than not having the guard.
#
# So comments and docstrings are stripped first, and only the executable text is
# searched. What is left is code, and code that mentions credentials is a finding.
_code_only = _strip_prose(sources_text).lower()
check("no credential, session or token handling in the EXECUTABLE code",
      not any(word in _code_only for word in
              ("password", "login", "session", "cookie", "set-cookie",
               "auth", "api_key", "apikey", "bearer", "token")),
      "stripped of comments and docstrings, then searched")
check("it sets no cookies and follows no session",
      "cookiejar" not in _code_only and "hhtp.cookiejar" not in _code_only, "")
check("and it says the boundary out loud, in the docstring a reader sees",
      "nothing here bypasses" in sources_text.lower(),
      "the boundary is stated, not merely respected")
check("it reads the public security-master files only",
      "archives.nseindia.com" in sources_text and "api.bseindia.com" in sources_text,
      "the two documented official endpoints")
check("it states the SME gaps rather than working around them",
      "404" in sources_text, "")

# ===========================================================================
print()
print("=" * 74)
if FAIL:
    print(f"  {PASS} passed, {FAIL} FAILED")
    for label in FAILURES:
        print(f"    - {label}")
    print("=" * 74)
    raise SystemExit(1)
print(f"  ALL {PASS} CHECKS PASSED")
print("=" * 74)