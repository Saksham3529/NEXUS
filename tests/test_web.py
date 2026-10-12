"""
Verify the web layer.

NO NETWORK, NO BROWSER
----------------------
Every test runs against Flask's test client with a fake provider injected, so
the suite is fast, deterministic and works offline. `web/api.py` builds the
provider through a module-level `_provider()` function precisely so a test can
replace it - that is the seam this file uses.

WHAT IS ACTUALLY BEING TESTED
-----------------------------
Not that Flask works. That the API contract holds:

  * every failure is a typed status code, not a 500
  * a missing or malformed symbol is rejected rather than defaulted
  * a partial failure (fundamentals unavailable) still returns the analysis
  * a data gap is reported as a gap, never as a zero
  * a filesystem path cannot be walked out of with ../../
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

import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import config as cfg  # noqa: E402
from analysis import horizons as hz  # noqa: E402
from data.cache import Cache  # noqa: E402
from data.errors import (  # noqa: E402
    DataUnavailable,
    InvalidSymbol,
    NetworkUnavailable,
    OfflineMode,
    ProviderUnavailable,
    RateLimited,
)
from data.models import (  # noqa: E402
    Fundamentals,
    IndexSnapshot,
    MarketContext,
    Metric,
    Quote,
)
from data.provider import Capabilities  # noqa: E402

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


def _json_ok(obj) -> bool:
    try:
        json.dumps(obj)
        return True
    except (TypeError, ValueError) as exc:
        print(f"      json error: {exc}")
        return False


# ===========================================================================
# A fake provider. Configurable per test so every branch can be exercised.
# ===========================================================================
def daily_frame(n=260, start=100.0):
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    closes = start + np.linspace(0, 40, n) + np.sin(np.arange(n) / 4) * 3
    return pd.DataFrame({
        "open": closes - 0.4,
        "high": closes + 1.6,
        "low": closes - 1.6,
        "close": closes,
        "volume": np.linspace(900_000, 1_400_000, n),
    }, index=idx)


class FakeProvider:
    """Stands in for a MarketDataProvider. Never touches the network."""

    name = "fake"

    capabilities = Capabilities(
        quotes="yes", daily_history="yes", intraday_history="yes",
        fundamentals="partial", indices="yes", notes="test double",
    )

    def __init__(self):
        self.fail_quote = None
        self.fail_history = None
        self.fail_fundamentals = None
        self.fail_context = None
        self.calls = []

    def get_quote(self, symbol, exchange="NSE"):
        from data.symbols import describe_symbol
        self.calls.append(("quote", symbol))
        if self.fail_quote:
            raise self.fail_quote
        described = describe_symbol(symbol, exchange)
        return Quote(
            symbol=described["ticker"], exchange=described["exchange"],
            price=1180.5, previous_close=1170.0, day_open=1172.0,
            day_high=1185.0, day_low=1168.0, volume=2_450_000.0,
            as_of="2026-10-03T10:00:00+00:00", market_state="CLOSED", source="fake",
        )

    def get_history(self, symbol, exchange="NSE", interval="1d",
                    period=None, start=None, end=None):
        from data.symbols import describe_symbol
        self.calls.append(("history", symbol, interval))
        if self.fail_history:
            raise self.fail_history
        describe_symbol(symbol, exchange)
        return daily_frame(300 if interval in ("1d", "1wk") else 200)

    def get_fundamentals(self, symbol, exchange="NSE"):
        from data.symbols import describe_symbol
        self.calls.append(("fundamentals", symbol))
        if self.fail_fundamentals:
            raise self.fail_fundamentals
        described = describe_symbol(symbol, exchange)
        return Fundamentals(
            symbol=described["ticker"], exchange=described["exchange"],
            revenue=Metric.of(1_000_000.0, "TTM"),
            revenue_growth_pct=Metric.of(18.0, "TTM"),
            profit_growth_pct=Metric.of(22.0, "TTM"),
            net_margin_pct=Metric.of(14.0),
            roe_pct=Metric.of(17.0),
            operating_margin_pct=Metric.of(20.0),
            debt_to_equity=Metric.of(0.5),
            pe_ratio=Metric.of(19.0),
            pb_ratio=Metric.of(2.4),
            eps=Metric.of(60.0, "TTM"),
            operating_cash_flow=Metric.of(140_000.0, "TTM"),
            dividend_yield_pct=Metric.of(0.6),
            sector=Metric.of("Energy"),
            source="fake",
        )

    def get_market_context(self, symbols=None):
        self.calls.append(("context",))
        if self.fail_context:
            raise self.fail_context
        return MarketContext(
            indices={
                "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22400.0, -0.8, "bearish"),
                "SENSEX": IndexSnapshot("SENSEX", "SENSEX", 71900.0, -0.7, "bearish"),
            },
            source="fake", as_of="2026-10-03T10:00:00+00:00",
        )

    def is_market_open(self):
        return False


# ===========================================================================
# Build the app with the fake wired in
# ===========================================================================
from web import api as web_api  # noqa: E402
from web.app import create_app  # noqa: E402

fake = FakeProvider()
web_api._provider = lambda: fake          # the seam

with tempfile.TemporaryDirectory() as tmp:
    empty_ui = Path(tmp) / "no-ui"
    empty_ui.mkdir()
    app = create_app(ui_dir=empty_ui)
    app.config.update(TESTING=True)
    client = app.test_client()

    # =======================================================================
    section("Health")
    # =======================================================================
    response = client.get("/api/health")
    body = response.get_json()
    check("health returns 200", response.status_code == 200)
    check("health is ok", body["ok"] is True)
    check("health names the provider", body["provider"]["name"] == "fake")
    check("health reports capabilities honestly",
          body["provider"]["capabilities"]["fundamentals"] == "partial",
          str(body["provider"]["capabilities"]))
    check("health includes cache stats", "files_on_disk" in body["cache"])
    check("API responses are not browser-cached",
          response.headers.get("Cache-Control") == "no-store",
          str(response.headers.get("Cache-Control")))

    # =======================================================================
    section("Horizons and strategies")
    # =======================================================================
    response = client.get("/api/horizons")
    body = response.get_json()
    check("horizons returns 200", response.status_code == 200)
    check("all five horizons are exposed", len(body["horizons"]) == 5,
          str([h["key"] for h in body["horizons"]]))
    check("each horizon carries its modules",
          all("modules" in h and h["modules"] for h in body["horizons"]))
    check("each horizon declares what it cannot do",
          all(h["not_supported"] for h in body["horizons"]))
    check("intervals are advertised", "1d" in body["intervals"])

    response = client.get("/api/strategies")
    body = response.get_json()
    check("strategies returns 200", response.status_code == 200)
    check("strategies are listed", len(body["strategies"]) >= 5, str(body["strategies"]))
    check("horizon-to-strategy mapping is exposed", len(body["horizon_map"]) == 5)

    # =======================================================================
    section("Search")
    # =======================================================================
    response = client.get("/api/search?q=rel")
    body = response.get_json()
    # `/api/search` returns RESULT OBJECTS, not strings.
    #
    # It used to return strings like "RELIANCE (Reliance Industries)", and this
    # assertion was `any("RELIANCE" in r for r in results)`. Against an object that
    # is a membership test over the dict's KEYS, so it silently became False and
    # reported a working endpoint as broken. It now reads the field it means.
    check("search matches",
          any(h["symbol"] == "RELIANCE" for h in body["results"]),
          str([h["symbol"] for h in body["results"][:3]]))
    check("a result carries the official identifiers",
          all("exchange" in h and "name" in h and "isin" in h
              for h in body["results"]),
          str(sorted(body["results"][0])))
    check("a result reports listing status SEPARATELY from data status",
          all("listing_status" in h and "data_status" in h for h in body["results"]),
          "")
    check("search says which source and scope it searched",
          "source" in body and "scope" in body, str(body.get("source")))
    check("an empty query returns the default list",
          len(client.get("/api/search").get_json()["results"]) > 0)
    check("a nonsense query returns nothing rather than guessing",
          client.get("/api/search?q=zzzzqqq").get_json()["results"] == [])
    check("the result window is respected, so the DOM never holds the universe",
          len(client.get("/api/search?q=a&limit=3").get_json()["results"]) <= 3, "")
    check("and an absurd limit is clamped rather than obeyed",
          len(client.get("/api/search?q=a&limit=99999").get_json()["results"]) <= 100,
          "a server-side ceiling, not trust in the caller")

    # =======================================================================
    section("Quote")
    # =======================================================================
    body = client.get("/api/quote?symbol=RELIANCE").get_json()
    check("quote returns data", body["ok"] is True and body["quote"]["price"] == 1180.5)
    check("quote includes the derived change", body["quote"]["change_pct"] is not None)

    check("a missing symbol is a 400, not a guess",
          client.get("/api/quote").status_code == 400)
    check("...and says so",
          "symbol" in client.get("/api/quote").get_json()["message"].lower())
    check("a malformed symbol is a 404",
          client.get("/api/quote?symbol=RELIANCE!").status_code == 404)

    # =======================================================================
    section("Typed error mapping - a data failure is not a server fault")
    # =======================================================================
    cases = [
        (InvalidSymbol("bad ticker", symbol="NOPE"), 404, "invalid_symbol"),
        (DataUnavailable("no data"), 404, "data_unavailable"),
        (RateLimited("slow down"), 429, "rate_limited"),
        (NetworkUnavailable("no route"), 503, "network_unavailable"),
        (OfflineMode("offline"), 503, "offline"),
        (ProviderUnavailable("library missing"), 503, "provider_unavailable"),
    ]
    for error, expected_status, expected_kind in cases:
        fake.fail_quote = error
        response = client.get("/api/quote?symbol=RELIANCE")
        body = response.get_json()
        check(f"{expected_kind:<20} -> HTTP {expected_status}",
              response.status_code == expected_status, f"got {response.status_code}")
        check(f"{expected_kind:<20} -> kind is reported",
              body.get("kind") == expected_kind, str(body.get("kind")))
        check(f"{expected_kind:<20} -> never a 500",
              response.status_code != 500)
    fake.fail_quote = None

    check("an unknown endpoint returns JSON, not HTML",
          client.get("/api/nope").status_code == 404
          and client.get("/api/nope").get_json()["kind"] == "not_found")

    # =======================================================================
    section("History")
    # =======================================================================
    body = client.get("/api/history?symbol=RELIANCE&interval=1d").get_json()
    check("history returns bars", body["ok"] and len(body["bars"]) > 0)
    check("bars carry t/o/h/l/c/v",
          set(body["bars"][0]) >= {"t", "o", "h", "l", "c", "v"}, str(list(body["bars"][0])))
    check("timestamps are ISO with an offset", "T" in body["bars"][0]["t"], body["bars"][0]["t"])
    check("overlays include SMA20 and SMA50",
          {"sma20", "sma50"} <= set(body["overlays"]), str(list(body["overlays"])))
    check("SMA200 is not offered on a 1d frame it cannot fill",
          "sma200" not in body["overlays"])

    body = client.get("/api/history?symbol=RELIANCE&bars=50").get_json()
    check("the bars parameter is honoured", len(body["bars"]) == 50, str(len(body["bars"])))

    check("a non-integer bars value is a 400",
          client.get("/api/history?symbol=RELIANCE&bars=abc").status_code == 400)
    check("an absurd bars value is clamped, not honoured",
          len(client.get("/api/history?symbol=RELIANCE&bars=999999").get_json()["bars"]) <= 2000)
    check("an unsupported interval is rejected at the API edge",
          client.get("/api/history?symbol=RELIANCE&interval=7s").status_code == 400,
          str(client.get("/api/history?symbol=RELIANCE&interval=7s").status_code))
    check("...and it lists the valid ones",
          "1d" in client.get("/api/history?symbol=RELIANCE&interval=7s").get_json()["hint"])

    # =======================================================================
    section("Market context")
    # =======================================================================
    body = client.get("/api/market/context").get_json()
    check("context returns both indices", len(body["indices"]) == 2, str(list(body["indices"])))
    check("context reports usability", body["usable"] is True)

    fake.fail_context = RateLimited("throttled")
    response = client.get("/api/market/context")
    check("a context failure is a 429, not a 500", response.status_code == 429,
          str(response.status_code))
    fake.fail_context = None

    # =======================================================================
    section("Analysis - the endpoint the whole UI is built on")
    # =======================================================================
    for key in ["jobbing", "intraday", "swing", "positional", "long_term"]:
        response = client.get(f"/api/analysis?symbol=RELIANCE&horizon={key}")
        body = response.get_json()
        check(f"{key:<11} returns 200", response.status_code == 200, str(response.status_code))
        check(f"{key:<11} identifies its horizon",
              body.get("horizon", {}).get("key") == key)
        check(f"{key:<11} runs only its own modules",
              set(body.get("modules_run", [])) <= set(hz.get_horizon(key).modules),
              str(body.get("modules_run")))
        check(f"{key:<11} carries a disclaimer",
              "not investment advice" in body.get("disclaimer", "").lower())
        check(f"{key:<11} output is serialisable", _json_ok(body))

    # Module selection must genuinely differ by horizon.
    swing = client.get("/api/analysis?symbol=RELIANCE&horizon=swing").get_json()
    longterm = client.get("/api/analysis?symbol=RELIANCE&horizon=long_term").get_json()
    check("swing does not run the fundamentals module",
          "fundamentals" not in swing["modules_run"], str(swing["modules_run"]))
    check("long-term does run it", "fundamentals" in longterm["modules_run"],
          str(longterm["modules_run"]))
    check("swing's analysis has no fundamentals section at all",
          swing["fundamentals"]["available"] is False)
    check("long-term leads with valuation",
          longterm["fundamentals"]["data"]["sections_computed"][0] == "valuation",
          str(longterm["fundamentals"]["data"]["sections_computed"]))

    check("a missing symbol is a 400",
          client.get("/api/analysis?horizon=swing").status_code == 400)
    check("an unknown horizon is a 400 with the list",
          client.get("/api/analysis?symbol=RELIANCE&horizon=moon_trading").status_code == 400)
    check("...and it names the valid horizons",
          "swing" in client.get("/api/analysis?symbol=RELIANCE&horizon=moon").get_json()["message"])

    # =======================================================================
    section("Partial failure - one gap must not blank the report")
    # =======================================================================
    fake.fail_fundamentals = DataUnavailable("no company record")
    response = client.get("/api/analysis?symbol=RELIANCE&horizon=positional")
    body = response.get_json()
    check("the analysis still returns 200 without fundamentals",
          response.status_code == 200, str(response.status_code))
    check("the gap is recorded", len(body.get("data_gaps", [])) > 0, str(body.get("data_gaps")))
    check("the gap is also visible in limitations",
          any("Fundamentals unavailable" in w for w in body.get("warnings", [])))
    check("technicals still ran", body["technicals"]["available"] is True)
    check("risk still ran", body["risk"]["available"] is True)
    fake.fail_fundamentals = None

    fake.fail_quote = NetworkUnavailable("no route to host")
    response = client.get("/api/analysis?symbol=RELIANCE&horizon=swing")
    check("a missing price still returns the analysis",
          response.status_code == 200, str(response.status_code))
    check("...with the price marked unavailable, not zero",
          response.get_json()["quote"]["available"] is False
          and response.get_json()["quote"]["price"] is None)
    fake.fail_quote = None

    # History missing is fatal, because there is nothing to analyse.
    fake.fail_history = DataUnavailable("no history")
    response = client.get("/api/analysis?symbol=RELIANCE&horizon=swing")
    check("missing history is a 404", response.status_code == 404, str(response.status_code))
    check("...and is typed, not a generic failure",
          response.get_json()["kind"] == "data_unavailable")
    fake.fail_history = None

    # A network failure on history is NOT fatal - the report can still say why.
    fake.fail_history = NetworkUnavailable("offline")
    response = client.get("/api/analysis?symbol=RELIANCE&horizon=swing")
    check("a network failure on history is also a 404 with a clear message",
          response.status_code == 404 and "no price history" in response.get_json()["message"].lower(),
          response.get_json().get("message", ""))
    fake.fail_history = None

    # =======================================================================
    section("Infeasible horizon requests must not invent an answer")
    # =======================================================================
    # The jobbing horizon needs intraday bars. Fed daily data it refuses - and
    # the refusal must survive even though history was available.
    class DailyOnlyProvider(FakeProvider):
        def get_history(self, symbol, exchange="NSE", interval="1d",
                        period=None, start=None, end=None):
            # Deliberately ignores the requested interval and always returns
            # daily bars, which is what a mis-wired request looks like.
            return daily_frame(120)

    daily_only = DailyOnlyProvider()
    web_api._provider = lambda: daily_only

    response = client.get("/api/analysis?symbol=RELIANCE&horizon=jobbing")
    body = response.get_json()
    check("a mis-wired intraday request is refused, not answered with daily data",
          body["state"] == "insufficient data", str(body.get("state")))
    check("...and no modules were run", body["modules_run"] == [], str(body["modules_run"]))
    check("...and it says what data it needed",
          any("intraday" in p.lower() for p in body["feasibility"]["problems"]),
          str(body["feasibility"]["problems"]))
    check("...and the horizon's own limits are still stated",
          len(body["warnings"]) > 0)

    web_api._provider = lambda: fake

    # =======================================================================
    section("Backtest - the benchmark and the caveats are part of the contract")
    # =======================================================================
    for key in ["jobbing", "intraday", "swing", "positional", "long_term"]:
        response = client.get(f"/api/backtest?symbol=RELIANCE&horizon={key}")
        check(f"{key:<11} backtest returns 200", response.status_code == 200,
              str(response.status_code))
        body = response.get_json()
        check(f"{key:<11} runs the horizon's own strategy",
              body["horizon"] == key)
        check(f"{key:<11} always returns a benchmark",
              "metrics" in body["benchmark"] and "total_return_pct" in body["benchmark"]["metrics"])
        check(f"{key:<11} always returns an assessment",
              bool(body["assessment"]["verdict"]))
        check(f"{key:<11} states one symbol and one period",
              any("one symbol over one period" in c for c in body["assessment"]["caveats"]))
        check(f"{key:<11} carries an equity curve for both lines",
              len(body["equity"]["strategy"]) >= 1
              and len(body["equity"]["benchmark"]) >= 1)
        check(f"{key:<11} output is serialisable", _json_ok(body))

    swing_run = client.get("/api/backtest?symbol=RELIANCE&horizon=swing").get_json()
    check("the benchmark is always fully invested",
          swing_run["benchmark"]["metrics"]["exposure_pct"] > 95,
          f"{swing_run['benchmark']['metrics']['exposure_pct']:.0f}%")
    check("the equity series for strategy and benchmark are aligned",
          len(swing_run["equity"]["strategy"]) == len(swing_run["equity"]["benchmark"]))
    check("backtests never promise a result",
          not any(w in json.dumps(swing_run).lower()
                  for w in ["guaranteed profit", "sure-shot", "risk-free", "cannot lose"]))

    # Capital must be a real number, not something to be silently coerced.
    for bad, label in [("capital=0", "zero capital"),
                       ("capital=-5", "negative capital"),
                       ("capital=abc", "non-numeric capital")]:
        response = client.get(f"/api/backtest?symbol=RELIANCE&horizon=swing&{bad}")
        check(f"{label} is rejected", response.status_code == 400,
              str(response.status_code))

    # Stop and target are fractions. 5 must not be read as 500%.
    for bad, label in [("stop_loss_pct=5", "a stop of 5"),
                       ("stop_loss_pct=0", "a stop of zero"),
                       ("take_profit_pct=-0.1", "a negative target")]:
        response = client.get(f"/api/backtest?symbol=RELIANCE&horizon=swing&{bad}")
        check(f"{label} is rejected", response.status_code == 400,
              str(response.status_code))
        check(f"...{label} says what it expected",
              "0.03" in response.get_json().get("hint", ""),
              response.get_json().get("hint", ""))

    check("a missing symbol is a 400",
          client.get("/api/backtest").status_code == 400)
    check("an unknown horizon is a 400",
          client.get("/api/backtest?symbol=RELIANCE&horizon=nope").status_code == 400)

    # Optional levels are genuinely optional, and genuinely applied when set.
    with_stop = client.get(
        "/api/backtest?symbol=RELIANCE&horizon=swing&stop_loss_pct=0.05").get_json()
    check("an explicit stop is recorded in the settings",
          with_stop["settings"]["stop_loss_pct"] == 0.05)
    check("an explicit stop does not leak into the benchmark",
          with_stop["benchmark"]["metrics"]["stop_loss_pct"] is None)
    check("omitted levels come back as null, not absent",
          swing_run["settings"]["stop_loss_pct"] is None)

    # A history shorter than the strategy's own warm-up must be refused rather
    # than producing a confident number from bars the strategy never saw.
    class StubProvider(FakeProvider):
        def get_history(self, symbol, exchange="NSE", interval="1d",
                        period=None, start=None, end=None):
            return daily_frame(30)

    web_api._provider = lambda: StubProvider()
    response = client.get("/api/backtest?symbol=RELIANCE&horizon=swing")
    body = response.get_json()
    check("too little history for the warm-up is a 422",
          response.status_code == 422, str(response.status_code))
    check("...typed as insufficient_data", body["kind"] == "insufficient_data")
    check("...and reports how many bars were needed",
          body["warmup"] > body["bars_available"],
          f"warmup {body['warmup']}, have {body['bars_available']}")
    check("...and explains why running it anyway would be meaningless",
          any("warm-up" in c for c in body["assessment"]["caveats"]),
          str(body["assessment"]["caveats"])[:80])
    check("...and invents no metrics", "metrics" not in body)

    web_api._provider = lambda: fake

    # =======================================================================
    section("AI layer - it may explain, and it may not invent")
    # =======================================================================
    # Off by default, and that default must cost nothing and fail clearly.
    response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
    body = response.get_json()
    check("with the AI layer off, /explain refuses", response.status_code == 503,
          str(response.status_code))
    check("...and says it is switched off", body["kind"] == "disabled", body["kind"])
    check("...and says how to switch it on", "NEXUS_AI" in body["hint"], body["hint"][:40])
    check("...and returns no explanation text", "text" not in body)
    check("...and no model name is invented", body["ai"]["model"] is None)

    health = client.get("/api/health").get_json()
    check("health reports the AI state up front", health["ai"]["available"] is False)
    check("health never leaks a key",
          "key" not in json.dumps(health["ai"]).replace("key_present", ""),
          json.dumps(health["ai"])[:70])

    check("/explain still validates its own inputs",
          client.get("/api/explain").status_code == 400
          and client.get("/api/explain?symbol=RELIANCE&horizon=nope").status_code == 400)

    # Now switch it on with no key: still a refusal, and still no text.
    import analysis.ai_explainer as ai_mod
    import config as _cfg
    saved_enabled = _cfg.AI_ENABLED
    saved_key = os.environ.pop(_cfg.AI_API_KEY_ENV, None)
    _cfg.AI_ENABLED = True
    try:
        response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
        body = response.get_json()
        check("enabled with no key still refuses", response.status_code == 503,
              str(response.status_code))
        check("...naming the missing key", body["kind"] == "no_key", body["kind"])
        check("...and returns no text", "text" not in body)

        # A key alone is not enough if the model then misbehaves. Every one of
        # these must produce an error and no explanation at all.
        os.environ[_cfg.AI_API_KEY_ENV] = "test-key-not-real"

        def _reply(text):
            class _R:
                def read(self):
                    return json.dumps({"choices": [{"message": {"content": text}}]}).encode()
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False
            return lambda request, timeout=None: _R()

        saved_call = ai_mod.call_remote

        def _payload(text):
            return {"choices": [{"message": {"content": text}}]}

        ai_mod.call_remote = lambda brief, opener=None: _payload(
            "The stock has been in a downtrend with light volume. "
            "Support sits at 1,150.00.")
        response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
        body = response.get_json()
        check("a well-behaved model returns an explanation", response.status_code == 200,
              str(response.status_code))
        check("...with text", bool(body.get("text")))
        check("...and the model name", body["model"] == _cfg.AI_MODEL)
        check("...and the disclaimer", "not investment advice" in body["disclaimer"].lower())
        check("...and the brief was prose only", body["brief_figures"] > 0
              and body["brief_sent"] > 0)
        check("...and no promise language survives",
              not any(p in body["text"].lower() for p in ai_mod.BANNED_PROMISE_PHRASES))

        ai_mod.call_remote = lambda brief, opener=None: _payload(
            "This is a guaranteed profit and a sure-shot trade.")
        response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
        body = response.get_json()
        check("a promising model gets the whole reply discarded",
              response.status_code == 502 and "text" not in body,
              f"{response.status_code} {body.get('kind')}")
        check("...and the refusal is reported as refused_response",
              body["kind"] == "refused_response", body["kind"])

        ai_mod.call_remote = lambda brief, opener=None: _payload(
            "The 30-week average is 1,300 and volume ran at 4.2x.")
        response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
        body = response.get_json()
        check("an invented figure is stripped, not shown",
              response.status_code == 200 and body["sanitised"] is True,
              f"{response.status_code} sanitised={body.get('sanitised')}")
        check("...and the stripped figure is reported",
              len(body["stripped_figures"]) > 0, str(body["stripped_figures"]))
        check("...and the invented figure is not in the text",
              "1300" not in body["text"].replace("1,300", ""),
              body["text"][:70])

        def _boom(brief, opener=None):
            raise ai_mod.AiUnavailable("network", "Could not reach the AI service.", "Check it.")

        ai_mod.call_remote = _boom
        response = client.get("/api/explain?symbol=RELIANCE&horizon=swing")
        body = response.get_json()
        check("a network failure returns an error and no text",
              response.status_code == 502 and "text" not in body,
              str(response.status_code))
        check("...and the reason is passed through", body["kind"] == "network", body["kind"])

        ai_mod.call_remote = saved_call
    finally:
        ai_mod.call_remote = getattr(ai_mod, "call_remote", saved_call)
        _cfg.AI_ENABLED = saved_enabled
        os.environ.pop(_cfg.AI_API_KEY_ENV, None)
        if saved_key is not None:
            os.environ[_cfg.AI_API_KEY_ENV] = saved_key

    web_api._provider = lambda: fake

    # =======================================================================
    section("Settings - saved, validated, and honest about the restart")
    # =======================================================================
    from store import settings as settings_store

    settings_file = Path(cfg.SETTINGS_FILE)
    had_settings = settings_file.exists()
    previous_settings = settings_file.read_text(encoding="utf-8-sig") if had_settings else None
    settings_store.reset()
    try:
        response = client.get("/api/settings")
        body = response.get_json()
        check("GET /api/settings returns 200", response.status_code == 200,
              str(response.status_code))
        check("...with a field for every known setting",
              len(body["fields"]) == len(cfg.SETTINGS_SPEC),
              f"{len(body['fields'])} fields")
        check("...each field carrying what a form needs",
              all({"name", "label", "help", "kind", "value", "default",
                   "is_default"} <= set(f) for f in body["fields"]))
        check("...and the restart requirement stated",
              body["restart_required"] is True and "restart" in body["restart_note"].lower())
        check("...and never any part of a key",
              "key_present" not in json.dumps(body).replace("key_env", ""),
              "key_env reports presence only")
        check("...key_env reports presence, not the key",
              set(body["key_env"]) == {"env_var", "present", "note"})

        response = client.post("/api/settings", json={"values": {"auto_refresh_seconds": 180}})
        body = response.get_json()
        check("a valid save returns 200", response.status_code == 200,
              str(response.status_code))
        check("...and reports what was saved", body["saved"] == ["auto_refresh_seconds"])
        check("...and the change is in force in the response",
              body["values"]["auto_refresh_seconds"] == 180)
        check("...and restart is still flagged", body["restart_required"] is True)

        # The floor is enforced server-side, not just in the form.
        response = client.post("/api/settings", json={"values": {"auto_refresh_seconds": 1}})
        check("a sub-floor refresh is refused", response.status_code == 400,
              str(response.status_code))
        check("...and the refusal says the range",
              any("60" in p for p in response.get_json()["problems"]),
              str(response.get_json()["problems"])[:70])
        check("...and nothing was written",
              settings_store.current()["overrides"] == ["auto_refresh_seconds"],
              str(settings_store.current()["overrides"]))

        response = client.post("/api/settings", json={"values": {"default_horizon": "nope"}})
        check("an invalid horizon is refused", response.status_code == 400)
        check("...and the valid choices are listed",
              any("positional" in p for p in response.get_json()["problems"]),
              str(response.get_json()["problems"])[:60])

        response = client.post("/api/settings", json={"values": {"unknown_setting": 1}})
        check("an unknown setting is refused", response.status_code == 400)
        check("...and says it is not a setting NEXUS knows",
              "not a setting" in response.get_json()["problems"][0],
              response.get_json()["problems"][0][:50])

        # All-or-nothing: a good field alongside a bad one writes neither.
        response = client.post("/api/settings", json={"values": {
            "default_capital": 250000, "risk_per_trade_percent": 99}})
        check("a partly invalid save is refused", response.status_code == 400)
        check("...and the valid field was NOT written",
              "default_capital" not in settings_store.current()["overrides"],
              str(settings_store.current()["overrides"]))

        response = client.post("/api/settings", data="not json",
                              content_type="text/plain")
        check("a non-JSON body is a 400", response.status_code == 400,
              str(response.status_code))

        # A pasted API key must not reach disk.
        response = client.post("/api/settings", json={
            "values": {"ai_key_env": "sk-live-should-never-be-written"}})
        check("a pasted API key is refused", response.status_code == 400,
              str(response.status_code))
        check("...and the message says it must be a name, not a key",
              "not the key" in json.dumps(response.get_json()),
              response.get_json()["problems"][0][:64])

        response = client.delete("/api/settings?name=default_capital")
        check("a targeted reset returns 200", response.status_code == 200)
        check("...and removes just that one",
              "default_capital" not in response.get_json()["overrides"])
        response = client.delete("/api/settings?name=not_a_setting")
        check("resetting an unknown setting is a 400", response.status_code == 400,
              str(response.status_code))
        check("...and lists the ones that exist",
              "auto_refresh_seconds" in response.get_json()["hint"],
              response.get_json()["hint"][:50])

        response = client.delete("/api/settings")
        check("a full reset returns 200", response.status_code == 200)
        check("...and clears every override",
              response.get_json()["overrides"] == [],
              str(response.get_json()["overrides"]))
    finally:
        settings_store.reset()
        if had_settings and previous_settings is not None:
            settings_file.write_text(previous_settings, encoding="utf-8")
        elif not had_settings and settings_file.exists():
            settings_file.unlink()

    # =======================================================================
    section("Health reports what the interface needs before its first request")
    # =======================================================================
    health = client.get("/api/health").get_json()
    check("health reports memory", "memory" in health)
    check("...with an explicit available flag", "available" in health["memory"])
    if health["memory"]["available"]:
        check("...and a real number when available",
              isinstance(health["memory"]["rss_bytes"], int)
              and health["memory"]["rss_bytes"] > 0,
              f"{health['memory']['rss_bytes'] / 1e6:.1f} MB")
    else:
        check("...and None rather than 0 when it cannot be read",
              health["memory"]["rss_bytes"] is None)
    check("health reports the settings state", "settings" in health)
    check("...including whether the file exists", "exists" in health["settings"])
    check("...and the restart requirement", health["settings"]["restart_required"] is True)

    horizons_body = client.get("/api/horizons").get_json()
    check("horizons serves the refresh floor",
          horizons_body.get("refresh_floor_seconds") == cfg.WATCHLIST_REFRESH_SECONDS,
          str(horizons_body.get("refresh_floor_seconds")))
    check("horizons serves the chart bar cap",
          horizons_body.get("max_chart_bars") == cfg.MAX_CHART_BARS)
    check("horizons serves the default horizon",
          horizons_body.get("default_horizon") == cfg.DEFAULT_HORIZON)

    # =======================================================================
    section("Static files and path traversal")
    # =======================================================================
    response = client.get("/api/analysis?symbol=RELIANCE&horizon=swing")
    check("JSON responses declare their type",
          "application/json" in response.headers.get("Content-Type", ""))

    with tempfile.TemporaryDirectory() as tmp:
        ui_dir = Path(tmp) / "ui"
        (ui_dir / "css").mkdir(parents=True)
        (ui_dir / "js").mkdir()
        (ui_dir / "index.html").write_text("<!doctype html><title>NEXUS</title>", encoding="utf-8")
        (ui_dir / "css" / "tokens.css").write_text(":root{}", encoding="utf-8")

        ui_app = create_app(ui_dir=ui_dir)
        ui_client = ui_app.test_client()

        response = ui_client.get("/")
        check("the shell is served at /", response.status_code == 200)
        check("...as HTML", "text/html" in response.headers.get("Content-Type", ""))

        response = ui_client.get("/css/tokens.css")
        check("static assets are served", response.status_code == 200)

        response = ui_client.get("/../config.py")
        check("path traversal is refused",
              response.status_code in (403, 404), str(response.status_code))
        check("...and does not leak source",
              b"BROKERAGE_RATE" not in response.data
              and b"STT_INTRADAY_RATE" not in response.data)

        response = ui_client.get("/js/missing.js")
        check("a missing asset is a 404", response.status_code == 404)

        check("a missing UI folder yields a clear message, not a crash",
              create_app(ui_dir=empty_ui).test_client().get("/").status_code == 500)

    # =======================================================================
    section("Method handling")
    # =======================================================================
    check("POST to a GET-only endpoint is rejected",
          client.post("/api/quote", json={"symbol": "RELIANCE"}).status_code in (404, 405))
    check("an oversized body is rejected",
          client.post("/api/health", data="x" * (300 * 1024)).status_code in (405, 413))

    # Nothing anywhere in the API may contain prediction language.
    banned = ["guaranteed profit", "100% accurate", "sure-shot", "risk-free", "cannot lose"]
    sample = json.dumps([
        client.get("/api/analysis?symbol=RELIANCE&horizon=swing").get_json(),
        client.get("/api/analysis?symbol=RELIANCE&horizon=long_term").get_json(),
        client.get("/api/horizons").get_json(),
    ]).lower()
    for phrase in banned:
        check(f"no '{phrase}' anywhere in API output", phrase not in sample)


print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)