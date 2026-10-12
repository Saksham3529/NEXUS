"""
JSON API
========
Every endpoint NEXUS exposes to the interface.

DESIGN RULES
------------
1. NOTHING BUT JSON. One shape for success, one shape for failure, and the
   interface never has to parse HTML to find out what happened.

2. A DATA FAILURE IS NOT A SERVER FAULT.
   yfinance being down, an invalid ticker and a rate limit are all normal
   events. Each maps to a specific status code and a typed `kind`, so the UI can
   say something specific instead of "something went wrong".

      400  the request itself was wrong (bad interval, unsupported exchange)
      404  the symbol is wrong, or has no data for that request
      429  the source is throttling us
      503  network down, provider missing, or offline mode
      500  a genuine bug - and the message is generic on purpose

   A stack trace is never returned to the client. It would leak paths and
   internals, and the user cannot act on it.

3. NO PARAMETER IS GUESSED AT SILENTLY.
   A missing or malformed symbol is rejected with a message naming what was
   expected. Defaulting to a different stock and analysing that instead would be
   the worst possible failure for this application.

4. THE API NEVER COMPUTES WHAT THE UI CAN.
   Analysis is assembled server-side because it is the expensive part and the
   result should be identical for every consumer. Formatting - rupees,
   percentages, colours - belongs in the browser.
"""

from __future__ import annotations

import pandas as pd
from pathlib import Path
from flask import Blueprint, jsonify, request

import config as cfg
from data import memory
from analysis import ai_explainer as ai
from analysis import backtest_run as btrun
from analysis import horizons as hz
from analysis import report
from analysis.report import infer_interval
from data.cache import get_cache
from data.errors import (
    DataUnavailable,
    InvalidSymbol,
    NetworkUnavailable,
    OfflineMode,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
)
from analysis.verdict import classify_quote_freshness
from data.symbols import INDEX_ALIASES, describe_symbol
from paper import (
    PaperOrderRejected,
    ReferencePrice,
    SimulationBroker,
    mark_to_market,
)
from store import MAX_POSITIONS, MAX_WATCHLIST, Position, StateError, WatchItem, get_store
from store import settings
from strategies import HORIZON_STRATEGIES, load_all, strategy_for_horizon

bp = Blueprint("api", __name__, url_prefix="/api")

# Returned on every portfolio response, populated or not, so the shape a client
# sees does not change with its contents.
BROKER_NOTE = (
    "Positions are recorded by you. NEXUS does not connect to a broker and "
    "cannot place, modify or close a trade. P/L is the difference between a "
    "fetched price and the average cost you entered, before brokerage, STT, GST "
    "and tax, none of which are deducted."
)

# How many bars the UI gets by default. Kept modest on purpose: a year of
# 5-minute bars is 1,458 points, which is more SVG than a 4 GB laptop should be
# asked to lay out for a first paint.
_DEFAULT_BARS = {
    "1m": 180, "5m": 240, "15m": 200, "30m": 160, "60m": 120,
    "1h": 120, "1d": 180, "1wk": 160, "1mo": 120,
}


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------
def _arg(name: str, default=None):
    """A trimmed query-string argument, or the default."""
    value = request.args.get(name, default)
    if isinstance(value, str):
        value = value.strip()
    return value if value != "" else default


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    """
    A bounded integer query argument.

    Bounded rather than trusted, because this is the knob that decides how many
    results leave the server. An unbounded `limit` is a way to ask for the whole
    8,921-listing universe in one response, which is exactly what the result window
    exists to prevent.
    """
    raw = _arg(name, None)
    if raw is None:
        return int(default)
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return int(default)
    return max(int(low), min(int(high), value))


def _provider():
    """Built per request rather than cached globally.

    Construction is microseconds - the provider holds no state and yfinance is
    imported lazily on first use. Avoiding a module-level singleton keeps this
    layer testable, since a test can swap in a fake by patching this function.
    """
    from data.providers import get_provider
    return get_provider()


def _error_response(exc: ProviderError):
    status = {
        InvalidSymbol: 404,
        DataUnavailable: 404,
        RateLimited: 429,
        NetworkUnavailable: 503,
        OfflineMode: 503,
        ProviderUnavailable: 503,
    }.get(type(exc), 503)
    payload = exc.as_dict()
    payload["ok"] = False
    return jsonify(payload), status


def _drop_unpriced(df: pd.DataFrame) -> pd.DataFrame:
    """
    Remove rows that have no close price.

    A bar with no close is not a price bar. It cannot be drawn, cannot feed an
    indicator and cannot be traded. The free data source produces one
    occasionally - observed on RELIANCE for 2026-10-02, with all four prices
    missing and volume present - and it is a property of the SOURCE, so this is
    cleaning rather than inventing.

    Rows are dropped rather than forward-filled. Filling a gap would invent a
    price for a session that did not report one, which is precisely the thing
    this project refuses to do everywhere else.
    """
    if df is None or df.empty or "close" not in df.columns:
        return df
    clean = df[df["close"].notna()]
    return clean if len(clean) else df


def _frame_to_rows(df: pd.DataFrame, bars: int | None = None) -> list[dict]:
    """OHLCV frame -> JSON-ready rows, most recent last.

    Timestamps are ISO strings with the offset preserved, so the browser can
    format them in the user's timezone rather than guessing.

    ROWS WITH NO PRICE ARE DROPPED, NOT EMITTED AS NULL
    ---------------------------------------------------
    The free data source intermittently returns a bar whose open, high, low and
    close are all missing while volume is present - an unsettled or half-written
    session row. Observed live on 2026-10-02 for RELIANCE.

    Emitting that row as `{"c": null}` broke this endpoint's own contract: the
    documented shape says every bar carries a price, and every consumer - the
    chart, the indicator overlays, the analysis modules - assumes it. The chart
    silently dropped it, which is why a request for 180 bars drew 179, and the
    contract check failed on a non-finite close.

    A row with no close is not a price bar. It cannot be drawn, cannot feed an
    indicator and cannot be traded, so it is not sent. Volume on its own is not a
    bar either. Dropping it is not hiding a gap: the gap is real, it is in the
    SOURCE, and the bar count coming back short is the honest description of it.
    """
    if df is None or df.empty:
        return []
    if bars:
        df = df.tail(int(bars))
    rows: list[dict] = []
    index = df.index
    for i in range(len(df)):
        stamp = index[i]
        row = df.iloc[i]
        close = _num(row.get("close"))
        if close is None:
            continue
        rows.append({
            "t": stamp.isoformat(),
            "o": _num(row.get("open")),
            "h": _num(row.get("high")),
            "l": _num(row.get("low")),
            "c": close,
            "v": _num(row.get("volume")),
        })
    return rows


def _num(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number


# ---------------------------------------------------------------------------
# Health and metadata
# ---------------------------------------------------------------------------
@bp.get("/health")
def health():
    """
    Liveness plus the state the UI needs before its first request.

    Includes the provider's declared capabilities so the interface can grey out
    what the current data source cannot support, rather than letting a user
    click something that will always fail.

    Also reports the AI layer's state, including why it is unavailable, so the
    explanation panel can say up front that it is switched off or has no key
    rather than failing on click. Never includes any part of a key.
    """
    cache = get_cache()
    payload = {
        "ok": True,
        "app": "NEXUS",
        "offline": cfg.OFFLINE_MODE,
        "market": {"name": cfg.MARKET, "open": cfg.MARKET_OPEN, "close": cfg.MARKET_CLOSE},
        "provider": {
            "name": cfg.DEFAULT_PROVIDER,
            "capabilities": {},
        },
        "cache": cache.stats(),
        "ai": ai.status(),
        # 4 GB is the machine this was built for and RAM is the binding
        # constraint on every decision in it. Showing the number is the only
        # way a user can tell whether that is still true. `available` is False
        # where the OS will not report, and the UI shows nothing rather than a
        # fabricated figure.
        "memory": memory.snapshot(),
        "settings": {
            "file": str(cfg.SETTINGS_FILE),
            "exists": cfg.SETTINGS_FILE.exists(),
            "overrides": sorted(settings._stored()),
            "problems": list(cfg.SETTINGS_PROBLEMS),
            "restart_required": True,
        },
    }
    try:
        provider = _provider()
        payload["provider"]["name"] = provider.name
        payload["provider"]["capabilities"] = {
            "quotes": provider.capabilities.quotes,
            "daily_history": provider.capabilities.daily_history,
            "intraday_history": provider.capabilities.intraday_history,
            "fundamentals": provider.capabilities.fundamentals,
            "indices": provider.capabilities.indices,
            "intraday_lookback_days": provider.capabilities.intraday_lookback_days,
            "notes": provider.capabilities.notes,
        }
    except ProviderError as exc:
        payload["provider"]["error"] = exc.as_dict()
        payload["ok"] = False
    return jsonify(payload)


@bp.get("/horizons")
def horizons():
    """The five horizons, for the selector."""
    return jsonify({
        "ok": True,
        "horizons": [hz.get_horizon(key).as_dict() for key in hz.available_horizons()],
        "intervals": list(cfg.INTERVALS_SUPPORTED),
        # Client-side constants that must agree with the server's, served rather
        # than hardcoded in two views.
        #
        # The refresh floor is the important one. It was written as a literal in
        # BOTH watchlist.js and portfolio.js, which is how a floor silently
        # becomes 60 in one place and 5 in the other after someone edits only
        # the file they happened to be reading. One number, served from the
        # config value the server actually enforces.
        "refresh_floor_seconds": cfg.WATCHLIST_REFRESH_SECONDS,
        "default_horizon": cfg.DEFAULT_HORIZON,
        "max_chart_bars": cfg.MAX_CHART_BARS,
    })


@bp.get("/strategies")
def strategies():
    """Registered strategies, so the interface can list them."""
    names = load_all()
    return jsonify({
        "ok": True,
        "strategies": names,
        "horizon_map": HORIZON_STRATEGIES,
    })


@bp.get("/search")
def search():
    """
    Search the stock universe.

    Searches every imported NSE and BSE listing by company name, NSE symbol, BSE
    scrip code, BSE instrument code or ISIN. Returns a WINDOW of results - never the
    whole universe - so the browser can never end up holding thousands of listings
    in the DOM.

    Falls back to the shipped symbol list when no universe has been imported, so a
    first-run install still searches. The response says which happened, because a
    user typing "TCS" must be able to tell whether they are searching 8,921
    securities or 20.

    Listing status and market-data availability are reported SEPARATELY. A security
    the provider cannot price is still listed, and is returned as listed; the
    analysis page is where data availability is established, by an actual attempt.
    """
    from data.universe import search as universe_search
    from data.universe.resolver import current_universe

    query = _arg("q") or ""
    universe = current_universe()
    exchange = _arg("exchange")

    # An empty query still returns something, because the command bar offers a
    # starting list before anyone types. It is the shipped list, in the SAME result
    # shape as a real search - a response that changes type depending on the query
    # forces every caller to handle both.
    if not str(query).strip():
        # A starting list, not a ranked search. The shipped list is used rather than
        # the universe because there is nothing to rank against - and returning the
        # first 8,921 listings in file order would be presenting an arbitrary order
        # as though it were a meaningful one.
        listed = list(cfg.DEFAULT_UNIVERSE)
        for alias, (name, provider) in INDEX_ALIASES.items():
            listed.append(f"{alias} ({name})")
        rows = []
        for item in listed[:cfg.UNIVERSE_SEARCH_LIMIT]:
            base = item.split(" (")[0]
            rows.append({
                "key": None, "exchange": "NSE", "symbol": base, "code": base,
                "name": item.split(" (")[1][:-1] if " (" in item else item,
                "scrip_code": None, "instrument_code": None, "isin": None,
                "series": None, "category": "ordinary", "security_type": "equity",
                "listing_status": None, "listing_status_source": None,
                "provider_ticker": f"{base}.NS", "provider_confirmed": False,
                "data_status": "unverified", "matched_on": "starting list",
                "match_tier": 0,
            })
        return jsonify({"ok": True, "results": rows, "query": "",
                        "total": len(rows), "limit": len(rows), "ambiguous": False,
                        "source": "universe" if universe is not None else "fallback",
                        "scope": ("listed equities - start typing to search"
                                  if universe is not None else "shipped symbol list"),
                        "note": "" if universe is not None else
                                "No stock universe has been imported. Refresh it "
                                "from Settings to search every listed NSE and BSE "
                                "equity."})

    if universe is None:
        # The shipped list, unchanged in behaviour. Present results as plain strings
        # because that is what this endpoint has always returned for them, and the
        # command bar's fallback rendering handles both shapes.
        listed = list(cfg.DEFAULT_UNIVERSE)
        for alias, (name, _) in INDEX_ALIASES.items():
            listed.append(f"{alias} ({name})")
        needle = str(query).upper()
        if not needle:
            return jsonify({"ok": True, "results": listed[:20], "query": "",
                            "source": "fallback", "scope": "shipped symbol list",
                            "note": "No stock universe has been imported. Refresh it "
                                    "from Settings to search every listed NSE and BSE "
                                    "equity."})
        matches = [s for s in listed if needle in s.upper()]
        # Same dict shape as the universe path, so the command bar has one code
        # path rather than two that differ only in result type.
        rows = [
            {"key": None, "exchange": "NSE",
             "symbol": item.split(" (")[0], "code": item.split(" (")[0],
             "name": item.split(" (")[1][:-1] if " (" in item else item,
             "scrip_code": None, "instrument_code": None, "isin": None,
             "series": None, "category": "ordinary",
             "security_type": "equity", "listing_status": None,
             "listing_status_source": None,
             "provider_ticker": item.split(" (")[0] + ".NS",
             "provider_confirmed": False, "data_status": "unverified",
             "matched_on": "shipped list", "match_tier": 0}
            for item in matches[:20]
        ]
        return jsonify({"ok": True, "results": rows, "query": query,
                        "total": len(rows), "limit": len(rows), "ambiguous": False,
                        "source": "fallback", "scope": "shipped symbol list",
                        "note": "No stock universe has been imported, so this is the "
                                "shipped symbol list only."})

    limit = _int_arg("limit", cfg.UNIVERSE_SEARCH_LIMIT, 1, cfg.UNIVERSE_SEARCH_MAX)
    outcome = universe_search(universe, query, limit=limit, exchange=exchange)
    return jsonify({"ok": True, "query": outcome["query"],
                    "results": outcome["results"], "total": outcome["total"],
                    "limit": outcome["limit"], "ambiguous": outcome["ambiguous"],
                    "scope": outcome["scope"], "note": outcome["note"],
                    "source": "universe",
                    "universe": {"listings": len(universe),
                                 "securities": universe.securities}})


# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------
@bp.get("/quote")
def quote():
    """Latest available price for one instrument."""
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE"}), 400
    try:
        result = _provider().get_quote(symbol, _arg("exchange", "NSE"))
    except ProviderError as exc:
        return _error_response(exc)
    except ValueError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400
    return jsonify({"ok": True, "quote": {
        "symbol": result.symbol, "exchange": result.exchange,
        "price": result.price, "previous_close": result.previous_close,
        "change": result.change, "change_pct": result.change_pct,
        "day_open": result.day_open, "day_high": result.day_high,
        "day_low": result.day_low, "volume": result.volume,
        "currency": result.currency, "as_of": result.as_of,
        "market_state": result.market_state, "is_stale": result.is_stale,
        "source": result.source,
    }})


@bp.get("/history")
def history():
    """
    OHLCV bars for charting, plus indicator overlays.

    Overlays are computed here rather than in the browser: the indicators live
    in `engine/indicators.py`, they must agree with every other part of NEXUS,
    and shipping the raw bars to JavaScript to recompute would mean a second
    implementation that could drift.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied."}), 400

    interval = _arg("interval", "1d")
    period = _arg("period")
    requested_bars = _arg("bars")
    bars = None
    if requested_bars:
        try:
            # The ceiling is `config.MAX_CHART_BARS` rather than a literal, so it
            # is one number with one meaning and the Settings screen can move it.
            bars = max(10, min(cfg.MAX_CHART_BARS, int(requested_bars)))
        except ValueError:
            return jsonify({"ok": False, "kind": "bad_request",
                            "message": f"bars must be an integer, got {requested_bars!r}."}), 400

    # Validated HERE, not left to the provider.
    #
    # A provider is not obliged to reject an unknown interval, and one that
    # quietly substitutes its nearest supported bar would return daily data
    # labelled "7s" - a chart that looks like intraday and is not. Checking at
    # the edge costs one comparison and removes the possibility entirely.
    if interval not in cfg.INTERVALS_SUPPORTED:
        return jsonify({
            "ok": False, "kind": "bad_request",
            "message": f"Unsupported interval {interval!r}.",
            "hint": f"Supported intervals: {', '.join(cfg.INTERVALS_SUPPORTED)}.",
        }), 400

    try:
        frame = _provider().get_history(symbol, _arg("exchange", "NSE"),
                                        interval=interval, period=period)
    except ProviderError as exc:
        return _error_response(exc)
    except ValueError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    # Cleaned ONCE, here, before anything is derived from it.
    #
    # The free source intermittently returns a bar with no price at all (open,
    # high, low and close missing, volume present). Cleaning inside
    # `_frame_to_rows` alone was not enough: the overlays were computed from the
    # uncleaned frame, so a request for 180 bars returned 179 bars beside 180
    # overlay points, and the chart drew a moving average one sample ahead of the
    # candles it was meant to sit on.
    #
    # Every consumer now reads the same rows. `_frame_to_rows` keeps its own
    # guard as a backstop, but by then there is nothing left to drop.
    frame = _drop_unpriced(frame)

    resolved = infer_interval(frame)
    window = frame.tail(bars or _DEFAULT_BARS.get(interval, 180))

    overlays: dict[str, list] = {}
    try:
        from engine import indicators

        close = frame["close"]
        sma20 = indicators.sma(close, 20)
        sma50 = indicators.sma(close, 50)
        # Only offer the overlay where the indicator actually exists. A line
        # that starts mid-chart is honest; one drawn from bar 0 is not.
        for name, series in (("sma20", sma20), ("sma50", sma50)):
            overlays[name] = [
                None if value != value else round(float(value), 2)
                for value in series.tail(len(window)).to_numpy()
            ]
        if resolved not in ("1d", "1wk", "1mo"):
            overlays["vwap"] = [
                None if value != value else round(float(value), 2)
                for value in indicators.vwap(frame["high"], frame["low"], close,
                                             frame["volume"], session_reset=True)
                .tail(len(window)).to_numpy()
            ]
    except Exception:  # noqa: BLE001 - a chart without overlays still has value
        overlays = {}

    return jsonify({
        "ok": True,
        "symbol": symbol.upper(),
        "interval": interval,
        "resolved_interval": resolved,
        "bars": _frame_to_rows(window),
        "overlays": overlays,
        "total_bars": len(frame),
    })


@bp.get("/market/context")
def market_context():
    """Benchmark index state."""
    try:
        context = _provider().get_market_context()
    except ProviderError as exc:
        return _error_response(exc)
    return jsonify({
        "ok": True,
        "as_of": context.as_of,
        "source": context.source,
        "notes": context.notes,
        "usable": context.is_usable,
        "indices": {
            alias: {
                "name": snap.name, "last": snap.last,
                "change_pct": snap.change_pct, "trend": snap.trend,
                "as_of": snap.as_of,
            }
            for alias, snap in context.indices.items()
        },
    })


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
@bp.get("/analysis")
def analysis():
    """
    The structured NEXUS ANALYSIS for one symbol at one horizon.

    This is the endpoint the whole interface is built around.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=swing"}), 400

    horizon_key = _arg("horizon", "swing")
    try:
        horizon = hz.get_horizon(horizon_key)
    except KeyError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    provider = _provider()

    # Each input is optional and each failure is reported rather than fatal.
    # A user should get technicals even when fundamentals are unavailable - that
    # is the whole design of the analysis layer.
    quote_obj = None
    fundamentals_obj = None
    context_obj = None
    gaps: list[str] = []

    try:
        quote_obj = provider.get_quote(symbol, _arg("exchange", "NSE"))
    except ProviderError as exc:
        gaps.append(f"Latest price unavailable: {exc.message}")

    try:
        history = provider.get_history(symbol, _arg("exchange", "NSE"),
                                       interval=horizon.interval,
                                       period=horizon.history_period)
    except ProviderError as exc:
        if exc.kind == "data_unavailable":
            return _error_response(exc)
        gaps.append(f"Price history unavailable: {exc.message}")
        history = None

    if horizon.uses("fundamentals"):
        try:
            fundamentals_obj = provider.get_fundamentals(symbol, _arg("exchange", "NSE"))
        except ProviderError as exc:
            gaps.append(f"Fundamentals unavailable: {exc.message}")

    if horizon.uses("market_context"):
        try:
            context_obj = provider.get_market_context()
        except ProviderError as exc:
            gaps.append(f"Market context unavailable: {exc.message}")

    if history is None:
        return jsonify({
            "ok": False,
            "kind": "data_unavailable",
            "message": f"No price history is available for {symbol} at {horizon.interval}.",
            "hint": "Check the symbol and exchange, or try a different horizon.",
            "data_gaps": gaps,
        }), 404

    # `interval` is deliberately NOT passed here.
    #
    # The horizon says what it wants; the frame says what it actually got. A
    # provider that substitutes its nearest supported bar would otherwise sail
    # through the feasibility check wearing the wrong label - a jobbing request
    # answered with daily bars. Letting the report infer the interval from the
    # data checks reality instead of intent.
    built = report.build_horizon_report(
        history, symbol.upper(), _arg("exchange", "NSE").upper(), horizon,
        source=provider.name, quote=quote_obj, fundamentals=fundamentals_obj,
        context=context_obj,
    )
    built["ok"] = True
    built["data_gaps"] = gaps
    # Also folded into warnings, so a consumer reading only `warnings` cannot
    # miss a gap. The structured list stays for anything that needs to treat
    # them separately.
    built["warnings"] = [*built.get("warnings", []), *gaps]
    return jsonify(built)


@bp.get("/setup")
def trade_setup():
    """
    The analytical scenario for one symbol at one horizon.

    Scoped to the five horizons that have a stated horizon. `account_size` and
    `risk_pct` exist only so the position-sizing arithmetic can be shown; NEXUS
    does not hold money and cannot place a trade.

    Returns `state: "insufficient data"` with a reason whenever the inputs
    cannot support a defensible scenario. That is a real answer, not a failure -
    a stock at its lows with no support below it has no long setup to describe,
    and inventing one would be the whole problem this project is built to avoid.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=swing"}), 400

    horizon_key = _arg("horizon", "swing")
    try:
        horizon = hz.get_horizon(horizon_key)
    except KeyError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    account_size = _arg("account_size", 100_000.0)
    try:
        account_size = float(account_size)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": f"account_size must be a number, got {account_size!r}."}), 400
    if account_size <= 0:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "account_size must be greater than zero."}), 400

    risk_pct = _arg("risk_pct")
    if risk_pct is not None:
        try:
            risk_pct = float(risk_pct)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "kind": "bad_request",
                            "message": f"risk_pct must be a number, got {risk_pct!r}."}), 400
        # `float("NaN")` SUCCEEDS in Python. So does float("inf"). Both then
        # fall through to the range check, and because every comparison with
        # NaN is False, NaN is reported as "must be between 0 and 0.10" - a
        # range complaint about a value that is not a range member at all.
        #
        # That misdiagnosis cost real time: a client computing
        # `undefined / 100` produced exactly that message, and it read as "your
        # risk figure is out of range" when the truth was "your risk figure
        # does not exist". Checked separately, and named for what it is.
        if risk_pct != risk_pct or risk_pct in (float("inf"), float("-inf")):
            return jsonify({
                "ok": False, "kind": "bad_request",
                "message": f"risk_pct must be a finite number, got {risk_pct!r}.",
                "hint": "This is what NEXUS receives when the value is missing rather "
                        "than unset. Omit the parameter entirely to use the horizon's "
                        "own default.",
            }), 400
        if not 0 < risk_pct <= 0.10:
            # Beyond 10% of capital in one trade the arithmetic stops being a
            # risk calculation and starts being a bet.
            return jsonify({"ok": False, "kind": "bad_request",
                            "message": "risk_pct must be between 0 and 0.10.",
                            "hint": "Risking more than 10% of capital on one trade is "
                                    "outside anything NEXUS will size. This is a FRACTION: "
                                    "0.02 means 2%."}), 400

    provider = _provider()
    gaps: list[str] = []

    try:
        history = provider.get_history(symbol, _arg("exchange", "NSE"),
                                       interval=horizon.interval,
                                       period=horizon.history_period)
    except ProviderError as exc:
        if exc.kind == "data_unavailable":
            return _error_response(exc)
        return jsonify({"ok": False, "kind": exc.kind, "message": exc.message,
                        "hint": exc.hint}), 503

    fundamentals = None
    if horizon.uses("fundamentals"):
        try:
            fundamentals = provider.get_fundamentals(symbol, _arg("exchange", "NSE"))
        except ProviderError as exc:
            gaps.append(f"Fundamentals unavailable: {exc.message}")

    context = None
    try:
        context = provider.get_market_context()
    except ProviderError as exc:
        gaps.append(f"Market context unavailable: {exc.message}")

    results = report.run_modules(
        history, horizon.interval, provider.name,
        modules=horizon.modules, fundamentals=fundamentals, context=context,
        fundamental_sections=horizon.fundamental_sections or None,
    )

    from analysis.setup import build_setup

    scenario = build_setup(
        results, symbol.upper(), _arg("exchange", "NSE").upper(), horizon,
        account_size=account_size, risk_pct=risk_pct,
    )

    payload = scenario.as_dict()
    payload.update({
        "ok": True,
        "horizon_info": horizon.as_dict(),
        "data_gaps": gaps,
        "modules_run": list(results.keys()),
    })
    return jsonify(payload)


# ---------------------------------------------------------------------------
# Probability + evidence
# ---------------------------------------------------------------------------
@bp.get("/probability")
def probability():
    """
    A historical conditional frequency for one symbol at one horizon, with the
    evidence that produced it.

    WHAT THIS NUMBER IS
    ------------------
    "When this horizon's own rule fired, here is how often the next N bars went
    up, down or sideways, measured over the history NEXUS has." It is a
    description of the past. It is not a forecast, not a probability of what
    happens next, and not advice. The words chance, odds and likely appear
    nowhere in the payload, because all three invite reading it as a
    prediction.

    WHAT IS MEASURED
    ----------------
    Nothing here is hardcoded. The event is the horizon's registered strategy
    firing - the same `strategies/` code the backtest engine already runs - and
    the outcomes are measured off the same cached frame every other screen uses.
    The sideways band is a quarter of the stock's own ATR, so it scales with the
    instrument instead of treating the same wiggle as significant everywhere.

    INSUFFICIENT DATA IS A COMMON ANSWER, AND IT IS CORRECT
    -------------------------------------------------------
    Where a rule fired too few times to support a percentage, this returns
    `state: "insufficient data"` with the count and the threshold that was not
    met. On a large-cap Indian equity that is frequently the right answer, and
    it is the feature working rather than failing.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=intraday"}), 400

    try:
        probability, verdict, gaps, horizon, _results, _history = _measure(
            symbol, horizon_key=_arg("horizon", "swing"))
    except _MeasurementFailed as failure:
        return failure.response

    payload = probability.as_dict()
    payload.update({
        "ok": True,
        "horizon_info": horizon.as_dict(),
        "data_gaps": gaps,
    })
    return jsonify(payload)


class _MeasurementFailed(Exception):
    """
    A measurement could not be started at all - unknown horizon, unreachable
    provider, or no registered strategy for the horizon.

    An exception rather than a sentinel return value, because the success and
    failure paths are both tuples and telling them apart by length is a trap: a
    successful measurement gets treated as a failure response and a raw tuple is
    handed to Flask, which rejects it at `make_response` time, far from the
    mistake that caused it. This keeps the failure loud and next to its cause.
    """

    def __init__(self, payload: dict, status: int = 400):
        super().__init__(_message_of(payload))
        self.response = (jsonify(payload), status)

    @classmethod
    def from_response(cls, response, status: int):
        """
        Wrap a response that has ALREADY been built.

        `_error_response` returns `(jsonify(payload), status)` - a Response, not a
        dict. Passing that pair through the normal constructor would wrap a
        Response in `jsonify` a second time and then call `.get()` on it, which
        fails deep inside the exception rather than at the point of the mistake.
        """
        exception = cls.__new__(cls)
        Exception.__init__(exception, "provider error")
        exception.response = (response, status)
        return exception


def _message_of(payload) -> str:
    """Best-effort message for an exception, whether given a dict or a Response."""
    if isinstance(payload, dict):
        return str(payload.get("message", "measurement failed"))
    return "provider error"


def _measure(symbol: str, horizon_key: str):
    """
    The one place a symbol and a horizon become measured evidence.

    Shared by `/api/probability` and `/api/verdict` so the two can never disagree
    about what was measured. That matters more than it looks: the verdict card
    and the spoken summary both read the verdict, and the test suite compares
    both against the displayed percentages. If each endpoint measured separately
    they could report different numbers for one request, and the whole "the
    spoken answer is the displayed answer" guarantee would quietly stop holding.

    Returns `(probability, verdict, gaps, horizon)`, or raises
    `_MeasurementFailed` carrying a ready-made response.
    """
    try:
        horizon = hz.get_horizon(horizon_key)
    except KeyError as exc:
        raise _MeasurementFailed(
            {"ok": False, "kind": "bad_request", "message": str(exc)}, 400)

    provider = _provider()
    gaps: list[str] = []

    try:
        history = provider.get_history(symbol, _arg("exchange", "NSE"),
                                       interval=horizon.interval,
                                       period=horizon.history_period)
    except ProviderError as exc:
        if exc.kind == "data_unavailable":
            # Already a (Response, status) pair from the shared error builder.
            raise _MeasurementFailed.from_response(*_error_response(exc))
        raise _MeasurementFailed(
            {"ok": False, "kind": exc.kind, "message": exc.message,
             "hint": exc.hint}, 503)
    except ValueError as exc:
        raise _MeasurementFailed(
            {"ok": False, "kind": "bad_request", "message": str(exc)}, 400)

    context = None
    try:
        context = provider.get_market_context()
    except ProviderError as exc:
        gaps.append(f"Market context unavailable: {exc.message}")

    # The same report the Analysis screen builds, read only for the supporting
    # and opposing factors. Running it here rather than trusting the client keeps
    # every factor traceable to a module in this build.
    try:
        results = report.run_modules(
            history, horizon.interval, provider.name,
            modules=horizon.modules, context=context,
        )
    except Exception as exc:  # noqa: BLE001 - a module failing must not kill this
        results = {}
        gaps.append(f"Analysis modules unavailable, so no factors were listed: {exc}")

    # The event condition and the backtest's entry condition are the same
    # signals, because they are the same code.
    try:
        from strategies import strategy_for_horizon

        strategy = strategy_for_horizon(horizon_key)
        signals = strategy.generate_signals(strategy.prepare(history))
    except Exception as exc:  # noqa: BLE001
        raise _MeasurementFailed({
            "ok": False, "kind": exc_kind(exc),
            "message": f"No strategy is registered for horizon {horizon_key!r}, so "
                       f"there is no event to measure: {exc}",
            "hint": "Probability is measured from a strategy's own signals. Without "
                    "one there is nothing to condition on.",
        }, 400)

    from analysis.probability import assess_probability
    from analysis.verdict import derive_verdict

    probability = assess_probability(history, signals, symbol.upper(), horizon_key,
                                     horizon.interval, report=results)
    verdict = derive_verdict(probability)
    # The frame comes back too: the assessment endpoint needs it for the backtest,
    # and re-fetching here would be a second network call for bars already in
    # hand. `attrs` is the only channel here because `Probability` is a plain
    # dataclass that must not grow a field it has no use for.
    probability._source_frame = history
    return probability, verdict, gaps, horizon, results, history


def _backtest_assessment(history, horizon_key: str):
    """
    The existing backtest engine's own assessment, reused as-is.

    `run_strategy` runs the strategy AND the buy-and-hold benchmark and calls
    `assess()` itself, so this is the same result the Backtesting screen shows -
    there is no second backtest anywhere in this project. It measured at 47-92 ms
    on an in-memory frame, which is why it can run inline.

    Returns None rather than raising: the final verdict must survive a backtest
    that cannot run, because the historical probability does not depend on it.
    """
    if history is None or getattr(history, "empty", True):
        return None
    try:
        from strategies import strategy_for_horizon
        from analysis import backtest_run

        strategy = strategy_for_horizon(horizon_key)
        bundle = backtest_run.run_strategy(history, strategy, "NEXUS")
        return bundle.assessment
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Final NEXUS assessment
# ---------------------------------------------------------------------------
@bp.get("/assessment")
def assessment():
    """
    The final answer: one word, the numbers behind it, the reason, the limits,
    and the quality of the evidence.

    It measures nothing new. It reads the analysis modules the Analysis screen
    already runs, the measured historical frequency, the four-state verdict, and
    the existing backtest engine's own assessment - then presents them as one
    result.

    THE VERDICT WORD IS NOT RE-DERIVED HERE. It comes from `/api/verdict`
    unchanged, under margins published in that module's payload. This endpoint
    has no thresholds of its own, so the card and the probability panel cannot
    end up saying different things about one stock on one day.

    MODULE EVIDENCE IS A CORROBORATION CHECK, NOT A VOTE
    ----------------------------------------------------
    Where trend, volume or market context contradict the measured history, the
    contradiction is reported in `conflicts`. It is deliberately not averaged
    away: a weighted blend of seven verdicts against a 20% sample would produce a
    number with no sample size and no margin attached.

    NOT AN EXECUTION SYSTEM
    -----------------------
    There is no BUY, SELL or HOLD state here and no control anywhere near it. The
    four states are favourable, neutral, unfavourable and insufficient evidence.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=TCS&horizon=intraday"}), 400

    try:
        probability, verdict, gaps, horizon, results, history = _measure(
            symbol, horizon_key=_arg("horizon", "swing"))
    except _MeasurementFailed as failure:
        return failure.response

    backtest = _backtest_assessment(history, horizon.key)

    from analysis.assessment import derive_assessment

    result = derive_assessment(
        verdict,
        report=results,
        probability=probability,
        backtest=backtest.as_dict() if backtest is not None else None,
    )

    payload = result.as_dict()
    payload.update({
        "ok": True,
        "horizon_info": horizon.as_dict(),
        "data_gaps": gaps,
        "probability_payload": probability.as_dict(),
    })
    return jsonify(payload)


# ---------------------------------------------------------------------------
# NEXUS verdict
# ---------------------------------------------------------------------------
@bp.get("/verdict")
def verdict():
    """
    One word - FAVOURABLE, NEUTRAL, UNFAVOURABLE or INSUFFICIENT EVIDENCE - and
    the measured numbers behind it.

    A verdict is a reading of the probability result, not a second measurement.
    `derive_verdict` is a pure function of what `assess_probability` returned:
    it fetches nothing and computes no indicator, which is what stops the card
    and the backtest from ever disagreeing.

    NOT A RECOMMENDATION. There is deliberately no BUY, SELL or HOLD state, and
    no execution control anywhere near it. The verdict names a direction the
    comparable past cases leaned; the percentages beside it show how wide that
    gap was, and the evidence grade shows how much it is worth.

    INSUFFICIENT EVIDENCE IS A VERDICT, NOT AN ERROR
    -----------------------------------------------
    Too few comparable observations, no qualifying signals, a hole in the
    history, or data older than the staleness limit all produce that state with
    the engine's own reasons attached. No percentage is ever published beside it.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=intraday"}), 400

    try:
        probability, verdict, gaps, horizon, _results, _history = _measure(
            symbol, horizon_key=_arg("horizon", "swing"))
    except _MeasurementFailed as failure:
        return failure.response

    payload = verdict.as_dict()
    payload.update({
        "ok": True,
        "horizon_info": horizon.as_dict(),
        "data_gaps": gaps,
        # The probability payload travels with the verdict so the UI can show the
        # baseline alongside the conditional without a second request, and so the
        # two are guaranteed to be describing the same measurement.
        "probability_payload": probability.as_dict(),
    })
    return jsonify(payload)


# ---------------------------------------------------------------------------
# Spoken-symbol resolution
# ---------------------------------------------------------------------------
@bp.get("/resolve")
def resolve():
    """
    Turn something a person said into a ticker NEXUS supports.

    Exists because a voice interface must never guess. The whole point is that
    "infosys" resolves to INFY only because INFY is in the shipped universe, and
    that an unrecognised phrase resolves to nothing rather than to a plausible
    neighbour. A wrong ticker is the one failure this endpoint is built to avoid:
    it would silently analyse a different company than the user named, and every
    number on the screen would then refer to something else.

    Returns `resolved: false` with a reason the UI can speak when it cannot
    resolve. It never returns a best guess.
    """
    from data.symbols import resolve_spoken_symbol

    phrase = _arg("q") or _arg("text") or ""
    if not phrase.strip():
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No phrase supplied.",
                        "hint": "Pass ?q=infosys"}), 400

    outcome = resolve_spoken_symbol(phrase)

    import config as cfg

    payload = dict(outcome)
    payload.update({
        "ok": True,
        # The supported list travels with the answer so the UI can show what the
        # user could have said instead of just refusing.
        "supported": sorted(cfg.DEFAULT_UNIVERSE),
        "exchange": None,
    })

    # --- the imported security master, when there is one -------------------
    # Widens this endpoint from "20 tickers" to every listed NSE and BSE equity,
    # and adds company names, scrip codes and ISINs. The keys above are unchanged,
    # so the voice layer and the command bar keep working untouched.
    #
    # An AMBIGUOUS answer is reported as ambiguous and never guessed. Resolving
    # "HDFC" to whichever of nine companies happened to be first would be the one
    # failure a resolver must not have.
    try:
        from data.universe.resolver import current_universe, resolve as universe_resolve
        universe = current_universe()
        if universe is not None:
            widened = universe_resolve(phrase, exchange=_arg("exchange"))
            payload.update({
                "resolved": bool(widened.get("resolved")),
                "ambiguous": bool(widened.get("ambiguous")),
                "candidates": widened.get("candidates", []),
                "ticker": widened.get("ticker"),
                "name": widened.get("name"),
                "isin": widened.get("isin"),
                "series": widened.get("series"),
                "scrip_code": widened.get("scrip_code"),
                "listing_status": widened.get("listing_status"),
                "match": widened.get("match"),
                "source": widened.get("source"),
                "suggestions": widened.get("suggestions", []),
                "reason": widened.get("reason", ""),
                "key": widened.get("key"),
                "provider_symbol": widened.get("provider_symbol"),
                "universe_listings": len(universe),
                # The full supported list is thousands of entries. Only the shipped
                # list is echoed, because a JSON array of 8,921 tickers on every
                # resolve would be a slow, pointless download on the voice path.
                "universe_loaded": True,
            })
            if payload["resolved"]:
                payload["exchange"] = widened.get("exchange")
                payload["is_index"] = False
            return jsonify(payload)
    except Exception:  # noqa: BLE001 - the shipped path must still answer
        pass

    if outcome["resolved"]:
        try:
            described = describe_symbol(outcome["ticker"],
                                        _arg("exchange", "NSE"))
            payload["exchange"] = described["exchange"]
            payload["provider_symbol"] = described["provider_symbol"]
            payload["is_index"] = described["is_index"]
        except Exception:  # noqa: BLE001
            payload["exchange"] = _arg("exchange", "NSE")

    # A refusal is still a successful request: the caller asked "what did you
    # hear?", and "nothing I can trust" is a complete answer.
    return jsonify(payload)


def exc_kind(exc: Exception) -> str:
    """The provider error kind, when it is one, and a generic name when not."""
    return getattr(exc, "kind", "bad_request")


# ---------------------------------------------------------------------------
# Backtesting
# ---------------------------------------------------------------------------
@bp.get("/backtest")
def backtest():
    """
    Run the horizon's strategy over real history, with a buy-and-hold benchmark.

    There are deliberately NO parameter inputs for strategy thresholds. A grid
    that searches parameters until a backtest looks good will always find one,
    and presenting the winner as a result is overfitting dressed as research.
    Only capital and the optional stop/target are exposed, because those are
    risk choices the user actually makes rather than things to be tuned.

    The stop and target are percentages of the fill price. Leaving them unset
    matches how the strategies were originally written and is the honest
    baseline: their own exit rules decide when to leave.

    INSUFFICIENT DATA IS A REAL ANSWER HERE TOO. Intraday horizons frequently
    have too little history for a strategy warm-up, and a backtest over 12 bars
    would produce a confident-looking number from nothing.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=swing"}), 400

    horizon_key = _arg("horizon", "swing")
    try:
        horizon = hz.get_horizon(horizon_key)
    except KeyError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    capital = _arg("capital", cfg.INITIAL_CAPITAL)
    try:
        capital = float(capital)
        if capital <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": f"capital must be a positive number, got {capital!r}."}), 400

    levels: dict = {}
    for name in ("stop_loss_pct", "take_profit_pct"):
        raw = _arg(name)
        if raw is None or raw == "":
            levels[name] = None
            continue
        try:
            value = float(raw)
            if not 0 < value < 1:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({
                "ok": False, "kind": "bad_request",
                "message": f"{name} must be between 0 and 1 as a fraction, got {raw!r}.",
                "hint": "A 3% stop is 0.03, not 3.",
            }), 400
        levels[name] = value

    provider = _provider()

    try:
        history = provider.get_history(symbol, _arg("exchange", "NSE"),
                                       interval=horizon.interval,
                                       period=horizon.history_period)
    except ProviderError as exc:
        if exc.kind == "data_unavailable":
            return _error_response(exc)
        return jsonify({"ok": False, "kind": exc.kind, "message": exc.message,
                        "hint": exc.hint}), 503

    if history is None or len(history) < 2:
        return jsonify({
            "ok": False, "kind": "data_unavailable",
            "message": f"Not enough history for {symbol} at {horizon.interval} to backtest.",
            "hint": "Try a longer period or a daily-horizon strategy.",
        }), 404

    strategy = strategy_for_horizon(horizon.key)
    warmup = getattr(strategy, "warmup", 0)
    usable = len(history) - warmup

    # Refuse before running rather than reporting a number computed from bars the
    # strategy was not allowed to see. A backtest shorter than the warm-up is
    # arithmetically valid and analytically meaningless.
    if usable < 1:
        return jsonify({
            "ok": False,
            "kind": "insufficient_data",
            "available": False,
            "message": (f"{horizon.name} needs {warmup} bars before it can signal, and "
                        f"only {len(history)} are available."),
            "hint": ("Free intraday data typically goes back about 60 days. Use the "
                     "Swing, Positional or Long-Term horizon, or a longer period."),
            "horizon": horizon.key,
            "bars_available": len(history),
            "warmup": warmup,
            "assessment": {
                "verdict": "INSUFFICIENT DATA - no backtest was run.",
                "caveats": ["Running a strategy over fewer bars than its own warm-up "
                            "produces a number, but not a meaningful one."],
                "beats_benchmark": None, "edge_over_benchmark_pct": None, "strong": False,
            },
        }), 422

    product = (cfg.PRODUCT_INTRADAY if hz.is_intraday_interval(horizon.interval)
               else cfg.PRODUCT_DELIVERY)

    bundle = btrun.run_strategy(
        history, strategy, symbol.upper(),
        capital=capital, product=product,
        stop_loss_pct=levels["stop_loss_pct"],
        take_profit_pct=levels["take_profit_pct"],
    )

    payload = btrun.to_payload(bundle, symbol.upper(), horizon, extra={
        "data": {
            "bars": len(history),
            "interval": horizon.interval,
            "usable_bars": max(usable, 0),
            "warmup": warmup,
            "first_bar": history.index[0].isoformat(),
            "last_bar": history.index[-1].isoformat(),
            "source": provider.name,
        },
        "settings": {
            "capital": capital,
            "product": product,
            "stop_loss_pct": levels["stop_loss_pct"],
            "take_profit_pct": levels["take_profit_pct"],
        },
    })
    return jsonify(payload)


# ---------------------------------------------------------------------------
# AI layer
# ---------------------------------------------------------------------------
@bp.get("/explain")
def explain():
    """
    A plain-English explanation of NEXUS's own findings, from a remote model.

    WHAT THIS ENDPOINT WILL NOT DO
    ------------------------------
    It will not compute anything, supply a figure, or return an opinion the
    analysis layer did not already produce. The model receives prose only and
    its reply is verified before it is served: promise language causes the whole
    reply to be discarded, and any figure not present in the source data is
    removed and reported.

    There is no fallback. If the AI layer is off, unconfigured, offline,
    unreachable, slow or returns something untrustworthy, this returns an error
    and nothing else. It will not substitute a stored paragraph written to look
    like model output - a canned "explanation" is not an explanation, and
    labelling one as AI output would be the worst lie in the application.

    The analysis beside this is computed locally and is complete without it.
    """
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "Pass ?symbol=RELIANCE&horizon=swing"}), 400

    horizon_key = _arg("horizon", "swing")
    try:
        horizon = hz.get_horizon(horizon_key)
    except KeyError as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    # Checked BEFORE any network work, so an unconfigured layer costs nothing
    # and the user is told why immediately rather than after a slow fetch.
    ai_state = ai.status()
    if not ai_state["available"]:
        return jsonify({
            "ok": False,
            "kind": ai_state["reason"],
            "available": False,
            "message": ai_state["message"],
            "hint": ai_state["hint"],
            "ai": ai_state,
        }), 503

    provider = _provider()
    gaps: list[str] = []

    try:
        history = provider.get_history(symbol, _arg("exchange", "NSE"),
                                       interval=horizon.interval,
                                       period=horizon.history_period)
    except ProviderError as exc:
        if exc.kind == "data_unavailable":
            return _error_response(exc)
        return jsonify({"ok": False, "kind": exc.kind, "message": exc.message,
                        "hint": exc.hint}), 503

    fundamentals = None
    if horizon.uses("fundamentals"):
        try:
            fundamentals = provider.get_fundamentals(symbol, _arg("exchange", "NSE"))
        except ProviderError as exc:
            gaps.append(f"Fundamentals unavailable: {exc.message}")

    context = None
    try:
        context = provider.get_market_context()
    except ProviderError as exc:
        gaps.append(f"Market context unavailable: {exc.message}")

    built = report.build_horizon_report(
        history, symbol.upper(), _arg("exchange", "NSE").upper(), horizon,
        source=provider.name, fundamentals=fundamentals, context=context,
    )

    brief = ai.build_brief(built)

    # Deliberately NOT passing the trade setup into the brief. Computing it needs
    # a second full run of every analysis module, which roughly doubles the work
    # and the memory for a paragraph that would only mention it in passing. The
    # setup has its own screen and its own endpoint.

    try:
        explanation = ai.explain(brief)
    except ai.AiUnavailable as exc:
        return jsonify({
            "ok": False, "kind": exc.kind, "message": exc.message, "hint": exc.hint,
            "ai": ai.status(),
        }), 502

    payload = explanation.as_dict()
    payload.update({
        "ok": True,
        "symbol": symbol.upper(),
        "horizon": horizon.key,
        "data_gaps": gaps,
        "brief_figures": len(brief.figures),
        "brief_sent": len(brief.text),
    })
    return jsonify(payload)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
@bp.get("/settings")
def get_settings():
    """
    Every setting, with its current value, default, bounds and help text.

    The shape is driven entirely by `config.SETTINGS_SPEC`, so a setting cannot
    exist here and not in the form, or in the file and not in the API.
    """
    payload = settings.current()
    payload["key_env"] = settings.describe_key_env()
    return jsonify(payload)


@bp.post("/settings")
def save_settings():
    """
    Write settings. Requires a restart to take effect, and says so.

    Merges rather than replaces, so a client that sends only the fields it
    renders cannot delete settings it does not know about.

    ALL-OR-NOTHING ON PURPOSE: if any field is rejected, nothing is written.
    A partially applied settings file looks deliberate and is the hardest kind of
    bug to notice, because the screen shows the value you just set.
    """
    body = request.get_json(silent=True)
    if body is None:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No JSON body was sent.",
                        "hint": 'Send {"auto_refresh_seconds": 120}'}), 400

    values = body.get("values", body)
    if not isinstance(values, dict):
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "`values` must be a JSON object."}), 400

    try:
        saved = settings.save(values, replace=bool(body.get("replace")))
    except settings.SettingsError as exc:
        return jsonify({
            "ok": False, "kind": "invalid_settings",
            "message": exc.message,
            "problems": exc.problems,
        }), 400

    saved["key_env"] = settings.describe_key_env()
    saved["saved"] = sorted(values.keys())
    return jsonify(saved)


@bp.delete("/settings")
def delete_settings():
    """Remove one setting, or all of them, so the shipped defaults apply again."""
    names = _arg("name")
    if names:
        names = [n.strip() for n in names.split(",") if n.strip()]
        unknown = [n for n in names if n not in settings.SPEC]
        if unknown:
            return jsonify({
                "ok": False, "kind": "bad_request",
                "message": f"Not a setting NEXUS knows: {', '.join(unknown)}.",
                "hint": f"Known settings: {', '.join(sorted(settings.SPEC))}",
            }), 400
    payload = settings.reset(names)
    payload["key_env"] = settings.describe_key_env()
    payload["reset"] = names or "all"
    return jsonify(payload)


# ---------------------------------------------------------------------------
# Watchlist and portfolio
# ---------------------------------------------------------------------------
# NOTE ON REFRESH RATE
# --------------------
# Neither endpoint schedules anything or polls anything. The user presses
# Refresh, or opts into a timer on the client side, and the interval floor is
# enforced in the interface. Repeating a request here is cheap because the
# 60-second quote cache absorbs it - the cost of polling every second is on the
# data source, and on a 4 GB machine, not here.


@bp.get("/watchlist")
def get_watchlist():
    """
    The watchlist, with a price for each symbol.

    Per-symbol isolation is the whole point: one dead symbol yields an entry with
    an `error` and `price: None`, and every other symbol still renders. A
    twenty-symbol watchlist where one ticker is delisted must not come back blank.
    """
    items = get_store().list_watchlist()
    if not items:
        return jsonify({"ok": True, "items": [], "errors": {}, "limit": MAX_WATCHLIST})

    provider = _provider()
    errors: dict[str, str] = {}
    rows: list[dict] = []

    for item in items:
        row = {"symbol": item.symbol, "exchange": item.exchange,
               "horizon": item.horizon, "added_at": item.added_at}
        try:
            quote = provider.get_quote(item.symbol, item.exchange)
            row.update({
                "price": quote.price,
                "previous_close": quote.previous_close,
                "change": quote.change,
                "change_pct": quote.change_pct,
                "as_of": quote.as_of,
                "market_state": quote.market_state,
                "is_stale": quote.is_stale,
                "error": None,
            })
        except ProviderError as exc:
            # Absent, not zero. A missing price is not a price of zero.
            row.update({"price": None, "previous_close": None, "change": None,
                        "change_pct": None, "as_of": None, "market_state": None,
                        "is_stale": False, "error": exc.message})
            errors[item.symbol] = exc.kind
        rows.append(row)

    return jsonify({"ok": True, "items": rows, "errors": errors, "limit": MAX_WATCHLIST})


@bp.post("/watchlist")
def add_watchlist():
    """Add or update one watchlist entry."""
    payload = request.get_json(silent=True) or {}
    symbol = str(payload.get("symbol", "")).strip()
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": "POST {\"symbol\": \"RELIANCE\"}"}), 400
    try:
        item = WatchItem(
            symbol=symbol,
            exchange=payload.get("exchange", "NSE"),
            horizon=payload.get("horizon", "swing"),
        )
        items = get_store().add_to_watchlist(item)
    except ProviderError as exc:
        return _error_response(exc)
    except StateError as exc:
        return _state_error_response(exc)
    return jsonify({"ok": True, "items": [i.as_dict() for i in items],
                    "count": len(items), "limit": MAX_WATCHLIST}), 201


@bp.delete("/watchlist")
def delete_watchlist():
    """Remove one watchlist entry."""
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied."}), 400
    try:
        items = get_store().remove_from_watchlist(symbol, _arg("exchange", "NSE"))
    except ProviderError as exc:
        return _error_response(exc)
    except StateError as exc:
        return _state_error_response(exc)
    return jsonify({"ok": True, "items": [i.as_dict() for i in items],
                    "count": len(items)})


@bp.get("/portfolio")
def get_portfolio():
    """
    Open positions with P/L, position value and per-position status.

    P/L IS NULL WHEN THE PRICE IS UNKNOWN
    --------------------------------------
    This is the single most important line in the endpoint. A position whose
    price could not be fetched reports `pnl: null` and `pnl_pct: null` - not
    zero. Zero would render as "this position is exactly break-even", which is a
    specific and completely unsupported claim, and on a portfolio page it would
    sit beside genuinely flat positions looking identical to them.
    """
    positions = get_store().list_positions()
    if not positions:
        return jsonify({"ok": True, "items": [], "totals": _empty_totals(),
                        "errors": {}, "limit": MAX_POSITIONS, "note": BROKER_NOTE})

    provider = _provider()
    errors: dict[str, str] = {}
    rows: list[dict] = []

    for position in positions:
        row = dict(position.as_dict())
        row.update({"price": None, "market_value": None, "pnl": None, "pnl_pct": None,
                    "error": None})
        try:
            quote = provider.get_quote(position.symbol, position.exchange)
            row["price"] = quote.price
            row["market_value"] = quote.price * position.quantity
            row["pnl"] = row["market_value"] - position.cost_basis
            row["cost_basis"] = position.cost_basis
            row["pnl_pct"] = (row["pnl"] / position.cost_basis * 100.0) \
                if position.cost_basis else None
            row["as_of"] = quote.as_of
            row["market_state"] = quote.market_state
            row["is_stale"] = quote.is_stale
        except ProviderError as exc:
            row["error"] = exc.message
            errors[position.symbol] = exc.kind

        rows.append(row)

    return jsonify({
        "ok": True, "items": rows,
        "totals": _portfolio_totals(rows),
        "errors": errors, "limit": MAX_POSITIONS,
        "note": BROKER_NOTE,
    })


@bp.post("/portfolio")
def add_position():
    """
    Record a position, or add to an existing one.

    Adding to an existing position merges at a weighted average cost, because
    overwriting the basis on a second purchase would silently change what the
    P/L is measured against.
    """
    payload = request.get_json(silent=True) or {}
    symbol = str(payload.get("symbol", "")).strip()
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": 'POST {"symbol": "RELIANCE", "quantity": 10, '
                                '"average_price": 1180.5}'}), 400

    try:
        position = Position(
            symbol=symbol,
            exchange=payload.get("exchange", "NSE"),
            quantity=payload.get("quantity"),
            average_price=payload.get("average_price"),
            timeframe=payload.get("timeframe", ""),
            note=payload.get("note", ""),
        )
        items = get_store().upsert_position(position)
    except ProviderError as exc:
        return _error_response(exc)
    except StateError as exc:
        return _state_error_response(exc)
    except (TypeError, ValueError) as exc:
        return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400

    return jsonify({"ok": True, "items": [p.as_dict() for p in items],
                    "count": len(items), "limit": MAX_POSITIONS}), 201


@bp.delete("/portfolio")
def delete_position():
    """Remove a recorded position."""
    symbol = _arg("symbol")
    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied."}), 400
    try:
        items = get_store().remove_position(symbol, _arg("exchange", "NSE"))
    except ProviderError as exc:
        return _error_response(exc)
    except StateError as exc:
        return _state_error_response(exc)
    return jsonify({"ok": True, "items": [p.as_dict() for p in items],
                    "count": len(items)})


def _empty_totals() -> dict:
    return {"market_value": None, "cost_basis": None, "pnl": None, "pnl_pct": None,
            "priced_positions": 0, "unpriced_positions": 0}


def _portfolio_totals(rows: list[dict]) -> dict:
    """
    Totals across every position that could be priced.

    Positions with no price are counted and reported as unpriced, and excluded
    from the totals. Including them at zero would understate the portfolio
    silently; excluding them without saying so would make the total look complete
    when it is not. Both are wrong, so the count is right there.
    """
    priced = [r for r in rows if r.get("market_value") is not None]
    unpriced = len(rows) - len(priced)
    if not priced:
        return {**_empty_totals(), "unpriced_positions": unpriced}

    market_value = sum(r["market_value"] for r in priced)
    cost_basis = sum(r["cost_basis"] for r in priced)
    pnl = market_value - cost_basis
    return {
        "market_value": market_value,
        "cost_basis": cost_basis,
        "pnl": pnl,
        "pnl_pct": (pnl / cost_basis * 100.0) if cost_basis else None,
        "priced_positions": len(priced),
        "unpriced_positions": unpriced,
    }


def _state_error_response(exc: StateError):
    """
    A state failure, mapped to a status code.

    A corrupt file is a 500 - something genuinely went wrong on this machine. A
    rejected entry is a 400. A full list is a 409. Keeping them distinct means
    the interface can say "remove a symbol first" rather than "something broke".
    """
    kind = getattr(exc, "kind", None)
    if kind is None:
        text = exc.message.lower()
        if "already holds" in text:
            kind = "full"
        elif "is not valid json" in text or "different version" in text or "not contain" in text:
            kind = "state_corrupt"
        else:
            kind = "bad_request"

    status = {"full": 409, "state_corrupt": 500}.get(kind, 400)
    payload = {"ok": False, "kind": kind, "message": exc.message, "hint": exc.hint}
    if getattr(exc, "backup", None):
        payload["backup"] = exc.backup
    return jsonify(payload), status


# ===========================================================================
# STOCK UNIVERSE
# ===========================================================================
# The official exchange security masters. Downloading lives in `data/universe/`
# because that is where every other network call in NEXUS lives; these endpoints
# only surface it.
#
# A REFRESH IS NOT A MARKET-DATA CALL. It reads listing information from the
# exchanges. Prices come from the provider, separately, so a successful universe
# refresh says nothing about whether a price can be fetched - and a security the
# provider cannot price is still a security that is listed.


@bp.get("/universe")
def universe_status():
    """
    What is in the saved universe, and how stale it is.

    Returns MEASURED coverage counts. Nothing here is a constant, and the three
    genuine gaps - NSE SME, BSE SME and an NSE trading-status column - are reported
    as measured zeros with the reason attached, so a reader can tell "the source
    does not publish this" from "NEXUS did not look".
    """
    from data.universe import resolver
    from data.universe.sources import available_sources, manual_import_help

    universe = resolver.current_universe()
    return jsonify({"ok": True,
                    "status": resolver.universe_status(),
                    "coverage": resolver.coverage(universe),
                    "sources": available_sources(),
                    "import_help": manual_import_help()})


@bp.post("/universe/refresh")
def universe_refresh():
    """
    Download both exchanges' security masters and import them.

    Never overwrites a good universe with a broken one. The order is always
    fetch -> parse -> dedupe -> validate -> replace, and a failure at any step leaves
    the saved file exactly as it was, so search keeps working.

    A PARTIAL result - one exchange answered, the other refused - is reported as
    partial, and is only saved when there is no previous universe to protect.
    Silently replacing a complete universe with half of one would delete an
    exchange, and it would present to the user as "this company is not listed".
    """
    payload = request.get_json(silent=True) or {}
    timeout = _int_arg("timeout", cfg.UNIVERSE_FETCH_TIMEOUT, 15, 300)
    from data.universe import importer

    result = importer.refresh_from_official(timeout=timeout)
    body = {"ok": result.ok, "result": result.as_dict()}
    if result.universe is not None:
        from data.universe import resolver
        body["coverage"] = resolver.coverage(result.universe)
    # A refused source is NOT a server fault. The previous universe is intact and
    # the caller needs to read WHY, so this is a 200 with an honest payload rather
    # than an error the UI has to unpack.
    return jsonify(body)


@bp.post("/universe/import")
def universe_import():
    """
    Import a security-master file the user obtained themselves.

    The path for when direct downloading is unavailable - which is a case NEXUS
    expects, because exchanges rate-limit automated clients and NEXUS does not work
    around that.

    Accepts an uploaded file, a path inside the NEXUS directory, or pasted content.
    The format is detected from the CONTENT, so a CSV named `.xls` and a JSON named
    `.txt` both work.

    Validated exactly like a download: nothing is replaced until the import passes.
    """
    from data.universe import importer

    payload = None
    filename = "manual_import"
    raw = None

    uploaded = request.files.get("file")
    if uploaded is not None:
        filename = uploaded.filename or filename
        raw = uploaded.read()
    else:
        payload = request.get_json(silent=True) or {}
        filename = str(payload.get("filename") or filename)

        local = str(payload.get("path") or "").strip()
        if local:
            # Refuse anything outside the project directory. This is a local
            # single-user app with no authentication, so an endpoint that reads an
            # arbitrary path on request is a foot-gun, not a feature.
            try:
                resolved = Path(local).expanduser().resolve()
            except OSError:
                resolved = Path(local).expanduser()
            base = Path(cfg.BASE_DIR).resolve()
            try:
                resolved.relative_to(base)
            except ValueError:
                return jsonify({"ok": False, "kind": "bad_request",
                                "message": "That file is outside the NEXUS "
                                           "directory, so it will not be read.",
                                "hint": f"Copy it into {base} and use that path, or "
                                        f"upload it instead."}), 400
            if not resolved.is_file():
                return jsonify({"ok": False, "kind": "bad_request",
                                "message": "No file at that path.",
                                "hint": str(resolved)}), 400
            # A 50 MB ceiling. These files are a few MB; anything larger is not a
            # security master, and reading it would exhaust memory on a 4 GB machine.
            if resolved.stat().st_size > 50_000_000:
                return jsonify({"ok": False, "kind": "bad_request",
                                "message": "That file is too large to be a security "
                                           "master.",
                                "hint": "Files above 50 MB are refused."}), 400
            raw = resolved.read_bytes()

        if raw is None:
            text = payload.get("content")
            if text:
                raw = str(text).encode("utf-8", errors="replace")

    if not raw:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No file supplied.",
                        "hint": "Upload the file, give a path inside the NEXUS "
                                "directory, or paste its contents."}), 400

    try:
        result = importer.import_file(raw, filename=filename)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "kind": "bad_import",
                        "message": str(exc)[:400],
                        "hint": "The previous stock universe has been kept."}), 400

    body = {"ok": result.ok, "result": result.as_dict()}
    if result.universe is not None:
        from data.universe import resolver
        body["coverage"] = resolver.coverage(result.universe)
    return jsonify(body)


@bp.post("/universe/verify")
def universe_verify():
    """
    Measure how much of the universe the market-data provider can actually price.

    A SEPARATE, EXPLICIT action rather than part of search or refresh, for two
    reasons:

      1. It costs one request per listing. Doing it during a search would make the
         search box unusable and would rate-limit the user out of their own app.
      2. The answer changes with the market, so a figure cached inside a security
         master would be stale within the hour.

    Every listing that could NOT be priced is reported rather than dropped. A
    security the provider cannot reach is still listed, and saying otherwise is the
    failure this whole layer exists to prevent.
    """
    from data.universe import resolver
    from data.universe import store
    from data.universe.provider_probe import verify_listings

    universe = store.load()
    if universe is None:
        return jsonify({"ok": False, "kind": "no_universe",
                        "message": "No stock universe has been imported yet.",
                        "hint": "Refresh or import the security masters first."}), 400

    limit = _int_arg("limit", 40, 1, cfg.UNIVERSE_SEARCH_MAX)
    outcome = verify_listings(universe, limit=limit)
    store.save(universe)
    return jsonify({"ok": True, "result": outcome,
                    "coverage": resolver.coverage(universe)})


# ===========================================================================
# PAPER TRADING - VIRTUAL MONEY ONLY
# ===========================================================================
# There is no broker, no Demat account and no exchange route anywhere below. A
# "fill" is a line in a local JSON file that `paper.SimulationBroker` computed
# from a real market price. Nothing here settles, transfers, deposits or withdraws
# anything, and nothing here can be pointed at a real exchange by configuration
# because there is no client to configure.
#
# The three order-shaped endpoints - ticket, order, reset - all go through
# `_paper_order()` so a preview and the execution it becomes cannot disagree about
# the price, the charges or the slippage. That mirrors the `_measure()` helper the
# probability, verdict and assessment endpoints share, for the same reason: three
# code paths pricing one order is three chances to show the user one number and
# charge them another.

PAPER_DISCLAIMER = (
    "PAPER TRADING - VIRTUAL MONEY. This is a simulation with no broker, no Demat "
    "account and no real money in it. Nothing placed here reaches an exchange, and "
    "nothing here can be withdrawn. Prices are real and labelled with how current "
    "they are; the fills, the charges and the slippage are modelled assumptions."
)


def _paper_reference(symbol: str, exchange: str):
    """
    Fetch a price for the simulation, and label how current it is.

    Returns `(ReferencePrice | None, error_payload | None)`. `None` means the
    provider could not answer, and the caller must refuse rather than price
    against something it invented.
    """
    try:
        quote = _provider().get_quote(symbol, exchange)
    except ProviderError as exc:
        return None, _error_response(exc)
    except ValueError as exc:
        return None, (jsonify({"ok": False, "kind": "bad_request",
                               "message": str(exc)}), 400)

    status, note = classify_quote_freshness(quote)
    return ReferencePrice(
        price=quote.price,
        as_of=quote.as_of or "",
        data_status=status,
        data_status_note=note,
        previous_close=quote.previous_close,
        market_state=quote.market_state,
    ), None


def _paper_order(payload: dict, *, execute: bool):
    """
    Price an order, and optionally apply it.

    This is the single path both `/paper/ticket` and `/paper/order` take. The
    difference is one word: `execute`. Nothing else, so what the confirmation
    dialog showed and what the account was actually charged are produced by the
    same arithmetic on the same inputs.
    """
    side = payload.get("side", "buy")
    symbol = str(payload.get("symbol", "")).strip()
    exchange = str(payload.get("exchange", "NSE") or "NSE").strip().upper()
    product = str(payload.get("product", "delivery") or "delivery").strip().lower()
    analysis_ref = str(payload.get("analysis_ref", "") or "")[:200]

    if not symbol:
        return jsonify({"ok": False, "kind": "bad_request",
                        "message": "No symbol supplied.",
                        "hint": 'POST {"side": "buy", "symbol": "RELIANCE", '
                                '"quantity": 10}'}), 400

    # quantity comes straight off the wire, so it is validated rather than coerced.
    # `SimulationBroker` refuses a string, a float, a bool and anything <= 0; this
    # only has to survive JSON, where a number may legitimately arrive as a string
    # from a hand-written request but must still be a whole number of shares.
    quantity = payload.get("quantity")
    if isinstance(quantity, str) and quantity.strip().lstrip("+-").isdigit():
        quantity = float(quantity.strip())

    store = get_store()
    account = store.read_paper_account()

    reference, failure = _paper_reference(symbol, exchange)
    if failure is not None:
        return failure

    broker = SimulationBroker()
    stop_price = payload.get("stop_price")

    try:
        if execute:
            ticket, trade, account = broker.execute(
                account, side, symbol, exchange, quantity, reference,
                product=product, stop_price=stop_price, analysis_ref=analysis_ref)
            store.write_paper_account(account)
        else:
            # A preview is a promise that it changed nothing. It is not written.
            ticket = broker.preview(
                account, side, symbol, exchange, quantity, reference,
                product=product, stop_price=stop_price)
            trade = None
    except PaperOrderRejected as exc:
        return jsonify({"ok": False, "kind": "paper_rejected",
                        "message": exc.message, "hint": exc.hint}), 400
    except StateError as exc:
        return _state_error_response(exc)

    # The valuation uses the same prices the order was just priced against, so the
    # portfolio figure and the fill figure cannot come from different fetches.
    prices = {(p.symbol, p.exchange): reference
              for p in account.positions
              if p.symbol == ticket.symbol and p.exchange == ticket.exchange}
    totals = mark_to_market(account, prices)

    body = {"ok": True, "disclaimer": PAPER_DISCLAIMER, "ticket": ticket.as_dict(),
            "account": _paper_summary(account, totals),
            "executed": bool(execute)}
    if trade is not None:
        body["trade"] = trade.as_dict()
    return jsonify(body), (201 if execute else 200)


def _paper_summary(account, totals: dict) -> dict:
    """The account, in the shape the UI and the voice layer both read."""
    return {
        "disclaimer": PAPER_DISCLAIMER,
        "virtual_money": True,
        "starting_capital": totals["starting_capital"],
        "cash": totals["cash"],
        "invested_value": totals["invested_value"],
        "current_value": totals["current_value"],
        "portfolio_value": totals["portfolio_value"],
        "realised_pnl": totals["realised_pnl"],
        "unrealised_pnl": totals["unrealised_pnl"],
        "total_pnl": totals["total_pnl"],
        "total_return_pct": totals["total_return_pct"],
        "open_positions": totals["open_positions"],
        "completed_trades": totals["completed_trades"],
        "unpriced_positions": totals["unpriced_positions"],
        "positions": totals["positions"],
        # The trade log travels WITH the account, in chronological order - the paper
        # view reverses it for display. It used to be omitted here while
        # `views/paper.js` rendered it, which threw `account.trades is not
        # iterable` and put an error panel over the whole page.
        "trades": [t.as_dict() for t in account.trades],
        "slippage_rate": SimulationBroker().slippage_rate,
    }


def _paper_mark_to_market(account):
    """
    Value every open position, fetching one quote per distinct symbol.

    Each position is priced on its own. A position whose quote fails is reported
    as unpriced and the ACCOUNT totals are withheld rather than understated - a
    portfolio that silently drops one holding looks smaller than it is, and a
    return percentage computed from it would be quietly wrong.
    """
    wanted = {}
    for position in account.positions:
        wanted.setdefault((position.symbol, position.exchange), position)
    if not wanted:
        return mark_to_market(account, {})

    prices = {}
    errors = {}
    for (symbol, exchange), _position in wanted.items():
        reference, failure = _paper_reference(symbol, exchange)
        if failure is not None:
            errors[f"{symbol}:{exchange}"] = failure[0].get_json().get("message", "")
            continue
        prices[(symbol, exchange)] = reference
    totals = mark_to_market(account, prices)
    totals["errors"] = errors
    return totals


@bp.get("/paper")
def paper_account():
    """
    The virtual account: cash, open positions, totals and the data-status labels.

    GET, because reading the account must never be able to change it. There is no
    query parameter that places an order; the only way to fill one is to POST to
    `/paper/order`, and that requires a body a person filled in.
    """
    account = get_store().read_paper_account()
    totals = _paper_mark_to_market(account)
    return jsonify({"ok": True, "account": _paper_summary(account, totals)})


@bp.post("/paper/ticket")
def paper_ticket():
    """
    Price a virtual order WITHOUT placing it.

    This is what the confirmation dialog renders. It performs every check the real
    call performs - quantity, cash, held quantity, price - and writes nothing. A
    rejected ticket says why before anyone commits to clicking.
    """
    return _paper_order(request.get_json(silent=True) or {}, execute=False)


@bp.post("/paper/order")
def paper_order():
    """
    Place a VIRTUAL order. Still requires an explicit confirmation.

    The re-pricing on this path is deliberate. The ticket may have been priced
    seconds or minutes ago, and the fill uses the price as it is now, labelled
    with how current that price is. The user sees what they paid; they are not
    quietly given the price from a stale dialog.
    """
    return _paper_order(request.get_json(silent=True) or {}, execute=True)


@bp.get("/paper/history")
def paper_history():
    """
    Every simulated fill, newest first.

    Newest first because the question being asked is almost always "what did I
    just do". `symbol` and `side` filter the list; neither changes the log, which
    is append-only, so a filter can never quietly rewrite what happened.
    """
    account = get_store().read_paper_account()
    trades = list(reversed(account.trades))
    symbol = str(request.args.get("symbol", "") or "").strip()
    side = str(request.args.get("side", "") or "").strip().lower()

    dropped = []
    if symbol:
        from data.symbols import describe_symbol
        ticker = describe_symbol(symbol, request.args.get("exchange", "NSE"))["ticker"]
        trades = [t for t in trades if t.symbol == ticker]
    if side:
        kept = [t for t in trades if t.side == side]
        if not kept:
            dropped.append(side)
        trades = kept

    return jsonify({"ok": True, "disclaimer": PAPER_DISCLAIMER,
                    "trades": [t.as_dict() for t in trades],
                    "count": len(trades), "total_logged": len(account.trades)})


@bp.post("/paper/reset")
def paper_reset():
    """
    Delete the virtual portfolio and trade log and start again at Rs 1,00,000.

    Requires `confirm: true` in the body. The flag is not decoration: without it a
    prefetch, a stray retry or a bookmarked POST could wipe a trading history, and
    this is the one endpoint in NEXUS that destroys something the user made.
    """
    payload = request.get_json(silent=True) or {}
    if payload.get("confirm") is not True:
        return jsonify({
            "ok": False, "kind": "confirmation_required",
            "message": "Resetting the paper account needs an explicit confirmation.",
            "hint": 'POST {"confirm": true}. This permanently deletes the virtual '
                    "portfolio and the paper trade history on this machine."}), 400

    account = get_store().reset_paper_account()
    totals = mark_to_market(account, {})
    return jsonify({"ok": True, "disclaimer": PAPER_DISCLAIMER,
                    "account": _paper_summary(account, totals),
                    "reset": True})


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
@bp.app_errorhandler(ValueError)
def _bad_request(exc: ValueError):
    """A rejected argument, wherever it was raised."""
    return jsonify({"ok": False, "kind": "bad_request", "message": str(exc)}), 400


@bp.app_errorhandler(StateError)
def _state_failure(exc: StateError):
    """
    A state-store failure raised anywhere in these endpoints.

    Registered as a handler rather than wrapped in try/except at each call site,
    because the reads that can fail sit at the TOP of each endpoint - before
    any of the per-symbol error handling. Wrapping them individually would work
    right up until someone adds an endpoint and forgets.

    The distinction that matters to the interface: a full list is a 409, a
    rejected entry is a 400, and a corrupt file is a genuine 500 with the path of
    the quarantined copy. The UI can therefore say "remove a symbol first" rather
    than "something broke".
    """
    return _state_error_response(exc)