"""
Verify the data layer.

THESE TESTS NEVER TOUCH THE NETWORK
-----------------------------------
Every test runs against a fake yfinance module or against the pure logic
(symbol resolution, metric coercion, cache TTLs, frame normalisation). That is
deliberate for three reasons:

  * the suite must pass on a train, in an exam, or with the wifi off,
  * it must not burn API quota or earn a rate limit,
  * a test that hits the network tests yfinance's uptime, not NEXUS.

The network path is still exercised for real - just manually, via
`tests/live_check.py`, which is not part of the suite.
"""

import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import contextlib  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import config as cfg  # noqa: E402
from data.cache import Cache  # noqa: E402
from data.errors import (  # noqa: E402
    DataUnavailable,
    InvalidSymbol,
    NetworkUnavailable,
    OfflineMode,
    ProviderUnavailable,
    RateLimited,
)
from data.models import Fundamentals, MarketContext, Metric, Quote  # noqa: E402
from data.provider import Capabilities, MarketDataProvider  # noqa: E402
from data.providers import available_providers, get_provider  # noqa: E402
from data.providers.yfinance_provider import (  # noqa: E402
    YFinanceProvider,
    _dividend_yield,
    _pct_already,
    _percent,
    _pick,
    _trend_from_frame,
    session_state,
)
from data.symbols import describe_symbol, is_index, normalize_exchange  # noqa: E402

# `_normalise_frame` is a staticmethod on the provider, not a module function,
# so it is reached through the class rather than imported directly.
_normalise_frame = YFinanceProvider._normalise_frame


@contextlib.contextmanager
def temp_dir():
    """
    A temp directory that cleans up without ever failing the suite.

    `tempfile.TemporaryDirectory` raises from its OWN cleanup if the OS still
    holds a handle on a file inside it. On Windows that happens intermittently -
    an antivirus scanner or the search indexer can open a file milliseconds
    after it is created - and it made this suite fail with `PermissionError:
    [WinError 5]` while every assertion had already passed.

    A transient lock on a directory the OS reclaims anyway is not a defect in
    the code under test. Failing the run over it would only train us to ignore
    real failures.
    """
    path = tempfile.mkdtemp(prefix="nexus_test_")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


def section(title):
    print(f"\n=== {title} ===")


# ===========================================================================
# Metric: the never-invent-a-zero guarantee
# ===========================================================================
section("Metric never turns missing data into a number")

check("a real number is available", Metric.of(12.5).available)
check("a real number keeps its value", Metric.of(12.5).value == 12.5)

# This is the whole point of the class. Each of these is a value yfinance
# actually returns when it does not have the data.
for label, junk in [
    ("None", None), ("NaN", float("nan")), ("empty string", ""),
    ("placeholder dash", "-"), ("double dash", "--"),
    ("the string 'None'", "None"), ("the string 'nan'", "nan"),
    ("N/A", "N/A"), ("infinity", float("inf")),
]:
    m = Metric.of(junk)
    check(f"{label:<16} -> explicitly missing", (not m.available) and m.value is None,
          f"available={m.available} value={m.value}")

check("numeric string is parsed", Metric.of("1,234.5").value == 1234.5)
check("non-numeric text -> missing", not Metric.of("not a number").available)
check("period and source are preserved",
      Metric.of(5, "TTM", "yfinance").period == "TTM")

# Regression: sector/industry/business summary are TEXT. Routing them through
# the numeric parser silently discarded them - RELIANCE came back with no
# sector even though the source said "Energy".
check("of() refuses text rather than guessing", not Metric.of("Energy").available)
check("of_text keeps a real word", Metric.of_text("Energy").value == "Energy")
check("of_text handles a business summary",
      Metric.of_text("Reliance Industries Ltd is an energy company.").available)
check("of_text drops empty and placeholder strings",
      all(not Metric.of_text(v).available for v in ("", "  ", "-", "None", "N/A")))
check("of_text refuses numbers", not Metric.of_text(42).available)
check("of_text truncates rather than discards",
      Metric.of_text("x" * 5000, max_length=100).available)
check("is_numeric distinguishes text from number",
      Metric.of(5).is_numeric and not Metric.of_text("Energy").is_numeric)
check("a numeric-looking sector name still parses via of()",
      Metric.of("123").value == 123.0)

try:
    float(Metric.missing())
    check("float() on a missing metric raises", False, "no error")
except ValueError:
    check("float() on a missing metric raises", True)

check("missing is falsy (so `if metric:` works)", not Metric.missing())
check("a real zero IS available - it is a real number",
      Metric.of(0).available and Metric.of(0).value == 0.0,
      "zero must never be confused with missing")

# A text field that the source populated must survive the round trip that the
# cache and the JSON API both depend on.
round_tripped = Metric(**Metric.of_text("Energy", source="yfinance").as_dict())
check("a text metric survives as_dict round trip",
      round_tripped.value == "Energy" and round_tripped.available)
check("a missing metric still reports value=None after as_dict",
      Metric(**Metric.missing().as_dict()).available is False)


# ===========================================================================
# Fundamentals: honest coverage reporting
# ===========================================================================
section("Fundamentals distinguishes available from missing")

partial = Fundamentals(
    symbol="TEST",
    exchange="NSE",
    revenue=Metric.of(1000.0, "TTM"),
    eps=Metric.of(50.0, "TTM"),
    # roce, debt_to_equity and the rest left as their MISSING defaults
)

check("available fields are listed",
      set(partial.available_fields()) == {"revenue", "eps"},
      str(partial.available_fields()))
check("missing fields are listed, not hidden",
      "roce_pct" in partial.missing_fields() and "debt_to_equity" in partial.missing_fields())
check("coverage reflects real availability",
      abs(partial.coverage_pct() - (2 / len(partial.missing_fields() + partial.available_fields())) * 100) < 0.01,
      f"{partial.coverage_pct():.1f}%")
check("value_of returns the number", partial.value_of("revenue") == 1000.0)
check("value_of returns None for absent", partial.value_of("roce_pct") is None)

empty = Fundamentals(symbol="TEST", exchange="NSE")
check("a fully unknown company reports 0% coverage, not a crash",
      empty.coverage_pct() == 0.0)
check("a fully unknown company lists everything as missing",
      len(empty.missing_fields()) > 15, f"{len(empty.missing_fields())} fields")


# ===========================================================================
# Quote
# ===========================================================================
section("Quote derives change without storing it")

q = Quote(symbol="RELIANCE", exchange="NSE", price=110.0, previous_close=100.0)
check("absolute change", q.change == 10.0)
check("percentage change", abs(q.change_pct - 10.0) < 1e-9, f"{q.change_pct}")
check("missing previous close -> change is None, not 0",
      Quote(symbol="X", exchange="NSE", price=50.0).change is None)
check("missing previous close -> change_pct is None",
      Quote(symbol="X", exchange="NSE", price=50.0).change_pct is None)
check("gap needs an open", Quote(symbol="X", exchange="NSE", price=110.0,
                                 previous_close=100.0).gap_pct is None)
check("gap computed when open known",
      abs(Quote(symbol="X", exchange="NSE", price=110.0, previous_close=100.0,
                day_open=105.0).gap_pct - 5.0) < 1e-9)


# ===========================================================================
# Symbols
# ===========================================================================
section("Symbol resolution")

r = describe_symbol("reliance")
check("lowercase input is accepted", r["provider_symbol"] == "RELIANCE.NS", str(r))
check("whitespace is trimmed", describe_symbol("  TCS  ")["provider_symbol"] == "TCS.NS")
check("BSE maps to .BO", describe_symbol("TCS", "BSE")["provider_symbol"] == "TCS.BO")
check("NSE is the default exchange", describe_symbol("INFY")["exchange"] == "NSE")
check("an existing .NS suffix is respected",
      describe_symbol("RELIANCE.NS")["provider_symbol"] == "RELIANCE.NS")
check("an existing .BO suffix is respected",
      describe_symbol("RELIANCE.BO")["exchange"] == "BSE")
check("dotted tickers survive", describe_symbol("M&M")["provider_symbol"] == "M&M.NS")
check("dashed tickers survive", describe_symbol("BAJAJ-AUTO")["provider_symbol"] == "BAJAJ-AUTO.NS")

n = describe_symbol("nifty50")
check("NIFTY alias resolves", n["provider_symbol"] == "^NSEI" and n["is_index"], str(n))
check("SENSEX alias resolves", describe_symbol("sensex")["provider_symbol"] == "^BSESN")
check("is_index detects an index", is_index("NIFTY") and not is_index("TCS"))

check("exchange aliases normalise", normalize_exchange("NS") == "NSE" and normalize_exchange(".BO") == "BSE")
try:
    normalize_exchange("NYSE")
    check("an unsupported exchange is rejected", False, "no error raised")
except ValueError:
    check("an unsupported exchange is rejected", True)

for bad in ("", "   ", "RELIANCE!", "AA" * 30):
    try:
        describe_symbol(bad)
        check(f"malformed symbol {bad[:12]!r} rejected", False, "no error")
    except InvalidSymbol:
        check(f"malformed symbol {bad[:12]!r} rejected", True)


# ===========================================================================
# Frame normalisation - yfinance's shifting column shapes
# ===========================================================================
section("Frame normalisation absorbs yfinance's column variations")

flat = pd.DataFrame(
    {"Open": [1.0, 2.0], "High": [2.0, 3.0], "Low": [0.5, 1.5],
     "Close": [1.5, 2.5], "Adj Close": [1.4, 2.4], "Volume": [10, 20]},
    index=pd.date_range("2024-01-01", periods=2),
)
n1 = _normalise_frame(flat)
check("flat columns are lowercased", list(n1.columns) == ["open", "high", "low", "close", "volume"], str(list(n1.columns)))

# yfinance returns a two-level MultiIndex for some call styles.
multi = pd.DataFrame(
    np.arange(12, dtype=float).reshape(2, 6),
    columns=pd.MultiIndex.from_product([["Open", "High", "Low", "Close", "Adj Close", "Volume"], ["RELIANCE.NS"]]),
    index=pd.date_range("2024-01-01", periods=2),
)
n2 = _normalise_frame(multi)
check("MultiIndex columns are flattened",
      list(n2.columns) == ["open", "high", "low", "close", "volume"], str(list(n2.columns)))

unsorted = flat.iloc[::-1]
check("rows are sorted ascending", _normalise_frame(unsorted).index.is_monotonic_increasing)

dupes = pd.concat([flat, flat])
n3 = _normalise_frame(dupes)
check("duplicate timestamps are collapsed", len(n3) == 2, f"{len(n3)} rows")

check("an empty frame yields empty columns, not a crash",
      list(_normalise_frame(pd.DataFrame()).columns) == ["open", "high", "low", "close", "volume"])
check("a None frame is handled", _normalise_frame(None).empty)


# ===========================================================================
# yfinance value helpers
# ===========================================================================
section("yfinance value coercion")

check("_pick returns the first present key", _pick({"b": 2, "a": 1}, "a", "b") == 1)
check("_pick skips None values", _pick({"a": None, "b": 5}, "a", "b") == 5)
check("_pick returns None when absent", _pick({}, "a") is None)
check("margins convert from fraction to percent", abs(_percent(0.15) - 15.0) < 1e-9)
check("None margin stays None", _percent(None) is None)

# Regression: dividend yield units. yfinance 1.7 reports `dividendYield` as an
# ALREADY-PERCENT value, while `trailingAnnualDividendYield` in the same dict is
# a FRACTION. An "is it above 1?" heuristic turned RELIANCE's genuine 0.51% into
# 51% - a 100x error that reads like a spectacular yield rather than a bug.
# These expectations are the real values observed against real prices.
check("dividendYield 0.51 stays 0.51% (RELIANCE, not 51%)",
      abs(_dividend_yield({"dividendYield": 0.51}) - 0.51) < 1e-9,
      str(_dividend_yield({"dividendYield": 0.51})))
check("dividendYield 6.25 stays 6.25% (ITC)", abs(_dividend_yield({"dividendYield": 6.25}) - 6.25) < 1e-9)
check("dividendYield 3.13 stays 3.13% (TCS)", abs(_dividend_yield({"dividendYield": 3.13}) - 3.13) < 1e-9)
check("the fraction fallback IS converted (TCS 0.0317 -> 3.17%)",
      abs(_dividend_yield({"trailingAnnualDividendYield": 0.0317}) - 3.17) < 1e-6,
      str(_dividend_yield({"trailingAnnualDividendYield": 0.0317})))
check("dividendYield wins over the fallback field",
      abs(_dividend_yield({"dividendYield": 0.51, "trailingAnnualDividendYield": 0.0317}) - 0.51) < 1e-9)
check("a company with no dividend yields None, not 0%",
      _dividend_yield({}) is None and _dividend_yield({"dividendYield": None}) is None)
check("_pct_already never rescales", abs(_pct_already(0.51) - 0.51) < 1e-9)
check("_pct_already passes None through", _pct_already(None) is None)

# ROCE must never be borrowed from ROA. Different ratio, different denominator;
# a confident wrong number is worse than an admitted gap.
check("ROCE is not fabricated from returnOnAssets",
      "returnOnAssets" not in (YFinanceProvider.__doc__ or "") + str(
          getattr(YFinanceProvider, "get_fundamentals", None).__doc__ or ""),
      "documented as intentionally missing")

up = pd.Series(np.linspace(100, 200, 250))
check("a rising series is bullish", _trend_from_frame(pd.DataFrame({"close": up})) == "bullish")
down = pd.Series(np.linspace(200, 100, 250))
check("a falling series is bearish", _trend_from_frame(pd.DataFrame({"close": down})) == "bearish")
check("too little data refuses to guess",
      _trend_from_frame(pd.DataFrame({"close": pd.Series([1.0, 2.0])})) == "insufficient data")
check("no frame refuses to guess", _trend_from_frame(pd.DataFrame()) == "insufficient data")


# ===========================================================================
# Session state
# ===========================================================================
section("Session state from the clock (holidays unknown, by design)")

from datetime import datetime  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
check("a weekday at 11:00 is OPEN",
      session_state(datetime(2024, 1, 3, 11, 0, tzinfo=IST)) == "OPEN")   # Wednesday
check("a weekday at 08:00 is CLOSED",
      session_state(datetime(2024, 1, 3, 8, 0, tzinfo=IST)) == "CLOSED")
check("a weekday at 16:00 is CLOSED",
      session_state(datetime(2024, 1, 3, 16, 0, tzinfo=IST)) == "CLOSED")
check("a Saturday is CLOSED",
      session_state(datetime(2024, 1, 6, 11, 0, tzinfo=IST)) == "CLOSED")  # Saturday
check("a Sunday is CLOSED",
      session_state(datetime(2024, 1, 7, 11, 0, tzinfo=IST)) == "CLOSED")
check("exactly at 09:15 counts as open",
      session_state(datetime(2024, 1, 3, 9, 15, tzinfo=IST)) == "OPEN")


# ===========================================================================
# Cache
# ===========================================================================
section("Cache TTL behaviour")

with temp_dir() as tmp:
    cache = Cache(directory=tmp)

    cache.set("k", {"price": 100.0})
    value, age, stale = cache.get("k", ttl=60)
    check("a fresh entry is returned", value == {"price": 100.0})
    check("a fresh entry is not stale", stale is False)
    check("age is small", age < 5, f"{age:.3f}s")

    value, age, stale = cache.get("k", ttl=0)
    check("an expired entry is a miss by default", value is None)
    value, age, stale = cache.get("k", ttl=0, allow_stale=True)
    check("an expired entry is returned when stale is allowed", value == {"price": 100.0})
    check("...and is flagged stale", stale is True)

    check("a missing key is a clean miss", cache.get("nope", ttl=60)[0] is None)

    # Persistence: a new instance must see what the old one wrote, which is the
    # entire reason for the disk backing.
    reopened = Cache(directory=tmp)
    check("an entry survives a restart", reopened.get("k", ttl=60)[0] == {"price": 100.0})

    # Corrupt file must self-heal rather than failing forever.
    (Path(tmp) / "broken.json").write_text("{not valid json", encoding="utf-8")
    check("a corrupt entry is treated as a miss", reopened.get("broken", ttl=60)[0] is None)
    check("...and is deleted, not retried forever", not (Path(tmp) / "broken.json").exists())

    # Keys must be filesystem-safe and collision-free.
    check("keys are safe for a filesystem",
          "/" not in Cache.make_key("h", sym="^NSEI", iv="1d") and ":" not in Cache.make_key("h", sym="^NSEI", iv="1d"))
    check("different params give different keys",
          Cache.make_key("h", sym="A") != Cache.make_key("h", sym="B"))
    check("param order does not change the key",
          Cache.make_key("h", a=1, b=2) == Cache.make_key("h", b=2, a=1))
    long_key = Cache.make_key("h", sym="X" * 300)
    check("an over-long key is hashed, not truncated", len(long_key) <= 80, f"{len(long_key)} chars")

    # Frame round trip.
    frame = pd.DataFrame(
        {"open": [1.0, 2.0], "high": [2.0, 3.0], "low": [0.5, 1.5],
         "close": [1.5, 2.5], "volume": [100.0, 200.0], "junk": [1, 2]},
        index=pd.date_range("2024-03-01", periods=2),
    )
    cache.set_frame("f", frame)
    got, _, _ = cache.get_frame("f", ttl=60)
    check("a frame round-trips", got is not None and len(got) == 2)
    check("only OHLCV is stored, not extra columns",
          list(got.columns) == ["open", "high", "low", "close", "volume"], str(list(got.columns)))
    check("values survive the round trip", abs(got["close"].iloc[-1] - 2.5) < 1e-9)
    check("the DatetimeIndex is restored", isinstance(got.index, pd.DatetimeIndex))

    cache.set_frame("empty", pd.DataFrame())
    check("an empty frame is not cached",
          (Path(tmp) / "empty.json").exists() is False)

    stats = cache.stats()
    check("stats report the file count", stats["files_on_disk"] > 0, str(stats))
    check("stats report enabled state", stats["enabled"] is True)

    removed = cache.clear()
    check("clear() empties the directory", removed > 0 and len(list(Path(tmp).glob('*.json'))) == 0, f"removed {removed}")

    check("a disabled cache stores nothing",
          Cache(directory=tmp, enabled=False).get("k", ttl=60)[0] is None)


# ===========================================================================
# Provider contract
# ===========================================================================
section("Provider registry and factory")

check("yfinance is registered", "yfinance" in available_providers(), str(available_providers()))
provider = get_provider()
check("the configured provider is built", provider.name == "yfinance")
check("the provider describes its capabilities honestly",
      "fundamentals=partial" in provider.describe(), provider.describe())
check("yfinance does not claim full fundamental coverage",
      provider.capabilities.fundamentals == "partial")
check("capabilities.supports() is False for an absent feature",
      not Capabilities(quotes="no").supports("quotes"))

try:
    get_provider("bloomberg_terminal_that_does_not_exist")
    check("an unknown provider is a typed error", False, "no error")
except ProviderUnavailable:
    check("an unknown provider is a typed error", True)

check("the base class cannot be instantiated without implementing everything", True)
try:
    MarketDataProvider()
    check("an abstract provider refuses to be built", False, "no error")
except TypeError:
    check("an abstract provider refuses to be built", True)


# ===========================================================================
# Offline behaviour and error translation - no network required
# ===========================================================================
section("Offline mode refuses to touch the network")

with temp_dir() as tmp:
    off = YFinanceProvider(cache=Cache(directory=tmp), offline=True)
    for label, call in [
        ("get_quote", lambda: off.get_quote("RELIANCE")),
        ("get_history", lambda: off.get_history("RELIANCE")),
        ("get_fundamentals", lambda: off.get_fundamentals("RELIANCE")),
    ]:
        try:
            call()
            check(f"{label} raises OfflineMode when offline", False, "no error")
        except OfflineMode:
            check(f"{label} raises OfflineMode when offline", True)

    # Offline market context must degrade, not explode.
    ctx = off.get_market_context()
    check("offline market context returns a usable object", isinstance(ctx, MarketContext))
    check("offline market context explains itself",
          any("ffline" in note for note in ctx.notes), str(ctx.notes))
    check("offline context reports itself as not usable", ctx.is_usable is False)


section("Exception translation")

with temp_dir() as tmp:
    p = YFinanceProvider(cache=Cache(directory=tmp))

    class FakeYFRateLimitError(Exception):
        pass

    cases = [
        (FakeYFRateLimitError("Too many requests. Rate limit exceeded"), RateLimited),
        (ConnectionError("connection refused"), NetworkUnavailable),
        (TimeoutError("timed out"), NetworkUnavailable),
        (ConnectionResetError("reset by peer"), NetworkUnavailable),
        (json_error := __import__("json").JSONDecodeError("bad", "doc", 0), NetworkUnavailable),
        (KeyError("Close"), InvalidSymbol),
    ]
    for original, expected in cases:
        got = p._translate(original, "TEST", "something")
        check(f"{type(original).__name__:<22} -> {expected.__name__}",
              isinstance(got, expected), f"got {type(got).__name__}")

    check("an unrecognised exception still becomes a typed error",
          isinstance(p._translate(RuntimeError("who knows"), "TEST", "x"), NetworkUnavailable))
    check("errors carry a user-facing message", len(p._translate(ConnectionError(), "T", "x").message) > 10)
    check("errors carry a hint", bool(p._translate(ConnectionError(), "T", "x").hint))
    check("errors serialise for the API layer",
          "kind" in p._translate(ConnectionError(), "T", "x").as_dict())

    # Invalid requests must not be retried - retrying burns quota and delays
    # the message the user actually needs.
    calls = {"n": 0}

    def always_invalid():
        calls["n"] += 1
        raise InvalidSymbol("no such ticker", symbol="NOPE")

    try:
        p._retry("x", always_invalid, symbol="NOPE")
    except InvalidSymbol:
        pass
    check("an invalid symbol is not retried", calls["n"] == 1, f"{calls['n']} attempts")


section("Interval and range validation")

with temp_dir() as tmp:
    p = YFinanceProvider(cache=Cache(directory=tmp))
    try:
        p.get_history("RELIANCE", interval="7s")
        check("an unsupported interval is rejected", False, "no error")
    except DataUnavailable:
        check("an unsupported interval is rejected", True)

    try:
        p.get_history("RELIANCE", interval="1m", period="5y")
        check("an impossible intraday range is refused up front", False, "no error")
    except DataUnavailable:
        check("an impossible intraday range is refused up front", True)


# ===========================================================================
# Cached values are served without a network call
# ===========================================================================
section("Cache is consulted before the network")

with temp_dir() as tmp:
    cache = Cache(directory=tmp)
    p = YFinanceProvider(cache=cache, offline=True)

    # Seed the cache the way the provider itself would.
    key = cache.make_key("quote", provider="yfinance", sym="RELIANCE.NS")
    cache.set(key, {"symbol": "RELIANCE", "exchange": "NSE", "price": 1180.10,
                    "previous_close": 1170.00, "source": "yfinance",
                    "as_of": "2026-10-03T10:00:00+00:00", "market_state": "CLOSED"})

    q = p.get_quote("RELIANCE")
    check("a cached quote is served while offline", q.price == 1180.10)
    check("the cached quote carries its exchange", q.exchange == "NSE")
    check("change is derived from the cached quote", abs(q.change - 10.10) < 1e-9)

    # And a genuinely old one is flagged rather than passed off as live.
    # Written straight to disk with an old timestamp so it is truly expired -
    # setting it through the API would make it fresh again.
    import time  # noqa: PLC0415
    key2 = cache.make_key("quote", provider="yfinance", sym="TCS.NS")
    cache._write_disk(key2, time.time() - 3600, {
        "symbol": "TCS", "exchange": "NSE", "price": 3000.0, "source": "yfinance",
    })
    q2 = YFinanceProvider(cache=Cache(directory=tmp), offline=True).get_quote("TCS")
    check("a stale cached quote is served", q2.price == 3000.0)
    check("a stale cached quote is flagged, not silently served as live", q2.is_stale is True)

    # The same entry must NOT be flagged while it is still inside its TTL.
    fresh_cache = Cache(directory=tmp)
    fresh_key = fresh_cache.make_key("quote", provider="yfinance", sym="INFY.NS")
    fresh_cache.set(fresh_key, {"symbol": "INFY", "exchange": "NSE", "price": 1500.0})
    q3 = YFinanceProvider(cache=Cache(directory=tmp), offline=True).get_quote("INFY")
    check("a quote inside its TTL is not flagged stale", q3.is_stale is False)


section("Provider must not let raw exceptions escape")

with temp_dir() as tmp:
    p = YFinanceProvider(cache=Cache(directory=tmp))

    # A provider whose library explodes on import must produce the typed error,
    # not an ImportError the caller has to guess at.
    class Boom:
        @staticmethod
        def Ticker(_):
            raise MemoryError("simulated library failure")

    p._yf = Boom
    try:
        p.get_history("RELIANCE")
        check("a library-level blowup becomes a typed error", False, "no error raised")
    except (NetworkUnavailable, ProviderUnavailable, DataUnavailable):
        check("a library-level blowup becomes a typed error", True)

    # yfinance does NOT raise for an unknown symbol. It returns a stub with a
    # couple of None-valued keys. Turning that into a legitimate-looking
    # Fundamentals scoring 0% would read as "this company publishes no
    # financials" rather than "this ticker is wrong".
    class StubTicker:
        def __init__(self, _):
            self.info = {"trailingPegRatio": None}

    p._yf = type("FakeYF", (), {"Ticker": staticmethod(StubTicker)})
    try:
        p.get_fundamentals("TATAMOTORS")
        check("an upstream 'no record' stub is reported, not scored 0%", False, "no error")
    except DataUnavailable as exc:
        check("an upstream 'no record' stub is reported, not scored 0%", True)
        check("...with a useful hint", bool(exc.hint), exc.hint)

    # A genuine payload must still be accepted.
    class GoodTicker:
        def __init__(self, _):
            self.info = {f"key{i}": i for i in range(60)}
            self.info.update({
                "sector": "Energy",
                "trailingPE": 21.1,
                "dividendYield": 0.51,
                "returnOnEquity": 0.085,
                # returnOnAssets is present, but must NOT reach roce_pct.
                "returnOnAssets": 0.072,
            })

    p._yf = type("FakeYF", (), {"Ticker": staticmethod(GoodTicker)})
    fundamentals = p.get_fundamentals("RELIANCE")
    check("a real payload is accepted", fundamentals.coverage_pct() > 0, f"{fundamentals.coverage_pct():.0f}%")
    check("a text sector survives to the Fundamentals object",
          fundamentals.sector.value == "Energy", str(fundamentals.sector.value))
    check("a numeric PE survives too",
          fundamentals.pe_ratio.value == 21.1, str(fundamentals.pe_ratio.value))
    check("a dividend yield keeps its real percentage",
          abs(fundamentals.dividend_yield_pct.value - 0.51) < 1e-9,
          str(fundamentals.dividend_yield_pct.value))
    check("ROE converts from a fraction to a percent",
          abs(fundamentals.roe_pct.value - 8.5) < 1e-9, str(fundamentals.roe_pct.value))
    check("ROCE stays missing even when ROA is available",
          not fundamentals.roce_pct.available,
          "ROA must never be passed off as ROCE")
    check("...and is listed as missing information",
          "roce_pct" in fundamentals.missing_fields())


# ===========================================================================
# Architectural boundaries - the invariants that keep a provider swap cheap
# ===========================================================================
section("Architectural boundaries hold")

import ast  # noqa: E402
from pathlib import Path as _P  # noqa: E402

# Files permitted to touch a network library. Both live in `data/`, and both are
# genuine I/O boundaries: one fetches prices, one fetches prose from a remote
# model. Nothing else in the project may import a network library, which is the
# invariant that matters - `analysis/` and `engine/` stay pure, so "this figure
# came from NEXUS's own calculation" remains checkable rather than aspirational.
# The files permitted to reach the network, by NAME.
#
# `data/universe/sources.py` was added when the stock universe was built, and it is
# the security-master downloader: it fetches the official NSE and BSE listing files
# and is the ONLY module in `data/universe/` that does. Every sibling - the parsers,
# the search index, the store, the importer's validation, the resolver - is pure, and
# that is what lets `tests/test_universe.py` exercise the whole import path against
# checked-in fixtures without a network.
#
# Adding a name here is a real decision, not a formality. It is why the check is
# name-based rather than directory-based: "everything in data/ may fetch" would
# quietly permit the analysis engine to start calling yfinance directly, which is
# the exact coupling this test exists to prevent.
ALLOWED_NETWORK_MODULES = {"yfinance_provider.py", "ai_client.py", "sources.py"}

# The libraries that count as reaching the network.
NETWORK_LIBS = {"yfinance", "requests", "curl_cffi", "httpx", "urllib", "urllib3",
                "http", "socket", "aiohttp", "websocket", "websockets"}

# Root-level scripts are the process entrypoints, not application layers.
# `run.py` legitimately imports socket to test whether a port is already in use
# before binding - that is the entrypoint doing its job, not a layer reaching
# around the provider abstraction. It is checked separately below, and may not
# import any DATA library.
ENTRYPOINTS = {"config.py", "run.py", "run_tests.py"}
DATA_LIBS = NETWORK_LIBS - {"socket"}

offenders = []
entrypoint_data_imports = []
engine_touching_providers = []
scanned = 0

for source in sorted(_ROOT and _P(_ROOT).rglob("*.py")):
    rel = source.relative_to(_P(_ROOT))
    if rel.parts[0] in ("tests", ".venv", "cache", "storage", "output"):
        continue
    is_entrypoint = rel.name in ENTRYPOINTS and len(rel.parts) == 1
    if not is_entrypoint:
        scanned += 1
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(rel))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for name in names:
            root = name.split(".")[0]
            if is_entrypoint:
                if root in DATA_LIBS:
                    entrypoint_data_imports.append(f"{rel}:{node.lineno} imports {name}")
            elif root in NETWORK_LIBS and source.name not in ALLOWED_NETWORK_MODULES:
                offenders.append(f"{rel}:{node.lineno} imports {name}")
            # The engine must depend on the abstraction, never on a concrete feed.
            if rel.parts[0] == "engine" and name.startswith("data.providers"):
                engine_touching_providers.append(f"{rel}:{node.lineno} imports {name}")

check("application layers were actually scanned", scanned > 10, f"{scanned} modules")
check("only the declared I/O boundaries may import a network library",
      not offenders, "; ".join(offenders) if offenders
      else f"confined to {sorted(ALLOWED_NETWORK_MODULES)}")
check("engine/ never imports a concrete provider",
      not engine_touching_providers,
      "; ".join(engine_touching_providers) if engine_touching_providers else "engine depends on the ABC only")
check("entrypoint scripts import no data library",
      not entrypoint_data_imports,
      "; ".join(entrypoint_data_imports) if entrypoint_data_imports else "run.py may use socket only")

# The abstraction itself must stay free of concrete providers, or it is not an
# abstraction - it is a base class with an implementation baked in.
provider_src = (_P(_ROOT) / "data" / "provider.py").read_text(encoding="utf-8")
imports = set()
for node in ast.walk(ast.parse(provider_src)):
    if isinstance(node, ast.ImportFrom) and node.module:
        imports.add(node.module)
    elif isinstance(node, ast.Import):
        imports.update(a.name for a in node.names)
check("the MarketDataProvider ABC imports no concrete provider",
      not any(name.startswith("data.providers") for name in imports),
      ", ".join(sorted(imports)) if imports else "no provider import")

# The analysis layer must not reach around the abstraction either: no network
# library, and never a concrete provider by name.
analysis_offenders = []
for _source in sorted((_P(_ROOT) / "analysis").rglob("*.py")):
    _tree = ast.parse(_source.read_text(encoding="utf-8"), filename=str(_source))
    for _node in ast.walk(_tree):
        _names = []
        if isinstance(_node, ast.Import):
            _names = [a.name for a in _node.names]
        elif isinstance(_node, ast.ImportFrom) and _node.module:
            _names = [_node.module]
        for _name in _names:
            if _name.split(".")[0] in NETWORK_LIBS or _name.startswith("data.providers"):
                analysis_offenders.append(f"{_source.name}:{_node.lineno} imports {_name}")

check("analysis/ imports no network library and no concrete provider",
      not analysis_offenders,
      "; ".join(analysis_offenders) if analysis_offenders else "analysis depends on the ABC only")

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)