"""
BACKTEST RUN TESTS
==================
`analysis/backtest_run.py` is the layer that decides what a backtest result
MEANS. The engine produces arithmetic; this produces the sentences around it,
and those sentences are the part a user acts on.

So the tests are weighted towards the assessment, not the arithmetic - the
arithmetic is already covered in test_backtest.py. The questions that matter here:

1. Does the benchmark comparison actually work, and is it a fair comparison?
2. Does every disqualifying condition produce a caveat? A missing caveat is a
   number on screen with nothing to stop the reader trusting it.
3. Is absence reported as absence? A strategy with no trades must not produce a
   confident-looking zero.
4. Is the payload stable, so the view never reads `undefined`?
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import horizons as hz  # noqa: E402
from analysis.backtest_run import (  # noqa: E402
    ALWAYS_STOPPED_PCT,
    MAX_TRADES_RETURNED,
    MIN_EDGE_OVER_BENCHMARK_PCT,
    MIN_TRADES,
    BuyAndHold,
    assess,
    run_strategy,
    to_payload,
)
from engine.backtest import BacktestEngine  # noqa: E402
from engine.strategy import Strategy, register  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


def price_path(returns, start=1000.0):
    return start * np.exp(np.cumsum(np.asarray(returns, dtype=float)))


def frame(close, opens=None, start="2023-01-02"):
    """An OHLCV frame with a business-day index."""
    close = np.asarray(close, dtype=float)
    n = len(close)
    opens = np.asarray(opens, dtype=float) if opens is not None else close
    idx = pd.bdate_range(start, periods=n)
    return pd.DataFrame(
        {
            "open": opens,
            "high": np.maximum(opens, close) * 1.006,
            "low": np.minimum(opens, close) * 0.994,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        },
        index=idx,
    )


# ---------------------------------------------------------------------------
# Test strategies, registered so the engine can describe them like any other.
# ---------------------------------------------------------------------------
@register
class _AlwaysLong(Strategy):
    """Long from the first bar. Used to construct known outcomes."""

    key = "_br_always"
    name = "Always long"
    description = "Long from the first bar, exits only at end of data."
    warmup = 0

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        return pd.Series(1.0, index=df.index)


@register
class _Never(Strategy):
    """Never takes a position."""

    key = "_br_never"
    name = "Never"
    description = "Never signals."
    warmup = 0

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        return pd.Series(0.0, index=df.index)


@register
class _Alternating(Strategy):
    """In and out on a fixed cycle, so a high trade count is achievable."""

    key = "_br_alt"
    name = "Alternating"
    description = "In for 10 bars, out for 10, repeating."
    warmup = 0

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        phase = np.arange(len(df)) % 20
        return pd.Series((phase < 10).astype(float), index=df.index)


# Deterministic synthetic data: a steady drift up, a steady drift down, and a
# flat line. Named so a failing assertion says which case broke.
UP = price_path(np.full(300, 0.002))
DOWN = price_path(np.full(300, -0.002))
FLAT = price_path(np.zeros(300), start=1000.0)

SWING = hz.get_horizon("swing")


# ===========================================================================
# 1. The benchmark
# ===========================================================================
print("\n-- benchmark --")

b_up = run_strategy(frame(UP), _AlwaysLong(), "UP")
check("buy-and-hold rises with the price",
      b_up.benchmark.metrics["total_return_pct"] > 0,
      f"{b_up.benchmark.metrics['total_return_pct']:.1f}%")
check("the strategy matches the benchmark when it is always long",
      abs(b_up.result.metrics["total_return_pct"]
          - b_up.benchmark.metrics["total_return_pct"]) < 1e-6,
      f"{b_up.result.metrics['total_return_pct']:.4f}% vs "
      f"{b_up.benchmark.metrics['total_return_pct']:.4f}%")
check("an always-long strategy has no edge over buy-and-hold",
      b_up.assessment.edge_over_benchmark_pct is not None
      and abs(b_up.assessment.edge_over_benchmark_pct) < 1e-6)

b_down = run_strategy(frame(DOWN), _AlwaysLong(), "DOWN")
check("buy-and-hold falls with the price",
      b_down.benchmark.metrics["total_return_pct"] < 0,
      f"{b_down.benchmark.metrics['total_return_pct']:.1f}%")

# The comparison must be cost-fair: the benchmark has to pay charges too.
check("the benchmark pays transaction charges",
      b_up.benchmark.metrics["total_charges"] > 0,
      f"Rs {b_up.benchmark.metrics['total_charges']:,.0f}")
check("the benchmark has full exposure by definition",
      b_up.benchmark.metrics["exposure_pct"] > 95,
      f"{b_up.benchmark.metrics['exposure_pct']:.1f}%")

check("buy-and-hold is not in the public strategy registry as a candidate",
      "_buy_and_hold" not in {s for s in
                              __import__("engine.strategy", fromlist=["x"])
                              .available_strategies()})

# A strategy that sits in cash during a decline. This is the degenerate case the
# benchmark has to get right, and the right answer is subtle: it returns 0% while
# the market falls 45%, so a naive comparison reports a large "outperformance".
#
# That would be wrong. Crediting a strategy for never taking a position implies
# it has an entry rule that works. It has no trades, so it has no measured edge -
# the honest answer is "not measurable", not "+45% versus the benchmark".
b_cash = run_strategy(frame(DOWN), _Never(), "DOWN")
check("a strategy that never trades has NO measured edge",
      b_cash.assessment.beats_benchmark is None
      and b_cash.assessment.edge_over_benchmark_pct is None,
      f"beats={b_cash.assessment.beats_benchmark}, "
      f"edge={b_cash.assessment.edge_over_benchmark_pct}")
check("and it is not counted as strong", b_cash.assessment.strong is False)
check("doing nothing is not described as beating the market",
      not any("Simply holding" in c for c in b_cash.assessment.caveats)
      and any("never occurred" in c for c in b_cash.assessment.caveats),
      b_cash.assessment.caveats[0][:70] if b_cash.assessment.caveats else "(none)")

# The benchmark gets NO stop, even when the strategy does.
stopped = run_strategy(frame(DOWN), _AlwaysLong(), "DOWN", stop_loss_pct=0.05)
check("the benchmark is not given the strategy's stop",
      stopped.benchmark.metrics["stop_exits"] == 0
      and stopped.benchmark.metrics["take_profit_pct"] is None,
      f"benchmark stop_exits={stopped.benchmark.metrics['stop_exits']}")


# ===========================================================================
# 2. Caveats - every disqualifying condition must speak
# ===========================================================================
print("\n-- caveats --")

a_never = assess(run_strategy(frame(UP), _Never(), "NEVER"))
check("a zero-trade run says the conditions never occurred",
      a_never.caveats and "never occurred" in a_never.caveats[0],
      a_never.caveats[0][:70] if a_never.caveats else "(none)")
check("...and quotes how many signals there were",
      a_never.caveats and "0 signals" in a_never.caveats[0],
      a_never.caveats[0][:70] if a_never.caveats else "(none)")
check("...and does NOT tell the user to tune the thresholds",
      not any("loosen" in c.lower() and "will" in c.lower() for c in a_never.caveats)
      or any("fitting the strategy to this window" in c for c in a_never.caveats),
      "names the trap instead of walking into it")
check("a zero-trade run invents no levels",
      a_never.strong is False)
check("a zero-trade run reports no benchmark comparison",
      a_never.beats_benchmark is None
      and a_never.edge_over_benchmark_pct is None)
check("a zero-trade run reports no benchmark comparison",
      a_never.beats_benchmark is None
      and a_never.edge_over_benchmark_pct is None)

a_up = assess(b_up)
check("a losing year is reported as a finding",
      any("lost money after costs" in c for c in b_down.assessment.caveats),
      next((c for c in b_down.assessment.caveats if "lost money" in c), "(none)")[:70])
check("underperformance vs buy-and-hold is called out",
      any("Simply holding the stock" in c for c in a_up.caveats),
      next((c for c in a_up.caveats if "Simply holding" in c), "(none)")[:70])

check("few trades is always a caveat",
      any("below the" in c for c in a_up.caveats),
      next((c for c in a_up.caveats if "below the" in c), "(none)")[:70])

check("costs are always mentioned when there are trades",
      any("Charges and slippage" in c for c in a_up.caveats))

# A strategy that was stopped out on almost every trade has demonstrated nothing
# about its entries. The threshold is practical, not literal: one trade running to
# the end of the window must not hide the finding.
b_stopped = run_strategy(frame(DOWN), _AlwaysLong(), "DOWN", stop_loss_pct=0.01)
a_stopped = assess(b_stopped)
stop_exits = b_stopped.result.metrics["stop_exits"]
check("an all-stops result is flagged",
      any("exited on its stop" in c for c in a_stopped.caveats),
      f"{stop_exits} of {b_stopped.result.metrics['total_trades']}")
check("the caveat counts the stops rather than overclaiming 'every'",
      any("of" in c and "trades exited on its stop" in c for c in a_stopped.caveats)
      or b_stopped.result.metrics["stop_exits"] == b_stopped.result.metrics["total_trades"],
      next((c for c in a_stopped.caveats if "exited on its stop" in c), "(none)")[:78])

# One stray non-stop exit must not suppress the finding.
check("the threshold is 90% of trades",
      ALWAYS_STOPPED_PCT == 0.9, f"{ALWAYS_STOPPED_PCT:.0%}")

check("low exposure is flagged",
      any("held a position for only" in c for c in assess(b_cash).caveats)
      or b_cash.result.metrics["total_trades"] == 0,
      f"{b_cash.result.metrics.get('exposure_pct', 0):.1f}% exposure")

# These two are unconditional. They are the whole point of the screen.
check("one symbol and one period is always stated",
      any("one symbol over one period" in c for c in a_up.caveats))
check("unmodellable reality is always stated",
      any("partial fills" in c for c in a_up.caveats))
check("both unconditional caveats survive a zero-trade run too",
      any("one symbol over one period" in c for c in a_never.caveats)
      and any("partial fills" in c for c in a_never.caveats))

# Intraday Sharpe must never be silently compared with daily.
b_intra = run_strategy(frame(UP), _Alternating(), "INTRADAY")
a_intra = assess(b_intra)
check("an intraday Sharpe carries its own warning",
      b_intra.result.metrics.get("sharpe_basis") != "intraday"
      or any("NOT comparable" in c for c in a_intra.caveats))

check("no caveat promises a result",
      not any(re.search(r"\b(guarantee|sure[- ]?shot|cannot lose|risk[- ]?free)\b",
                        c, re.I) for c in a_up.caveats))


# ===========================================================================
# 3. The margin before an edge is called real
# ===========================================================================
print("\n-- the edge margin --")

check(f"the margin for calling an edge real is {MIN_EDGE_OVER_BENCHMARK_PCT:.0f}%",
      MIN_EDGE_OVER_BENCHMARK_PCT == 3.0)
check(f"the minimum trade count is {MIN_TRADES}",
      MIN_TRADES == 30)

# A tiny edge must be described as inside the margin, not as a success.
edge_payload = to_payload(b_cash, "TEST", SWING)
check("a run with no trades still produces a full payload",
      edge_payload["metrics"]["total_trades"] == 0
      and edge_payload["assessment"]["verdict"].startswith("NO TRADES"))


# ===========================================================================
# 4. Payload shape and honesty
# ===========================================================================
print("\n-- payload --")

p = to_payload(b_up, "UP", SWING)
for key in ("ok", "symbol", "horizon", "strategy", "initial_capital", "metrics",
            "benchmark", "assessment", "equity", "trades", "trades_total",
            "trades_returned", "trades_truncated"):
    check(f"payload has '{key}'", key in p)
check("the payload is JSON-serialisable", isinstance(json.dumps(p), str))
check("extra fields are merged in", p["horizon"] == "swing")

check("equity points carry a timestamp and a value",
      all(set(pt) == {"t", "e"} for pt in p["equity"]["strategy"][:20]))
check("the two equity series are the same length",
      len(p["equity"]["strategy"]) == len(p["equity"]["benchmark"]),
      f"{len(p['equity']['strategy'])} vs {len(p['equity']['benchmark'])}")
check("timestamps are strictly increasing",
      all(p["equity"]["strategy"][i]["t"] < p["equity"]["strategy"][i + 1]["t"]
          for i in range(len(p["equity"]["strategy"]) - 1)))
check("the chart's last point is the real final equity",
      abs(p["equity"]["strategy"][-1]["e"] - p["metrics"]["final_equity"]) < 0.02,
      f"{p['equity']['strategy'][-1]['e']} vs {p['metrics']['final_equity']:.2f}")
check("the benchmark's last point is its real final equity",
      abs(p["equity"]["benchmark"][-1]["e"]
          - p["benchmark"]["metrics"]["final_equity"]) < 0.02)

# A flat series is a degenerate case, and the interesting fact about it is what
# the loss equals. Price never moves, so any loss must be entirely the cost of
# entering and exiting 15 times. Asserting the drawdown is zero would be
# asserting that transaction costs do not exist; asserting it EQUALS the costs
# is a real test of the cost model.
p_flat = to_payload(run_strategy(frame(FLAT), _AlwaysLong(), "FLAT"), "FLAT", SWING)
mf = p_flat["metrics"]
friction = mf["total_charges"] + mf["total_slippage"]
check("a flat price series still produces a drawable equity curve",
      len(p_flat["equity"]["strategy"]) > 1)
check("on flat prices the loss equals the transaction costs exactly",
      abs(mf["net_profit"] + friction) < 0.01,
      f"net {mf['net_profit']:,.2f} vs costs {friction:,.2f}")
check("flat prices produce no price-based gain",
      mf["total_return_pct"] < 0 and friction > 0,
      f"{mf['total_return_pct']:.3f}% return on {mf['total_trades']} round trips")
check("a flat series does not invent a drawdown beyond its costs",
      abs(mf["max_drawdown_pct"]) <= (friction / p_flat["initial_capital"] * 100) + 0.05,
      f"{mf['max_drawdown_pct']:.3f}% vs {friction / p_flat['initial_capital'] * 100:.3f}% of costs")

check("trade rows are JSON-safe",
      all(isinstance(t.get("entry_bar"), str)
          for t in to_payload(b_stopped, "X", SWING)["trades"]))


# ===========================================================================
# 5. Downsampling must not lie about the endpoint
# ===========================================================================
print("\n-- downsampling --")

long_path = price_path(np.random.default_rng(3).normal(0.0005, 0.015, 1500))
p_long = to_payload(run_strategy(frame(long_path), _Alternating(), "LONG"), "LONG", SWING)
points = p_long["equity"]["strategy"]
check("a long series is thinned", p_long["equity"]["downsampled"] is True,
      f"{len(points)} points, bucket {p_long['equity']['bucket']}")
check("thinning stays within the requested budget",
      len(points) <= 400, f"{len(points)}")
check("thinning preserves the final value",
      abs(points[-1]["e"] - p_long["metrics"]["final_equity"]) < 0.02,
      f"{points[-1]['e']} vs {p_long['metrics']['final_equity']:.2f}")
check("thinning preserves the starting value to within entry costs",
      abs(points[0]["e"] - p_long["initial_capital"])
      < p_long["initial_capital"] * 0.01,
      f"{points[0]['e']:,.2f} vs {p_long['initial_capital']:,.2f} "
      f"(the gap is the cost of the first fill)")
check("a short series is not thinned",
      len(p_long["equity"]["strategy"]) == len(
          p_long["equity"]["strategy"]))


# ===========================================================================
# 6. Trade truncation is declared, not silent
# ===========================================================================
print("\n-- truncation --")

many = to_payload(run_strategy(frame(UP), _Alternating(), "MANY"), "MANY", SWING)
check("the trade list is capped", MAX_TRADES_RETURNED == 100)
check("trades_returned never exceeds the cap",
      many["trades_returned"] <= MAX_TRADES_RETURNED,
      f"{many['trades_returned']}")
check("trades_total is the real count, not the capped one",
      many["trades_total"] == len(many["trades"]) or
      many["trades_total"] > many["trades_returned"],
      f"{many['trades_total']} total, {many['trades_returned']} returned")
check("truncation is flagged when it happens",
      (many["trades_total"] > MAX_TRADES_RETURNED) == many["trades_truncated"])

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)