"""
SEARCH over the whole universe.

WHAT "SEARCH THE ENTIRE UNIVERSE" ACTUALLY MEANS HERE
-----------------------------------------------------
Every keystroke either hits an O(1) index or a scan of ~7,700 short strings. That
is genuinely cheap - a linear scan over 7,700 pre-lowercased strings is a few
milliseconds - and it is simpler than an inverted index, which matters more here
than shaving a millisecond off a laptop that has 4 GB of RAM and no index to
maintain in memory.

What is NOT cheap, and is therefore never done here:

  * Fetching a price. Search must not touch the provider. A search that called
    yfinance for each candidate would take seconds and could rate-limit the user
    out of their own app.
  * Rendering the universe. The API returns a WINDOW (default 20 results). The
    full list is never serialised into a response, so the DOM can never contain it
    either.
  * Indicators. Nothing here computes a technical reading.

RANKING
-------
Exact identifier beats prefix beats word-start beats substring, and within a tier
shorter names beat longer ones. "TCS" must land on TCS, not on the fourteenth
company whose name happens to contain those three letters.

AMBIGUITY IS SURFACED, NOT RESOLVED
-----------------------------------
If "HDFC" matches three companies, all three are returned with a `matched_on` and
an `ambiguous` flag, and the caller is told to choose. Nothing in this module ever
picks a winner among equally-good candidates, because picking one is how a search
becomes a wrong answer.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from data.universe.model import DEFAULT_CATEGORIES, Listing

#: How many results a search returns by default. A result window, not the universe.
DEFAULT_LIMIT = 20
MAX_LIMIT = 100

# Corporate suffixes stripped when building the name index, so "Reliance Industries
# Limited" and "Reliance Industries" match the same way. Applied ONLY to the
# search index - the stored name is never modified, because the exchange's name is
# the name and it should be displayed as given.
_SUFFIXES = (
    "limited", "ltd", "ltd.", "private limited", "pvt ltd", "pvt. ltd.", "pvt",
    "corporation", "corp", "corp.", "company", "co", "co.", "inc", "inc.",
    "industries", "industry", "india", "india ltd",
)

# Words that carry no discriminating power in a company name. Used only to compute
# a "distinctive words" view for ranking, never to filter results out.
_NOISE = {"the", "and", "of", "for", "in", "at", "by", "to", "a", "an"}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_ISIN_SHAPE = re.compile(r"^ine[0-9a-z]{9}[0-9]$")


def normalise(text: str) -> str:
    """
    Fold a string for comparison: lowercase, strip accents, collapse punctuation.

    Accent folding matters more than it looks: a user typing "Nestle" and a source
    writing "Nestlé" are the same company, and a search that misses on a diacritic
    looks broken.

    Nothing is stripped beyond punctuation and accents - digits and letters are
    both kept, so a scrip code and an ISIN normalise cleanly.
    """
    folded = unicodedata.normalize("NFKD", str(text or ""))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = _NON_ALNUM.sub(" ", folded.lower())
    return " ".join(folded.split())


def strip_suffixes(normalised: str) -> str:
    """Drop trailing corporate words. Only ever used for the search index."""
    words = normalised.split()
    while words and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def build_search_text(listing: Listing) -> str:
    """
    The one lowercase string a candidate is matched against.

    Deliberately built from the official identifiers AND the name, with and without
    corporate suffixes, because all of these are real ways people search:

        RELIANCE            -> the symbol
        500325              -> the BSE scrip code
        INE002A01018       -> the ISIN
        Reliance Industries -> the name
    """
    parts = [
        listing.symbol,
        listing.scrip_code,
        listing.instrument_code,
        listing.isin,
        listing.name,
        strip_suffixes(normalise(listing.name)),
        normalise(listing.name),
    ]
    return " | ".join(p for p in parts if p)


def build_search_fields(listing: Listing) -> tuple:
    """
    Pre-normalised search fields: `(identifiers, name, name_without_suffixes)`.

    Computed ONCE per listing at index time rather than on every keystroke. Folding
    a string costs a Unicode normalisation plus a regex, and doing it for four
    identifiers plus the name across 8,921 listings on every character typed
    measured at around half a second per keystroke - unusable in a search box.

    `identifiers` carries a weight so that among equally good matches the NSE
    symbol outranks the BSE scrip code, which outranks the instrument code, which
    outranks the ISIN. A user typing a ticker means the ticker.
    """
    identifiers = []
    for value, weight in ((listing.symbol, 0), (listing.scrip_code, 1),
                          (listing.instrument_code, 2), (listing.isin, 3)):
        if not value:
            continue
        token = normalise(value).replace(" ", "")
        if token:
            identifiers.append((token, weight))
    name = normalise(listing.name)
    return (identifiers, name, strip_suffixes(name))


#: Match tiers, best first. The index IS the priority, so ranking is a cheap
#: integer comparison.
#:
#: WHAT matched is ranked above HOW well it matched. An earlier version put every
#: identifier prefix above every name match, which put "VEDANT ASSET LIMITED"
#: (BSE instrument code VEDANT...) above "Vedanta Limited" for the query "VEDANTA".
#: That is technically a prefix match and practically nonsense, so name matches now
#: outrank identifier prefixes and an exact identifier still beats everything.
#: Ranked by what matched, then by how AUTHORITATIVE the thing that matched is.
#:
#: The subtlety is that not all identifiers are equal. An NSE trading symbol, a BSE
#: scrip code and an ISIN are OFFICIAL identifiers a person types deliberately.
#: BSE's `scrip_id` is a short display string, closer to a nickname, and it is the
#: field most likely to collide by accident.
#:
#: Two rankings, both driven by real queries:
#:
#:   "rel"     -> RELIANCE must beat "Reliance Power Limited". A ticker prefix is a
#:                deliberate act; a company whose name starts with the same letters
#:                is not. So symbol/scrip/ISIN prefixes outrank name matches.
#:
#:   "VEDANTA" -> "Vedanta Limited" must beat "VEDANT ASSET LIMITED" (BSE
#:                instrument code VEDANT...). So an INSTRUMENT-code prefix ranks
#:   like a coincidence: below any real name match.
#:
#: There is deliberately no "substring of an identifier" tier at all. See `_score`
#: for the two confidently-wrong answers it produced before it was removed.
TIER_EXACT_IDENTIFIER = 0     # a symbol, scrip code, instrument code or ISIN matched exactly
TIER_SYMBOL_PREFIX = 1        # an OFFICIAL identifier starts with the query
TIER_NAME_WORD = 2             # a word in the company name starts with the query
TIER_INSTRUMENT_PREFIX = 3     # a display string starts with the query - weakest
TIER_NAME_SUBSTRING = 4        # the query appears somewhere inside a name
TIER_NONE = 9

#: Exchange preference used only to break an exact tie. NSE first because it is the
#: listing most NEXUS users mean, and because the fallback path has always
#: defaulted to NSE. It never outranks a better match.
_EXCHANGE_RANK = {"NSE": 0, "BSE": 1}


def looks_like_isin(query: str) -> bool:
    return bool(_ISIN_SHAPE.match(normalise(query).replace(" ", "")))


def search(universe, query: str, *, limit: int = DEFAULT_LIMIT,
           exchange: Optional[str] = None,
           categories=DEFAULT_CATEGORIES,
           include_unavailable: bool = True) -> dict:
    """
    Search the universe.

    `include_unavailable` is True by default and must stay that way: a security the
    provider has nothing for is still a real, listed security, and hiding it would
    mean the stock directory quietly changed shape depending on whether a third
    party happened to be reachable.
    """
    # `limit or DEFAULT_LIMIT` was wrong: 0 is falsy, so an explicit `limit=0`
    # silently became the default of 20. None means "not supplied"; every other
    # value is honoured and then clamped.
    limit = DEFAULT_LIMIT if limit is None else max(1, min(int(limit), MAX_LIMIT))
    categories = set(categories or DEFAULT_CATEGORIES)
    wanted_exchange = str(exchange).upper() if exchange else None

    cleaned = normalise(query)
    # Keep the punctuation-stripped form for scrip codes and ISINs, which contain
    # none of it but are often typed with spaces or dashes.
    alnum = cleaned.replace(" ", "")
    upper = str(query or "").strip().upper()

    if not cleaned and not alnum:
        return {"query": str(query or ""), "results": [], "total": 0,
                "limit": limit, "scope": _scope(categories, wanted_exchange),
                "note": ""}

    # --- exact identifiers first: O(1), and they are what people usually mean ---
    exact: list = []
    seen = set()

    def take(listing: Optional[Listing]):
        if listing is not None and id(listing) not in seen:
            seen.add(id(listing))
            exact.append(listing)

    if upper:
        for listing in universe.by_symbol(upper):
            take(listing)
        for listing in universe.by_scrip(upper):
            take(listing)
        for listing in universe.by_instrument(upper):
            take(listing)
    if alnum:
        for listing in universe.by_isin(alnum):
            take(listing)

    results = []
    for listing in exact:
        if not _in_scope(listing, categories, wanted_exchange):
            continue
        results.append((TIER_EXACT_IDENTIFIER, 0, listing))

    # Once an identifier has matched EXACTLY, weaker identifier matches are noise.
    #
    # Searching "TCS" used to also return West Coast Paper Mills, because its NSE
    # symbol WSTCSTPAPR happens to contain those three letters. It ranked last, but
    # it was still in the result window, and a user looking at a list that contains
    # an unrelated paper company after typing a ticker has been given a wrong answer
    # even if it is at the bottom.
    best_tier = TIER_EXACT_IDENTIFIER if results else None
    suppress_below = best_tier if best_tier is not None else None

    # --- then the scan ---------------------------------------------------
    if len(results) < limit and cleaned:
        scored = []
        for index, listing in enumerate(universe.listings):
            if id(listing) in seen:
                continue
            if not _in_scope(listing, categories, wanted_exchange):
                continue
            score = _score(universe.fields_at(index), cleaned, upper)
            if score[0] == TIER_NONE:
                continue
            if suppress_below is not None and score[0] > TIER_NAME_SUBSTRING:
                continue
            scored.append((score[0], score[1], listing))
            seen.add(id(listing))
        scored.sort(key=_rank_key)
        results.extend(scored)

    total = len(results)
    window = results[:limit]
    # Ambiguity is about DIFFERENT SECURITIES, not about how many rows came back.
    # A dual-listed company appears once per exchange and is still one company, so
    # counting rows reported every dual-listed match as ambiguous - which is a
    # warning the user can do nothing about, and training them to ignore it.
    top_tier = window[0][0] if window else TIER_NONE
    tied = {row[2].security_key for row in window if row[0] == top_tier}
    ambiguous = len(tied) > 1

    return {
        "query": str(query or ""),
        "results": [_hit(listing, tier, distance) for tier, distance, listing in window],
        "total": total,
        "limit": limit,
        "ambiguous": ambiguous and total > 1,
        "scope": _scope(categories, wanted_exchange),
        "note": _note(total, limit, ambiguous),
    }


def _score(fields, cleaned: str, upper: str) -> tuple:
    """
    Score one candidate against PRE-NORMALISED fields. Returns `(tier, distance)`.

    The order below is the whole ranking policy, and it is deliberately
    "what matched" before "how well":

      1. exact symbol, scrip code, instrument code or ISIN
      2. the company NAME
      3. an identifier as a PREFIX          ("RELI" -> RELIANCE)
      4. the name as a substring            ("consult" -> Tata Consultancy)
      5. an identifier as a substring       (a scrip code typed with a typo)

    A user typing "VEDANTA" means the company Vedanta. BSE happens to carry an
    instrument code starting "VEDANT" for a different company, and that must not
    outrank the obvious answer - which is why a name match beats an identifier
    prefix.

    No `normalise()` call appears here. That is the whole point of precomputing the
    fields; calling it here is what made search take half a second per keystroke.

    `fields` is `Universe.fields_at(index)`: `(identifiers, name, name_stripped)`.
    """
    identifiers, name, stripped = fields
    alnum_query = cleaned.replace(" ", "")

    # --- identifiers ------------------------------------------------------
    # EXACT and PREFIX only. There is deliberately NO substring match on an
    # identifier, because substring matching on identifiers produces confidently
    # wrong answers:
    #
    #   "12345"      -> scrip code 512345   (a real BSE security)
    #   "informatic" -> scrip code 538273   (a real BSE security)
    #
    # Both were found by the test suite. A scrip code typed with a leading fragment
    # is a PREFIX query and is already handled below; anything else matching inside
    # an identifier is a coincidence, and NEXUS resolving a coincidence into a
    # ticker is precisely the failure this resolver exists to prevent.
    #
    # The tier differs by identifier KIND: an official symbol, scrip code or ISIN
    # prefix outranks a company name, while BSE's display `scrip_id` ranks below it.
    for token, weight in identifiers:
        if upper and token == upper:
            return (TIER_EXACT_IDENTIFIER, weight)
    official_prefix = None
    display_prefix = None
    for token, weight in identifiers:
        if not (cleaned and (token.startswith(cleaned)
                             or token.startswith(alnum_query))):
            continue
        # weight 0 = symbol, 1 = scrip code, 2 = instrument code, 3 = ISIN.
        if weight == 2:
            display_prefix = (TIER_INSTRUMENT_PREFIX, weight)
        elif official_prefix is None:
            official_prefix = (TIER_SYMBOL_PREFIX, weight)
    if official_prefix is not None:
        return official_prefix
    if not name:
        return display_prefix if display_prefix else (TIER_NONE, 0)
    if cleaned and (cleaned in name.split() or name.startswith(cleaned)
                    or stripped.startswith(cleaned)):
        return (TIER_NAME_WORD, len(name))
    if display_prefix is not None:
        return display_prefix
    if cleaned and (cleaned in name or cleaned in stripped):
        return (TIER_NAME_SUBSTRING, len(name))
    return (TIER_NONE, 0)


def alnum_of(text: str) -> str:
    return text.replace(" ", "")


def _rank_key(row) -> tuple:
    tier, distance, listing = row
    # Tier first. Then the exchange, so a dual-listed company shows its NSE row
    # first at an equal score. Then the shorter name, then alphabetical, so the
    # ordering is STABLE across runs. A list that reshuffles between two identical
    # requests looks unstable even when it is not.
    return (tier, _EXCHANGE_RANK.get(listing.exchange, 9), distance,
            len(listing.name), listing.symbol)


def _in_scope(listing: Listing, categories: set, exchange: Optional[str]) -> bool:
    if exchange and listing.exchange != exchange:
        return False
    return listing.category in categories


def _hit(listing: Listing, tier: int, distance: int) -> dict:
    """One result row. Carries the identifiers AND the listing status, separately."""
    return {
        "key": listing.key,
        "exchange": listing.exchange,
        "symbol": listing.symbol,
        "name": listing.name,
        "code": listing.display_code,
        "scrip_code": listing.scrip_code,
        "instrument_code": listing.instrument_code,
        "isin": listing.isin,
        "series": listing.series,
        "category": listing.category,
        "security_type": listing.security_type,
        # LISTING: what the exchange says, or None because nobody said.
        "listing_status": listing.listing_status,
        "listing_status_source": listing.listing_status_source,
        # PROVIDER: a mapping that is conventional, not one that was confirmed.
        "provider_ticker": listing.provider_ticker(),
        "provider_confirmed": listing.provider_confirmed,
        "data_status": ("available" if listing.provider_confirmed
                        else "unverified"),
        "matched_on": _matched_on(listing, tier),
        "match_tier": tier,
    }


def _matched_on(listing: Listing, tier: int) -> str:
    """Which identifier or field earned this row its place. Never guessed."""
    return {
        TIER_EXACT_IDENTIFIER: "exact identifier",
        TIER_NAME_WORD: "company name",
        TIER_SYMBOL_PREFIX: "identifier prefix",
        TIER_INSTRUMENT_PREFIX: "exchange display code",
        TIER_NAME_SUBSTRING: "company name (partial)",
    }.get(tier, "unknown")


def _scope(categories: set, exchange: Optional[str]) -> dict:
    return {"categories": sorted(categories),
            "exchange": exchange,
            "label": ("stocks only, no debt, funds or warrants"
                      if set(categories) <= set(DEFAULT_CATEGORIES)
                      else "all instrument types")}


def _note(total: int, limit: int, ambiguous: bool) -> str:
    parts = []
    if total > limit:
        parts.append(f"{total} matches; showing the first {limit}. Narrow it with the "
                     f"exchange filter.")
    else:
        parts.append(f"{total} match{'es' if total != 1 else ''}.")
    if ambiguous:
        parts.append("More than one listed company matches that - choose the one you "
                     "meant rather than accepting the first.")
    return " ".join(parts)


def suggest(universe, query: str, *, limit: int = 5) -> list:
    """
    Possible corrections for a query that matched nothing.

    A SUGGESTION LIST ONLY. It is never applied automatically, because silently
    converting a misspelled company name into a different company is exactly the
    failure this whole layer exists to prevent. The caller shows the list; the
    person picks.
    """
    cleaned = normalise(query)
    if not cleaned:
        return []
    scored = []
    for index, listing in enumerate(universe.listings):
        text = universe.text_at(index)
        # Cheap subsequence containment - "tata" is a subsequence of "tcs"? No,
        # so only genuine containment and single-edit neighbours qualify.
        distance = _edit_distance_at_most(cleaned, text, 2)
        if distance is None:
            continue
        scored.append((distance, len(listing.name), listing))
    scored.sort(key=lambda row: (row[0], row[1], row[2].symbol))
    return [
        {"key": listing.key, "exchange": listing.exchange, "symbol": listing.symbol,
         "name": listing.name, "code": listing.display_code, "distance": distance}
        for distance, _n, listing in scored[:limit]
    ]


def _edit_distance_at_most(query: str, haystack: str, limit: int) -> Optional[int]:
    """
    Levenshtein distance against the identifier fields only, capped at `limit`.

    Scoped to identifiers on purpose: running edit distance over company names would
    offer "Tata Consultancy" for "TCS", which is a correct association to draw from
    the alias table and an absurd one to draw from a typo search.
    """
    if not query:
        return None
    best = None
    for token in re.split(r"[ |]+", haystack):
        if not token or abs(len(token) - len(query)) > limit:
            continue
        distance = _levenshtein(query, token, limit)
        if distance is not None and (best is None or distance < best):
            best = distance
    return best


def _levenshtein(a: str, b: str, limit: int) -> Optional[int]:
    if abs(len(a) - len(b)) > limit:
        return None
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        best = i
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            current.append(value)
            if value < best:
                best = value
        if best > limit:
            return None
        previous = current
    distance = previous[-1]
    return distance if distance <= limit else None