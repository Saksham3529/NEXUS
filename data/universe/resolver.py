"""
THE CANONICAL RESOLVER.

ONE function resolves a human's words into a security, and every feature goes
through it: the command bar, the microphone, market search, analysis, trade setup,
probability, the verdict, backtesting, the watchlist, paper buy/sell, the portfolio
and the paper trade history. There is no second list and no second resolver, which
is what stops "RELIANCE" meaning one thing in search and another in voice.

WHAT IT WILL NOT DO
-------------------
It will not return a wrong security. Three rules, all non-negotiable:

  1. NO SILENT AMBIGUITY. If a phrase matches more than one security equally well,
     it returns `ambiguous: true` with the candidates and `resolved: false`. Picking
     one would mean every number on the screen after that refers to a company the
     user did not name.

  2. NO FUZZY SUBSTITUTION. "Tata Consultncy" gets a SUGGESTION LIST back, which a
     human chooses from. It never resolves to TCS by itself.

  3. LISTED IS NOT THE SAME AS ANALYSABLE. A security the provider has nothing for
     resolves fine and is reported as `data_status: unavailable`, because the
     company exists. Saying a listed company does not exist because a third-party
     price feed came up empty is the failure this whole layer was built to prevent.

THE FALLBACK IS DELIBERATE AND LOAD-BEARING
------------------------------------------
With no universe imported, resolution falls back to `config.DEFAULT_UNIVERSE` and
`config.SPOKEN_ALIASES` - the 20-symbol list NEXUS shipped with. That keeps a
first-run install, and any machine whose exchange download has never succeeded,
fully usable for the names it already supported. RELIANCE, TCS and INFY resolve on
a machine that has never reached nseindia.com.
"""

from __future__ import annotations

from typing import Optional

import config as cfg
from data.universe import store
from data.universe.model import Universe, UniverseError
from data.universe.search import (
    TIER_EXACT_IDENTIFIER,
    TIER_INSTRUMENT_PREFIX,
    TIER_NAME_SUBSTRING,
    TIER_NAME_WORD,
    TIER_SYMBOL_PREFIX,
    looks_like_isin,
    normalise,
    search,
    suggest,
)

#: How a phrase was matched, for the UI and for the tests.
MATCH_SYMBOL = "symbol"
MATCH_ISIN = "isin"
MATCH_SCRIP = "scrip_code"
MATCH_INSTRUMENT = "instrument_code"
MATCH_NAME = "company_name"
MATCH_ALIAS = "alias"
MATCH_FALLBACK = "fallback_universe"
MATCH_INDEX = "index"
MATCH_NONE = "none"


def current_universe(quiet: bool = True) -> Optional[Universe]:
    """
    The saved universe, or None.

    A broken universe file must not break search, so an `UniverseError` is swallowed
    by default and the caller falls back to the shipped list. The reason is still
    reachable through `universe_status()`, so the Settings page can show it.
    """
    try:
        return store.load()
    except UniverseError:
        if not quiet:
            raise
        return None


def universe_status() -> dict:
    """What to show about the saved universe: present, size, freshness, any error."""
    universe = current_universe()
    status = store.stats(universe)
    if universe is not None:
        status["version"] = universe.version
    return status


def resolve(phrase: str, *, exchange: Optional[str] = None,
            limit: int = 5) -> dict:
    """
    Resolve anything a person might type or say into a security.

    Returns:
        {
          "input":        exactly what was given,
          "resolved":     True only when ONE security is certain,
          "ambiguous":    True when several match equally well,
          "candidates":   the rows, always, so the UI can offer a choice,
          "ticker":       the NSE-style symbol or BSE scrip, when resolved,
          "exchange":     the exchange listing, when resolved,
          "provider_symbol": the ticker to hand the provider, when known,
          "isin":         the ISIN, when the source supplied one,
          "match":        how it matched - see MATCH_* above,
          "reason":       why it did not resolve, when it did not,
          "suggestions":  possible corrections, offered but NEVER applied,
          "source":       "universe" | "fallback" | "none",
        }
    """
    raw = str(phrase or "").strip()
    result = {
        "input": raw, "resolved": False, "ambiguous": False, "candidates": [],
        "ticker": None, "exchange": None, "provider_symbol": None, "isin": None,
        "series": None, "scrip_code": None, "name": None, "listing_status": None,
        "data_status": None, "match": MATCH_NONE, "reason": "", "suggestions": [],
        "source": "none", "key": None,
    }
    if not raw:
        result["reason"] = "Nothing was given, so there is nothing to resolve."
        return result

    # --- indices are part of the shipped universe, not the stock master -----
    upper = raw.upper().strip(" .,!?")
    from data.symbols import INDEX_ALIASES
    for alias, (name, _series) in INDEX_ALIASES.items():
        if upper == alias.upper() or upper == name.upper():
            result.update(resolved=True, ticker=alias.upper(), exchange="NSE",
                          name=name, match=MATCH_INDEX, source="fallback",
                          data_status="available")
            return result

    universe = current_universe()

    if universe is not None:
        outcome = _resolve_in_universe(universe, raw, exchange=exchange, limit=limit)
        if outcome is not None and not outcome.get("ambiguous"):
            return outcome

        # The universe could not decide, so the CURATED alias table gets its turn
        # before the answer is called ambiguous.
        #
        # This ordering is load-bearing. `SPOKEN_ALIASES` maps "infosys" -> INFY on
        # purpose, because that is what a person means when they say it. Checking
        # the universe first reported "infosys" as AMBIGUOUS across five candidates,
        # which is technically defensible and practically useless: it removed a
        # curated answer in favour of asking the user to disambiguate something
        # NEXUS already knew.
        #
        # An explicit human-curated mapping beats a fuzzy search. It does NOT beat
        # an exact universe identifier, because "TCS" typed as a ticker is more
        # certain than any alias entry.
        shipped = _resolve_shipped(raw, exchange=exchange)
        if shipped.get("resolved"):
            # Carry the official identifiers across from the universe, so an
            # alias-resolved answer still reports the ISIN and listing status.
            listing = _listing_for(universe, shipped["ticker"], shipped["exchange"])
            if listing is not None:
                enriched = _resolved(listing, MATCH_ALIAS, "universe+alias",
                                     candidates=[listing])
                enriched["resolved_from"] = "shipped alias table"
                return enriched
            return shipped

        if outcome is not None:
            return outcome

        # The universe is loaded and had nothing to say. Before falling back to the
        # shipped alias table, be honest about what was searched - saying "no stock
        # universe has been imported" while 8,921 listings sit on disk is simply a
        # false statement about this machine's own state.
        fallback = _resolve_in_fallback(raw, exchange=exchange)
        if fallback.get("resolved"):
            return fallback
        if raw.strip():
            return {
                **fallback,
                "reason": (
                    f"{raw!r} does not match any of the {len(universe):,} listings in "
                    f"NEXUS's stock universe (NSE and BSE), nor its shipped symbol "
                    f"list. NEXUS will not guess. Check the spelling, or search by "
                    f"scrip code or ISIN."),
                "suggestions": suggest(universe, raw, limit=limit),
            }

    return _resolve_in_fallback(raw, exchange=exchange)


# ---------------------------------------------------------------------------
def _resolve_in_universe(universe: Universe, raw: str, *, exchange: Optional[str],
                         limit: int = 5) -> Optional[dict]:
    """
    Try the full universe. Returns None to mean "no opinion, fall through".

    Falling through on a miss is important: the shipped alias table knows things the
    security master does not say out loud, such as that "HDFC" is a spoken name for
    a particular listing.
    """
    upper = raw.upper().strip(" .,!?")

    # --- exact identifiers, cheapest and most certain ------------------------
    exact = _first_exact(universe, upper, exchange=exchange)
    if exact is not None:
        return _resolved(exact, MATCH_SYMBOL, "universe")

    if looks_like_isin(raw):
        rows = universe.by_isin(raw)
        if rows:
            row = _pick_exchange(rows, exchange)
            if row is not None:
                return _resolved(row, MATCH_ISIN, "universe")
            return _ambiguous(raw, [_row(r) for r in rows], "universe",
                               "That ISIN is listed on both exchanges. Say which.")

    # --- the general search --------------------------------------------------
    found = search(universe, raw, limit=max(limit * 2, 8), exchange=exchange)
    rows = [_listing_from_hit(universe, hit) for hit in found["results"]]
    rows = [row for row in rows if row is not None]

    if not rows:
        return None

    top = found["results"][0]
    # A SUBSTRING match alone is not trustworthy enough to resolve on.
    #
    # "informatic" appears by coincidence inside "Response Informatics Limited"
    # (BSE scrip 538273), and that single hit was unambiguous, so the resolver
    # confidently returned it - overriding the curated alias that maps
    # "informatic" to INFY. A substring is a coincidence until proven otherwise.
    #
    # So the universe claims a resolution only for a tier it can defend: an exact
    # identifier, an official-identifier prefix, or a word in the company name. A
    # bare substring falls through to the alias table and, failing that, to the
    # "not found" answer with these hits offered as suggestions.
    if top["match_tier"] > TIER_NAME_WORD:
        return None

    # A tie at the top. Two rows at the same best tier is NOT automatically
    # ambiguous, because a dual-listed company appears once per exchange and is
    # still one company. It IS ambiguous when the tied candidates are genuinely
    # DIFFERENT securities - which is decided by counting DISTINCT securities,
    # not by counting rows.
    distinct = {row.security_key for row in rows}
    if len(distinct) <= 1:
        mapping = {TIER_EXACT_IDENTIFIER: MATCH_SYMBOL, TIER_NAME_WORD: MATCH_NAME,
                   TIER_SYMBOL_PREFIX: MATCH_SYMBOL,
                   TIER_INSTRUMENT_PREFIX: MATCH_INSTRUMENT}
        return _resolved(rows[0], mapping.get(top["match_tier"], MATCH_NAME),
                         "universe", candidates=rows)

    return _ambiguous(raw, [_row(r) for r in rows[:limit]], "universe",
                      f"{len(distinct)} different listed companies match that. "
                      f"Choose the one you meant rather than accepting the first.")


def _first_exact(universe: Universe, upper: str, *,
                 exchange: Optional[str]) -> Optional[Listing]:
    for lookup in (universe.by_symbol, universe.by_instrument):
        rows = lookup(upper)
        row = _pick_exchange(rows, exchange)
        if row is not None:
            return row
    rows = universe.by_scrip(upper)
    return _pick_exchange(rows, exchange)


def _pick_exchange(rows: list, exchange: Optional[str]):
    """
    Choose one row from several that share an identifier.

    An explicit exchange wins. Without one, a SINGLE row is unambiguous; several
    rows across exchanges are NOT, and this returns None so the caller reports the
    ambiguity rather than picking. Choosing here would be exactly the silent
    substitution the resolver exists to avoid.
    """
    if not rows:
        return None
    if exchange:
        wanted = str(exchange).upper()
        for row in rows:
            if row.exchange == wanted:
                return row
        return None
    return rows[0] if len(rows) == 1 else None


def _resolved(listing: Listing, match: str, source: str,
              candidates: Optional[list] = None) -> dict:
    return {
        "input": listing.symbol,
        "resolved": True,
        "ambiguous": False,
        "candidates": [_row(listing)] if not candidates else [_row(c) for c in candidates],
        "ticker": listing.symbol,
        "exchange": listing.exchange,
        "provider_symbol": listing.provider_ticker() or None,
        "isin": listing.isin,
        "series": listing.series,
        "scrip_code": listing.scrip_code,
        "name": listing.name,
        "listing_status": listing.listing_status,
        "data_status": "unverified",
        "match": match,
        "reason": "",
        "suggestions": [],
        "source": source,
        "key": listing.key,
    }


def _ambiguous(raw: str, candidates: list, source: str, reason: str) -> dict:
    return {
        "input": raw, "resolved": False, "ambiguous": True,
        "candidates": candidates, "ticker": None, "exchange": None,
        "provider_symbol": None, "isin": None, "series": None, "scrip_code": None,
        "name": None, "listing_status": None, "data_status": None,
        "match": MATCH_NONE, "reason": reason, "suggestions": [],
        "source": source, "key": None,
    }


def _listing_for(universe: Universe, ticker: Optional[str],
                 exchange: Optional[str]):
    """The exact universe listing for a shipped-list hit, or None."""
    if not ticker:
        return None
    rows = universe.by_symbol(str(ticker).upper())
    if not rows:
        rows = universe.by_scrip(str(ticker))
    if not rows:
        return None
    for row in rows:
        if exchange and row.exchange == str(exchange).upper():
            return row
    return rows[0] if len(rows) == 1 else None


def _row(listing: Listing) -> dict:
    return {
        "key": listing.key,
        "ticker": listing.symbol,
        "exchange": listing.exchange,
        "name": listing.name,
        "code": listing.display_code,
        "scrip_code": listing.scrip_code,
        "instrument_code": listing.instrument_code,
        "isin": listing.isin,
        "series": listing.series,
        "provider_symbol": listing.provider_ticker() or None,
        "provider_confirmed": listing.provider_confirmed,
        "listing_status": listing.listing_status,
        "listing_status_source": listing.listing_status_source,
        "data_status": "available" if listing.provider_confirmed else "unverified",
        "category": listing.category,
    }


def _listing_from_hit(universe: Universe, hit: dict):
    key = hit.get("key")
    if not key:
        return None
    return universe.listing(*str(key).split(":", 1))


# ---------------------------------------------------------------------------
def _resolve_in_fallback(raw: str, *, exchange: Optional[str]) -> dict:
    """
    The shipped 20-symbol list and its alias table.

    Calls `_resolve_shipped`, NOT `data.symbols.resolve_spoken_symbol`, and that is
    load-bearing rather than a style choice: `resolve_spoken_symbol` now consults
    this module, so calling it from here closes a cycle

        resolve -> _resolve_in_fallback -> resolve_spoken_symbol -> resolve -> ...

    which is an infinite loop, not a slow path. It presented as the whole process
    hanging with no output on any phrase the universe did not contain - which is
    every typo, so it would have broken search exactly where search is most useful.
    """
    outcome = _resolve_shipped(raw, exchange=exchange)
    if outcome.get("resolved"):
        return outcome
    return {
        "input": raw, "resolved": False, "ambiguous": False, "candidates": [],
        "ticker": None, "exchange": None, "provider_symbol": None, "isin": None,
        "series": None, "scrip_code": None, "name": None, "listing_status": None,
        "data_status": None, "match": MATCH_NONE,
        "reason": outcome.get("reason") or "That did not resolve.",
        "suggestions": [], "source": "fallback", "key": None,
    }


def _resolve_shipped(raw: str, *, exchange: Optional[str]) -> dict:
    """
    Resolve against `config.DEFAULT_UNIVERSE` and `config.SPOKEN_ALIASES`.

    This is what a first-run install has, and what a machine that has never reached
    an exchange still has. The same three passes as the original voice resolver,
    the same "never guess" rule, and no call back into this module.

    The shipped list stays useful permanently as a floor: RELIANCE, TCS and INFY
    resolve on a machine that has never reached nseindia.com.
    """
    import config as cfg
    from data.symbols import normalize_spoken

    text = str(raw or "").strip()
    if not text:
        return {"resolved": False,
                "reason": "Nothing was given, so there is nothing to resolve."}

    universe = {str(t).strip().upper() for t in cfg.DEFAULT_UNIVERSE}
    upper = text.upper().strip(" .,!?")

    if upper in universe:
        return _described(text, upper, MATCH_SYMBOL, exchange)

    normalized = normalize_spoken(text)
    if normalized:
        ticker = cfg.SPOKEN_ALIASES.get(normalized)
        if ticker and str(ticker).upper() in universe:
            return _described(text, str(ticker).upper(), MATCH_ALIAS, exchange)
        # A whole-word ticker mention inside a phrase: "analyse tcs stock for swing".
        for word in reversed([w for w in normalized.split() if w]):
            candidate = word.upper()
            if candidate in universe:
                return _described(text, candidate, MATCH_SYMBOL, exchange)

    return {
        "resolved": False,
        "reason": (
            f"{text!r} does not match a stock NEXUS supports. NEXUS will not guess "
            f"a ticker from a misheard word. Type the ticker instead. Supported: "
            f"{', '.join(sorted(universe))}."),
    }


def _described(raw: str, ticker: str, match: str,
               exchange: Optional[str]) -> dict:
    """A shipped-list hit, in the same shape the universe path returns."""
    from data.symbols import describe_symbol
    try:
        described = describe_symbol(ticker, exchange or "NSE")
    except Exception:  # noqa: BLE001
        described = {"ticker": ticker, "exchange": exchange or "NSE",
                     "provider_symbol": None, "name": None}
    return {
        "input": raw, "resolved": True, "ambiguous": False, "candidates": [],
        "ticker": described.get("ticker"), "exchange": described.get("exchange"),
        "provider_symbol": described.get("provider_symbol"),
        "name": described.get("name"), "key": None,
        "match": match, "reason": "", "suggestions": [],
        "source": "fallback", "data_status": "unverified",
        "isin": None, "series": None, "scrip_code": None, "listing_status": None,
    }


# ---------------------------------------------------------------------------
def suggest_for(phrase: str, *, limit: int = 5) -> list:
    """Possible corrections, from the universe when loaded, else from the aliases."""
    universe = current_universe()
    if universe is not None:
        return suggest(universe, phrase, limit=limit)
    cleaned = normalise(phrase)
    out = []
    for alias, ticker in cfg.SPOKEN_ALIASES.items():
        if cleaned and (cleaned in alias or alias in cleaned):
            out.append({"key": None, "exchange": "NSE", "symbol": ticker,
                        "name": alias, "code": ticker})
    return out[:limit]


def coverage(universe: Optional[Universe] = None) -> dict:
    """The measured coverage report."""
    from data.universe.importer import coverage_report
    return coverage_report(universe if universe is not None else current_universe())