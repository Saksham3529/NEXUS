"""
SYMBOLS AND EXCHANGES
=====================
Turning what a human types into what a data source expects.

THE MESS THIS EXISTENCE OF THIS MODULE ASSUMES
----------------------------------------------
    "reliance"        a human, typing
    "RELIANCE"        a ticker on a screen
    "RELIANCE.NS"     yfinance's name for NSE
    "RELIANCE.BO"     yfinance's name for BSE
    "NIFTY"           an index, not a company
    "NIFTY50"         also an index
    "^NSEI"           yfinance's name for NIFTY 50

Getting this wrong does not raise an error. It returns *a different company's
data*, or silently nothing. That is the most dangerous class of bug in a
market tool: not a crash, but a plausible wrong number. So all of it is
funnelled through here, tested once, and used everywhere.
"""

from __future__ import annotations

import re

EXCHANGE_NSE = "NSE"
EXCHANGE_BSE = "BSE"

VALID_EXCHANGES = (EXCHANGE_NSE, EXCHANGE_BSE)

# yfinance suffixes. Both are conventions of that library, not of the exchanges.
YF_SUFFIX = {EXCHANGE_NSE: ".NS", EXCHANGE_BSE: ".BO"}

# Index aliases -> (canonical name, yfinance symbol).
#
# Deliberately explicit rather than heuristic. Guessing that any symbol
# containing "NIFTY" is an index would eventually match an ETF and hand back
# the wrong series, so the list is closed: if a name is not here, it is treated
# as an equity and will simply fail to resolve.
INDEX_ALIASES: dict[str, tuple[str, str]] = {
    "NIFTY": ("NIFTY 50", "^NSEI"),
    "NIFTY50": ("NIFTY 50", "^NSEI"),
    "NIFTY_50": ("NIFTY 50", "^NSEI"),
    "^NSEI": ("NIFTY 50", "^NSEI"),
    "SENSEX": ("SENSEX", "^BSESN"),
    "S&P_BSE_SENSEX": ("SENSEX", "^BSESN"),
    "BSESN": ("SENSEX", "^BSESN"),
    "^BSESN": ("SENSEX", "^BSESN"),
    "BANKNIFTY": ("NIFTY BANK", "^NSEBANK"),
    "NIFTYBANK": ("NIFTY BANK", "^NSEBANK"),
    "FINNIFTY": ("NIFTY FINANCIAL SERVICES", "NIFTY_FIN_SERVICE.NS"),
    "MIDCPNIFTY": ("NIFTY MIDCAP 50", "^NSEMDCP50"),
    "NIFTYNXT50": ("NIFTY NEXT 50", "^NSEMDCP150"),
}

# What a bare ticker is allowed to look like. Deliberately permissive on dots
# (HDFC.BANK style) and dashes, restrictive on everything else, because a
# ticker that reaches the network malformed is a wasted request at best.
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9._&-]{0,24}$")


def is_index(symbol: str) -> bool:
    """True when the symbol names a known index rather than an equity."""
    return _clean(symbol) in INDEX_ALIASES


def canonical_index_name(symbol: str) -> str | None:
    """Human-readable index name, or None if it is not an index."""
    entry = INDEX_ALIASES.get(_clean(symbol))
    return entry[0] if entry else None


# ---------------------------------------------------------------------------
# Spoken symbols
# ---------------------------------------------------------------------------
# Punctuation and filler that carries no meaning in speech. "&" becomes "and"
# because "L&T" is read aloud as "L and T", and the suffix strip makes
# "Tata Consultancy Services Limited" and "Tata Consultancy Services" match.
_SPOKEN_NOISE = re.compile(r"[^\w\s&]+", re.UNICODE)
_SPOKEN_SPACES = re.compile(r"\s+")
_SPOKEN_SUFFIXES = (
    " limited", " ltd", " corporation", " corp", " company", " co",
    " industries", " industry", " private", " pvt",
)


def normalize_spoken(text: str) -> str:
    """
    Reduce a spoken phrase to the shape `SPOKEN_ALIASES` is keyed on.

    Lowercased, punctuation stripped, "&" spelled out, whitespace collapsed, and
    trailing corporate suffixes removed. Kept separate from the lookup so it can
    be tested on its own - a bug in here shows up as "TCS does not match", which
    is a very different fault from "the alias table is wrong".
    """
    cleaned = _SPOKEN_NOISE.sub(" ", str(text or "").lower())
    cleaned = cleaned.replace("&", " and ")
    cleaned = _SPOKEN_SPACES.sub(" ", cleaned).strip()

    # Only trailing suffixes, and only one pass each, so "State Bank of India"
    # is untouched while "Infosys Limited" loses its "limited".
    changed = True
    while changed:
        changed = False
        for suffix in _SPOKEN_SUFFIXES:
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 2:
                cleaned = cleaned[: -len(suffix)].strip()
                changed = True
    return cleaned


def resolve_spoken_symbol(phrase: str) -> dict:
    """
    Resolve something a person said into a ticker NEXUS supports.

    Returns:
        {
            "input":     exactly what was heard,
            "resolved":  True only if the phrase names a supported ticker,
            "ticker":    the ticker, or None,
            "matched":   the alias key that matched, or None,
            "reason":    why it did not resolve, when it did not,
        }

    THE STOCK UNIVERSE IS CONSULTED FIRST
    ------------------------------------
    When a security master has been imported, this resolves against all ~7,700
    listed NSE and BSE equities rather than the shipped 20-symbol list. The shape of
    the return value is unchanged, so every existing caller - the command bar, the
    microphone, the voice panels - gets the wider coverage without knowing.

    With no universe imported it falls through to exactly the three passes below,
    so a first-run install behaves precisely as it always did.

    NEVER GUESSES. Three passes, in order of confidence:

      1. The phrase is already a supported ticker            "TCS"  -> TCS
      2. The phrase, normalised, is a known alias            "infosys" -> INFY
      3. Nothing matches, and `resolved` is False

    There is no fuzzy fallback. No edit-distance, no "closest name", no
    single-letter search. A near miss returns unresolved, because a wrong ticker
    is the one failure a voice interface must not have: it silently sends the
    user to a different company than they named and every number on the screen
    then refers to something else.

    An AMBIGUOUS phrase is also unresolved. If the universe offers several equally
    good matches, the answer is "choose one", not "the first one".
    """
    import config as cfg

    raw = str(phrase or "").strip()

    # --- the universe, when one has been imported -------------------------
    # Imported lazily and defensively: `resolve_spoken_symbol` is on the voice hot
    # path, and a universe file that is somehow unreadable must not break speech.
    try:
        from data.universe.resolver import current_universe, resolve as _resolve
        if current_universe() is not None:
            outcome = _resolve(raw)
            if outcome.get("resolved"):
                return {
                    "input": raw,
                    "resolved": True,
                    "ticker": outcome["ticker"],
                    "matched": outcome.get("match") or outcome["ticker"],
                    "reason": "",
                }
            if outcome.get("ambiguous") or (outcome.get("candidates")
                                            and not outcome.get("resolved")):
                names = ", ".join(
                    f"{c['ticker']} ({c['exchange']})"
                    for c in outcome["candidates"][:4])
                return {
                    "input": raw,
                    "resolved": False,
                    "ticker": None,
                    "matched": None,
                    "reason": (
                        f"{raw!r} matches more than one listed security: {names}. "
                        f"NEXUS will not guess which one you meant. Say the ticker "
                        f"or the scrip code instead."),
                }
    except Exception:  # noqa: BLE001 - speech must not fail on the universe
        pass

    result = {"input": raw, "resolved": False, "ticker": None, "matched": None,
              "reason": ""}
    if not raw:
        result["reason"] = "Nothing was heard, so there is nothing to resolve."
        return result

    universe = set(cfg.DEFAULT_UNIVERSE)

    # --- pass 1: already a ticker -----------------------------------------
    upper = raw.upper().strip(" .,!?")
    if upper in universe:
        result.update(resolved=True, ticker=upper, matched=upper)
        return result

    # An index name is part of the supported universe too.
    for alias, (name, _) in INDEX_ALIASES.items():
        if upper == alias.upper() or upper == name.upper():
            result.update(resolved=True, ticker=alias.upper(), matched=upper)
            return result

    # --- pass 2: a known alias --------------------------------------------
    normalized = normalize_spoken(raw)
    if not normalized:
        result["reason"] = "That contained no usable words."
        return result

    ticker = cfg.SPOKEN_ALIASES.get(normalized)
    if ticker is not None:
        # Belt and braces: the table is also asserted against the universe in
        # the test suite, so a bad edit fails the build rather than this call.
        if ticker not in universe:
            result["reason"] = (
                f"{normalized!r} maps to {ticker}, which is not in the supported "
                "universe. This is a NEXUS bug, not a bad transcription.")
            return result
        result.update(resolved=True, ticker=ticker, matched=normalized)
        return result

    # A whole-word ticker mention inside a phrase: "analyse tcs stock for swing".
    words = [w for w in normalized.split() if w]
    for word in reversed(words):
        candidate = word.upper()
        if candidate in universe:
            result.update(resolved=True, ticker=candidate, matched=candidate)
            return result

    # --- pass 3: no match, and we say so ----------------------------------
    supported = ", ".join(sorted(universe))
    result["reason"] = (
        f"{raw!r} does not match a stock NEXUS supports. NEXUS will not guess a "
        f"ticker from a misheard word. Type the ticker instead. Supported: {supported}."
    )
    return result


def normalize_exchange(exchange: str | None) -> str:
    """
    Validate an exchange name, defaulting to NSE.

    Raises ValueError rather than guessing, because silently analysing an NSE
    listing when the user asked for BSE is a wrong answer, not a partial one.
    """
    if exchange is None or not str(exchange).strip():
        return EXCHANGE_NSE
    candidate = str(exchange).strip().upper()
    if candidate in ("NS", ".NS"):
        return EXCHANGE_NSE
    if candidate in ("BO", ".BO"):
        return EXCHANGE_BSE
    if candidate not in VALID_EXCHANGES:
        raise ValueError(
            f"Unsupported exchange {exchange!r}. NEXUS covers {', '.join(VALID_EXCHANGES)}."
        )
    return candidate


def clean_symbol(symbol: str) -> str:
    """
    Upper-case and trim, keeping only what a ticker legitimately contains.

    This does NOT resolve anything - it just tidies. Use `describe_symbol` for
    a full resolution.
    """
    return str(symbol or "").strip().upper()


def _clean(symbol: str) -> str:
    return clean_symbol(symbol).replace(" ", "")


def describe_symbol(symbol: str, exchange: str = EXCHANGE_NSE) -> dict:
    """
    Resolve a user-supplied symbol into everything the providers need.

    Accepts almost anything a person might reasonably type:
        "reliance", " RELIANCE ", "RELIANCE.NS", "nifty50", "NIFTY"

    Returns:
        {
          "input":    exactly what the user typed,
          "ticker":   bare ticker, e.g. "RELIANCE"  (or "NIFTY 50" for indices),
          "exchange": "NSE",
          "is_index":  False,
          "provider_symbol": "RELIANCE.NS",
        }

    Raises:
        ValueError: if the symbol is empty or malformed.
    """
    from data.errors import InvalidSymbol  # local import keeps this module dependency-free

    raw = str(symbol or "").strip()
    if not raw:
        raise InvalidSymbol("No symbol was supplied.", hint="Enter a ticker such as RELIANCE.")

    exchange = normalize_exchange(exchange)
    key = _clean(raw)

    # --- Index? ---------------------------------------------------------
    if key in INDEX_ALIASES:
        name, provider_symbol = INDEX_ALIASES[key]
        return {
            "input": raw,
            "ticker": name,
            "exchange": exchange,
            "is_index": True,
            "provider_symbol": provider_symbol,
        }

    # --- Already provider-qualified? -------------------------------------
    # Accept ".NS" / ".BO" so a symbol copied out of any existing tool works.
    upper = key
    if upper.endswith(".NS"):
        return {"input": raw, "ticker": upper[:-3], "exchange": EXCHANGE_NSE,
                "is_index": False, "provider_symbol": upper}
    if upper.endswith(".BO"):
        return {"input": raw, "ticker": upper[:-3], "exchange": EXCHANGE_BSE,
                "is_index": False, "provider_symbol": upper}

    # --- A bare equity ticker --------------------------------------------
    if not _TICKER_RE.match(upper):
        raise InvalidSymbol(
            f"{raw!r} is not a valid ticker symbol.",
            symbol=raw,
            hint="Tickers use letters, digits and . _ - only, e.g. RELIANCE or M&M.",
        )

    # --- The official listing, when a security master has been imported ----
    #
    # The five keys above are what every existing caller reads, and they are
    # computed exactly as they always were. The universe only ADDS official
    # identifiers, and it can only add them - it never overrides a ticker or an
    # exchange that has already been decided, because silently changing either
    # would change what every analysis page means.
    described = {
        "input": raw,
        "ticker": upper,
        "exchange": exchange,
        "is_index": False,
        "provider_symbol": upper + YF_SUFFIX[exchange],
    }

    official = _official_listing(upper, exchange)
    if official is not None:
        described["isin"] = official.get("isin")
        described["series"] = official.get("series")
        described["scrip_code"] = official.get("scrip_code")
        described["company_name"] = official.get("name")
        described["listing_status"] = official.get("listing_status")
        described["security_key"] = official.get("security_key")
        described["in_universe"] = True
        # A CONVENTIONAL provider ticker, not a confirmed one. `.NS` / `.BO` is
        # this provider's naming convention, and it is applied as a convention -
        # `provider_confirmed` stays False until a real request returned data for
        # it. Reporting an unverified mapping as verified is the failure this
        # distinction exists to prevent.
        described["provider_confirmed"] = bool(official.get("provider_confirmed"))
    else:
        described["isin"] = None
        described["series"] = None
        described["scrip_code"] = None
        described["company_name"] = None
        described["listing_status"] = None
        described["security_key"] = None
        described["in_universe"] = False
        described["provider_confirmed"] = False

    return described


def _official_listing(ticker: str, exchange: str) -> Optional[dict]:
    """
    Look a ticker up in the imported security master, or None if there is none.

    Deliberately narrow: a BSE scrip code typed as a "ticker" is found here, which
    is what makes `532540` work anywhere a ticker is accepted. It returns None
    rather than raising when the universe is missing or unreadable, because
    `describe_symbol` is called on paths where a broken universe file must not be
    the thing that breaks the page.
    """
    try:
        from data.universe.resolver import current_universe
        universe = current_universe()
    except Exception:  # noqa: BLE001
        return None
    if universe is None:
        return None

    rows = universe.by_symbol(ticker)
    if not rows:
        rows = universe.by_scrip(ticker)
    if not rows:
        return None
    for row in rows:
        if row.exchange == exchange:
            listing = row
            break
    else:
        listing = rows[0]
    return {
        "isin": listing.isin,
        "series": listing.series,
        "scrip_code": listing.scrip_code,
        "name": listing.name,
        "listing_status": listing.listing_status,
        "security_key": listing.security_key,
        "provider_confirmed": listing.provider_confirmed,
    }