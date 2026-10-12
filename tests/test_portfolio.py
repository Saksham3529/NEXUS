"""
Verify the watchlist and portfolio store, and the endpoints that expose it.

NO NETWORK, NO WRITES TO THE REAL storage/ DIRECTORY
----------------------------------------------------
Every test uses a temporary directory and the fake provider, so nothing here can
disturb the user's actual watchlist or portfolio.

THE TWO BEHAVIOURS THAT MATTER MOST
------------------------------------
1. A corrupt state file is MOVED ASIDE, not treated as an empty list.

   A watchlist that silently resets looks like the user cleared it. Positions
   that silently reset look like their holdings were deleted. Renaming the file
   preserves the evidence, and the error says where it went.

2. P/L is null when the price is unknown - never zero.

   Zero renders exactly like a break-even position, on the one page whose entire
   job is to say whether you are up or down. A missing price must be visibly
   missing, and must be excluded from the total with the count stated.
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
import json  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

import pandas as pd  # noqa: E402

from analysis import horizons as hz  # noqa: E402
from data.errors import DataUnavailable, NetworkUnavailable  # noqa: E402
from data.models import Fundamentals, IndexSnapshot, MarketContext, Metric, Quote  # noqa: E402
from data.provider import Capabilities  # noqa: E402
from store import (  # noqa: E402
    MAX_POSITIONS,
    MAX_WATCHLIST,
    SCHEMA_VERSION,
    Position,
    StateError,
    StateStore,
    WatchItem,
)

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


def _raises(fn, exc_type) -> bool:
    try:
        fn()
        return False
    except exc_type:
        return True


@contextlib.contextmanager
def temp_store():
    path = tempfile.mkdtemp(prefix="nexus_state_")
    try:
        yield StateStore(directory=path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


# ===========================================================================
section("Watchlist records")
# ===========================================================================

with temp_store() as store:
    check("an empty store lists nothing", store.list_watchlist() == [])

    items = store.add_to_watchlist(WatchItem(symbol="reliance", horizon="swing"))
    check("a symbol is added", len(items) == 1 and items[0].symbol == "RELIANCE",
          str([i.symbol for i in items]))
    check("the symbol is canonicalised to upper case", items[0].symbol == "RELIANCE")
    check("the exchange defaults to NSE", items[0].exchange == "NSE")
    check("the default horizon is swing", items[0].horizon == "swing")

    store.add_to_watchlist(WatchItem(symbol="TCS", exchange="BSE", horizon="intraday"))
    check("a second symbol is added", len(store.list_watchlist()) == 2)
    check("BSE is preserved", store.list_watchlist()[1].exchange == "BSE")

    # Re-adding updates rather than duplicating.
    store.add_to_watchlist(WatchItem(symbol="RELIANCE", horizon="long_term"))
    current = store.list_watchlist()
    check("re-adding updates instead of duplicating", len(current) == 2, f"{len(current)} entries")
    check("...and updates the horizon",
          next(i for i in current if i.symbol == "RELIANCE").horizon == "long_term")

    removed = store.remove_from_watchlist("RELIANCE")
    check("a symbol is removed", len(removed) == 1 and removed[0].symbol == "TCS")

    try:
        store.remove_from_watchlist("NOTHERE")
        check("removing an absent symbol is an error", False, "no error")
    except StateError as exc:
        check("removing an absent symbol is an error", True, exc.message)

    # An index is a valid watchlist entry.
    store.add_to_watchlist(WatchItem(symbol="NIFTY"))
    check("an index can be tracked", any(i.symbol == "NIFTY 50" for i in store.list_watchlist()),
          str([i.symbol for i in store.list_watchlist()]))

    # Constructing a record directly must validate too - the API builds these
    # without going through from_dict, and validating only there would let a
    # malformed symbol straight into storage.
    check("a malformed symbol is rejected at construction",
          _raises(lambda: WatchItem(symbol="NOT A TICKER!"), Exception))
    check("an empty symbol is rejected at construction",
          _raises(lambda: WatchItem(symbol=""), Exception))
    check("construction canonicalises to upper case",
          WatchItem(symbol="  tcs  ").symbol == "TCS", WatchItem(symbol="  tcs  ").symbol)


# ===========================================================================
section("Watchlist limits")
# ===========================================================================

with temp_store() as store:
    for index in range(MAX_WATCHLIST):
        store.add_to_watchlist(WatchItem(symbol=f"SYM{index}"))
    check(f"the watchlist fills to its limit of {MAX_WATCHLIST}", len(store.list_watchlist()) == MAX_WATCHLIST)

    limit_message = ""
    try:
        store.add_to_watchlist(WatchItem(symbol="ONETOO"))
        check("adding beyond the limit is refused", False, "no error")
    except StateError as exc:
        limit_message = exc.message
        check("adding beyond the limit is refused", True, exc.message)
    check("the limit refusal explains the reason", "watchlist" in limit_message.lower(), limit_message)
    # Updating an existing symbol at the limit must still work.
    store.add_to_watchlist(WatchItem(symbol="SYM0", horizon="swing"))
    check("updating an existing entry still works at the limit", len(store.list_watchlist()) == MAX_WATCHLIST)


# ===========================================================================
section("Positions and the weighted average")
# ===========================================================================

with temp_store() as store:
    check("an empty portfolio lists nothing", store.list_positions() == [])

    store.upsert_position(Position(symbol="RELIANCE", quantity=10, average_price=1000.0))
    positions = store.list_positions()
    check("a position is recorded", len(positions) == 1)
    check("the cost basis is quantity x average",
          positions[0].cost_basis == 10000.0, str(positions[0].cost_basis))

    # Buying more must not overwrite the basis - that would silently change what
    # the P/L is measured against.
    store.upsert_position(Position(symbol="RELIANCE", quantity=10, average_price=1200.0))
    merged = store.list_positions()[0]
    check("adding to a position does not create a duplicate", len(store.list_positions()) == 1)
    check("the quantity adds", merged.quantity == 20, str(merged.quantity))
    check("the average price is weighted, not overwritten",
          merged.average_price == 1100.0, str(merged.average_price))
    check("the merged cost basis is right", merged.cost_basis == 22000.0, str(merged.cost_basis))

    removed = store.remove_position("RELIANCE")
    check("a position is removed", removed == [])


# ===========================================================================
section("Position validation - bad input is rejected, not coerced")
# ===========================================================================

bad_positions = [
    ("a zero quantity", dict(symbol="RELIANCE", quantity=0, average_price=100)),
    ("a negative quantity", dict(symbol="RELIANCE", quantity=-5, average_price=100)),
    ("a zero average price", dict(symbol="RELIANCE", quantity=5, average_price=0)),
    ("a negative average price", dict(symbol="RELIANCE", quantity=5, average_price=-1)),
    ("a non-numeric quantity", dict(symbol="RELIANCE", quantity="many", average_price=100)),
    ("a missing quantity", dict(symbol="RELIANCE", average_price=100)),
    ("a NaN quantity", dict(symbol="RELIANCE", quantity=float("nan"), average_price=100)),
    ("an infinite average price", dict(symbol="RELIANCE", quantity=1, average_price=float("inf"))),
    ("a missing symbol", dict(quantity=1, average_price=100)),
    ("a boolean quantity", dict(symbol="RELIANCE", quantity=True, average_price=100)),
]
for label, kwargs in bad_positions:
    try:
        Position(**kwargs)
        check(f"{label} is rejected", False, "no error")
    except (StateError, Exception) as exc:
        check(f"{label} is rejected", True, type(exc).__name__)

with temp_store() as store:
    try:
        store.upsert_position(Position(symbol="RELIANCE", quantity=1, average_price=1.0))
        store.upsert_position(Position(symbol="RELIANCE", quantity=1, average_price=-1))
        check("a bad merge cannot corrupt an existing position", False, "no error")
    except StateError:
        check("a bad merge cannot corrupt an existing position", True)
    check("the existing position is untouched", store.list_positions()[0].quantity == 1)


# ===========================================================================
section("Persistence across restarts")
# ===========================================================================

with tempfile.TemporaryDirectory() as tmp:
    first = StateStore(directory=tmp)
    first.add_to_watchlist(WatchItem(symbol="RELIANCE", horizon="intraday"))
    first.upsert_position(Position(symbol="TCS", quantity=5, average_price=2000.0))

    # A brand new instance - as after a restart.
    second = StateStore(directory=tmp)
    check("the watchlist survives a restart", len(second.list_watchlist()) == 1)
    check("its horizon survives", second.list_watchlist()[0].horizon == "intraday")
    check("the portfolio survives a restart", len(second.list_positions()) == 1)
    check("its cost basis survives", second.list_positions()[0].cost_basis == 10000.0)

    raw = json.loads((Path(tmp) / "watchlist.json").read_text(encoding="utf-8"))
    check("the file records its schema version", raw["version"] == SCHEMA_VERSION)
    check("the file is human-readable", "\n" in (Path(tmp) / "watchlist.json").read_text(encoding="utf-8"))


# ===========================================================================
section("A corrupt file is preserved, never silently emptied")
# ===========================================================================

corrupt_cases = [
    ("invalid JSON", "{ this is not json"),
    ("an empty items key", json.dumps({"version": SCHEMA_VERSION, "items": "not a list"})),
    ("a future schema version", json.dumps({"version": 99, "items": []})),
    ("a missing version", json.dumps({"items": []})),
    ("a non-object payload", "[1, 2, 3]"),
]
for label, content in corrupt_cases:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "watchlist.json"
        path.write_text(content, encoding="utf-8")
        store = StateStore(directory=tmp)

        message = ""
        backup = None
        try:
            store.list_watchlist()
            check(f"{label} raises rather than returning empty", False, "no error")
            continue
        except StateError as exc:
            message, backup = exc.message, exc.backup
            check(f"{label} raises rather than returning empty", True, message)

        check(f"{label} names the file", "watchlist.json" in message)
        check(f"{label} moved the file aside", backup is not None, str(backup))
        check(f"{label} left the original on disk for recovery",
              not path.exists() and Path(backup).exists(),
              f"{path.name} exists={path.exists()}")

        # And the store is usable again immediately, starting empty.
        check(f"{label} leaves the store usable",
              store.list_watchlist() == [])
        store.add_to_watchlist(WatchItem(symbol="RELIANCE"))
        check(f"{label} accepts new entries afterwards", len(store.list_watchlist()) == 1)


# One bad row invalidates the file rather than half-loading it.
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "portfolio.json"
    path.write_text(json.dumps({
        "version": SCHEMA_VERSION,
        "items": [
            {"symbol": "RELIANCE", "quantity": 10, "average_price": 1000},
            {"symbol": "TCS", "quantity": 0, "average_price": 2000},
        ],
    }), encoding="utf-8")

    store = StateStore(directory=tmp)
    try:
        positions = store.list_positions()
        check("one invalid row does not yield a partial portfolio", False,
              f"loaded {len(positions)} of 2")
    except StateError as exc:
        check("one invalid row does not yield a partial portfolio", True, exc.message)
        check("...and it says which entry is bad", "entry 2" in exc.message.lower(), exc.message)


# ===========================================================================
section("The endpoints")
# ===========================================================================

from data.symbols import describe_symbol  # noqa: E402
from web import api as web_api  # noqa: E402
from web.app import create_app  # noqa: E402


class FakeProvider:
    name = "fake"
    capabilities = Capabilities(quotes="yes", daily_history="yes",
                                intraday_history="yes", fundamentals="partial", indices="yes")

    def __init__(self):
        self.fail_symbols = set()
        self.price = 1100.0
        self.previous_close = 1000.0

    def get_quote(self, symbol, exchange="NSE"):
        described = describe_symbol(symbol, exchange)
        ticker = described["ticker"]
        if ticker in self.fail_symbols:
            raise DataUnavailable(f"No price is available for {ticker}.", symbol=ticker)
        return Quote(symbol=ticker, exchange=described["exchange"], price=self.price,
                     previous_close=self.previous_close, volume=1_000_000.0,
                     as_of="2026-10-04T10:00:00+00:00", market_state="CLOSED", source="fake")

    def get_history(self, symbol, exchange="NSE", interval="1d", period=None,
                    start=None, end=None):
        idx = pd.date_range("2024-01-01", periods=300, freq="B")
        return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                             "close": 100.0, "volume": 1e6}, index=idx)

    def get_fundamentals(self, symbol, exchange="NSE"):
        return Fundamentals(symbol=symbol, exchange=exchange, revenue=Metric.of(1.0),
                           revenue_growth_pct=Metric.of(5.0), profit_growth_pct=Metric.of(5.0),
                           net_margin_pct=Metric.of(10.0), operating_margin_pct=Metric.of(15.0),
                           roe_pct=Metric.of(20.0), debt_to_equity=Metric.of(0.3),
                           operating_cash_flow=Metric.of(50.0), pe_ratio=Metric.of(20.0),
                           pb_ratio=Metric.of(3.0), eps=Metric.of(5.0), net_profit=Metric.of(100.0),
                           free_cash_flow=Metric.of(20.0), total_debt=Metric.of(100.0),
                           dividend_yield_pct=Metric.of(1.0))

    def get_market_context(self, symbols=None):
        return MarketContext(indices={"NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bullish")})


with tempfile.TemporaryDirectory() as tmp:
    store = StateStore(directory=tmp)
    fake = FakeProvider()
    web_api._provider = lambda: fake

    # Point the endpoint at the temporary store rather than the real storage/.
    original_store = web_api.get_store
    web_api.get_store = lambda: store

    app = create_app(ui_dir=Path(tmp) / "no-ui")
    app.config.update(TESTING=True)
    client = app.test_client()

    try:
        # -- watchlist -------------------------------------------------
        section("Watchlist endpoint")
        body = client.get("/api/watchlist").get_json()
        check("an empty watchlist returns 200", body["ok"] and body["items"] == [])
        check("the limit is advertised", body["limit"] == MAX_WATCHLIST)

        response = client.post("/api/watchlist", json={"symbol": "RELIANCE", "horizon": "swing"})
        check("adding returns 201", response.status_code == 201, str(response.status_code))
        client.post("/api/watchlist", json={"symbol": "TCS", "horizon": "intraday"})

        body = client.get("/api/watchlist").get_json()
        check("both symbols come back", len(body["items"]) == 2)
        check("each carries a price", all(i["price"] == 1100.0 for i in body["items"]))
        check("each carries its change", all(i["change_pct"] == 10.0 for i in body["items"]),
              str([i["change_pct"] for i in body["items"]]))
        check("each carries its horizon", {i["horizon"] for i in body["items"]} == {"swing", "intraday"})

        # ONE dead symbol must not blank the page.
        fake.fail_symbols = {"TCS"}
        body = client.get("/api/watchlist").get_json()
        check("one dead symbol does not blank the watchlist", len(body["items"]) == 2)
        failed = [i for i in body["items"] if i["symbol"] == "TCS"][0]
        check("the dead symbol has a null price, not zero", failed["price"] is None,
              str(failed["price"]))
        check("the dead symbol carries the reason", bool(failed["error"]))
        check("the error is recorded per symbol", "TCS" in body["errors"])
        healthy = [i for i in body["items"] if i["symbol"] == "RELIANCE"][0]
        check("the healthy symbol still has its price", healthy["price"] == 1100.0)
        fake.fail_symbols = set()

        check("a missing symbol is a 400",
              client.post("/api/watchlist", json={}).status_code == 400)
        check("a bad quantity is a 400",
              client.post("/api/portfolio", json={"symbol": "TCS", "quantity": -1,
                                                  "average_price": 100}).status_code == 400)
        check("removing an absent symbol is a 400",
              client.delete("/api/watchlist?symbol=NOTHERE").status_code == 400)
        check("removing without a symbol is a 400",
              client.delete("/api/watchlist").status_code == 400)

        response = client.delete("/api/watchlist?symbol=RELIANCE")
        check("removing returns 200", response.status_code == 200)
        check("the symbol is gone", len(client.get("/api/watchlist").get_json()["items"]) == 1)

        # -- portfolio -------------------------------------------------
        section("Portfolio endpoint")
        body = client.get("/api/portfolio").get_json()
        check("an empty portfolio returns 200", body["ok"] and body["items"] == [])
        check("empty totals are null, not zero", body["totals"]["pnl"] is None,
              str(body["totals"]))
        check("the broker disclaimer is present", "does not connect to a broker" in body["note"])

        client.post("/api/portfolio", json={"symbol": "RELIANCE", "quantity": 10,
                                            "average_price": 1000.0, "timeframe": "swing"})
        body = client.get("/api/portfolio").get_json()
        position = body["items"][0]
        check("a position is valued at the fetched price", position["price"] == 1100.0)
        check("market value is quantity x price", position["market_value"] == 11000.0)
        check("P/L is value minus cost", position["pnl"] == 1000.0, str(position["pnl"]))
        check("P/L % is relative to cost", abs(position["pnl_pct"] - 10.0) < 1e-9,
              str(position["pnl_pct"]))
        check("totals agree", abs(body["totals"]["pnl"] - 1000.0) < 1e-9)
        check("one position is priced", body["totals"]["priced_positions"] == 1)

        # THE key case: no price means no P/L, and it must not become zero.
        fake.fail_symbols = {"RELIANCE"}
        body = client.get("/api/portfolio").get_json()
        unpriced = body["items"][0]
        check("an unpriceable position reports a null price", unpriced["price"] is None)
        check("...and a null P/L, NOT zero", unpriced["pnl"] is None, str(unpriced["pnl"]))
        check("...and a null P/L %, NOT zero", unpriced["pnl_pct"] is None, str(unpriced["pnl_pct"]))
        check("...and null market value", unpriced["market_value"] is None)
        check("...and it carries the reason", bool(unpriced["error"]))

        # Two positions, one priced: the total covers one and says so.
        client.post("/api/portfolio", json={"symbol": "TCS", "quantity": 5,
                                            "average_price": 3000.0})
        fake.fail_symbols = {"RELIANCE"}
        body = client.get("/api/portfolio").get_json()
        check("with one of two priced, the total covers only one",
              body["totals"]["priced_positions"] == 1)
        check("...and the unpriced count is stated",
              body["totals"]["unpriced_positions"] == 1, str(body["totals"]))
        check("...and the total excludes it rather than counting it at zero",
              abs(body["totals"]["pnl"] - (1100.0 * 5 - 3000.0 * 5)) < 1e-9,
              str(body["totals"]["pnl"]))

        # Every position unpriceable: no misleading total at all.
        fake.fail_symbols = {"RELIANCE", "TCS"}
        body = client.get("/api/portfolio").get_json()
        check("with nothing priced there is no total, not a zero total",
              body["totals"]["pnl"] is None and body["totals"]["market_value"] is None,
              str(body["totals"]))
        check("...and both are counted as unpriced", body["totals"]["unpriced_positions"] == 2)
        fake.fail_symbols = set()

        check("removing an absent position is a 400",
              client.delete("/api/portfolio?symbol=NOTHERE").status_code == 400)
        check("removing a real position works",
              client.delete("/api/portfolio?symbol=RELIANCE").status_code == 200)

        # -- full list is a 409, not a 500 --------------------------------
        section("A full list is a conflict, not a server error")
        # Earlier assertions left entries behind, and the limit is absolute -
        # so clear the file rather than assuming it starts empty.
        for item in list(store.list_watchlist()):
            store.remove_from_watchlist(item.symbol, item.exchange)
        for index in range(MAX_WATCHLIST):
            store.add_to_watchlist(WatchItem(symbol=f"S{index}"))
        response = client.post("/api/watchlist", json={"symbol": "OVERFLOW"})
        check("adding past the limit is a 409", response.status_code == 409,
              str(response.status_code))
        check("...with a 'full' kind", response.get_json()["kind"] == "full")

    finally:
        web_api.get_store = original_store


# ===========================================================================
section("A corrupt file surfaces as a 500 that says where the file went")
# ===========================================================================

with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "portfolio.json").write_text("{ broken", encoding="utf-8")
    corrupt_store = StateStore(directory=tmp)
    web_api._provider = lambda: FakeProvider()
    original_store = web_api.get_store
    web_api.get_store = lambda: corrupt_store
    try:
        app = create_app(ui_dir=Path(tmp) / "no-ui")
        client = app.test_client()
        response = client.get("/api/portfolio")
        body = response.get_json()
        check("a corrupt portfolio file is a 500", response.status_code == 500,
              str(response.status_code))
        check("...typed as state_corrupt", body["kind"] == "state_corrupt")
        check("...and it says where the file was moved", bool(body.get("backup")),
              str(body.get("backup")))
        check("...and the original is not silently deleted",
              Path(body["backup"]).exists() if body.get("backup") else False)
    finally:
        web_api.get_store = original_store


# ===========================================================================
section("No broker integration exists anywhere")
# ===========================================================================

banned = ("kite", "upstox", "zerodha", "groww", "dhan", "angle broking",
          "place_order", "place_order(", "buy(", "sell(", "order_id")
sources = " ".join(
    p.read_text(encoding="utf-8", errors="ignore")
    for p in list(Path(_ROOT).rglob("*.py")) + list((Path(_ROOT) / "ui").rglob("*.js"))
    if ".venv" not in str(p) and "__pycache__" not in str(p)
    and ("store" in str(p) or "web" in str(p) or "views" in str(p))
).lower()
for phrase in banned:
    check(f"no '{phrase}' anywhere in the state or web layer", phrase not in sources)

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)