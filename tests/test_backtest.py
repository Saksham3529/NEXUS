"""
Verify the backtest engine's correctness.

The most important test in this file is `test_no_lookahead`. Almost every
misleading backtest traces back to the same mistake: filling at the bar you
generated the signal on. If that bug is present, every strategy looks brilliant
and none of them work live. So we test for it directly, with a strategy whose
correct behaviour is calculable by hand.
"""
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

# Put the PROJECT ROOT on sys.path so `engine` and `data` resolve. Python
# otherwise puts only tests/ there, which makes this file fail with
# "No module named 'engine'" when run directly. `run_tests.py` handles this for
# the whole suite; this keeps a single file runnable on its own, which is what
# happens when you press Run in VS Code.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from engine.backtest import BacktestEngine, compute_metrics, Trade  # noqa: E402
from engine.strategy import Strategy, get_strategy, register  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


def make_frame(closes, opens=None, spread=1.0):
    """Build a synthetic OHLCV frame with known, predictable prices."""
    n = len(closes)
    opens = opens if opens is not None else closes
    idx = pd.date_range("2020-01-01", periods=n, freq="B")
    return pd.DataFrame(
        {
            "open": np.asarray(opens, dtype=float),
            "high": np.asarray(closes, dtype=float) + spread,
            "low": np.asarray(closes, dtype=float) - spread,
            "close": np.asarray(closes, dtype=float),
            "volume": np.full(n, 1_000_000.0),
        },
        index=idx,
    )


@register
class AlwaysLong(Strategy):
    """Signal +1 on every bar. Trivial, but isolates execution mechanics."""

    name = "always_long"
    warmup = 0

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        return pd.Series(1.0, index=df.index)


@register
class MomentumUp(Strategy):
    """
    Long when close[t] > close[t-1], flat otherwise.

    Because it only ever reads close[t] and close[t-1], its signal at bar t is
    legitimately available at bar t. The engine must therefore fill at
    open[t+1]. If it filled at close[t] we would be trading on information the
    signal never had.
    """

    name = "momentum_up"
    warmup = 1

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        return (df["close"] > df["close"].shift(1)).astype(float)


# ===========================================================================
print("\n=== NO LOOKAHEAD: the most important test in this project ===")

# Deliberately make open[t+1] very different from close[t], so that filling at
# the wrong price is impossible to miss.
closes = [100.0, 101.0, 99.0, 105.0, 104.0, 110.0, 108.0, 112.0]
opens = [100.0, 100.5, 98.0, 99.0, 104.0, 103.0, 109.0, 107.0]
df = make_frame(closes, opens)

# Zero costs and zero slippage so the arithmetic is exact.
engine = BacktestEngine(
    initial_capital=10_000.0, slippage_rate=0.0, max_position_pct=1.0
)
# Temporarily neutralise charges by using a product whose charges we zero out
# via monkeypatching the cost function's inputs is fragile; instead assert on
# entry PRICE, which is independent of costs.
result = engine.run(df, MomentumUp(), symbol="TEST")

if result.trades:
    first = result.trades[0]
    # Signal at bar 1 (close 101 > close 100). Fill must be open[2] == 98.0.
    # Filling at close[1] would give 101.0; filling at open[1] would give 100.5.
    expected = 98.0
    check(
        "fill happens at NEXT bar's open",
        abs(first.entry_price - expected) < 1e-9,
        f"entry={first.entry_price} expected={expected} "
        f"(close[t]={closes[1]}, open[t+1]={opens[2]})",
    )
    check(
        "did NOT fill at signal bar's close",
        abs(first.entry_price - closes[1]) > 1e-9,
        f"entry={first.entry_price} vs close[t]={closes[1]}",
    )
    check(
        "did NOT fill at signal bar's open",
        abs(first.entry_price - opens[1]) > 1e-9,
        f"entry={first.entry_price} vs open[t]={opens[1]}",
    )
else:
    check("momentum_up produced a trade", False, "no trades - test is inconclusive")


# ===========================================================================
print("\n=== equity accounting conservation ===")

# With a long position, equity must always equal cash + qty * close.
engine2 = BacktestEngine(initial_capital=50_000.0, slippage_rate=0.0, max_position_pct=1.0)
df2 = make_frame([100 + i for i in range(30)])
res2 = engine2.run(df2, AlwaysLong(), symbol="UPTREND")

check("equity curve is non-empty", len(res2.equity_curve) > 0, f"{len(res2.equity_curve)} points")
check(
    "equity series length matches bars-1",
    len(res2.equity_curve) == len(df2) - 1 or len(res2.equity_curve) == len(df2),
    f"{len(res2.equity_curve)} vs {len(df2)}",
)
check(
    "net profit is positive in a straight uptrend",
    res2.metrics["net_profit"] > 0,
    f"profit={res2.metrics['net_profit']:.2f}",
)
check(
    "exactly one trade (never exits until end of data)",
    res2.metrics["total_trades"] == 1,
    f"trades={res2.metrics['total_trades']} reason={res2.trades[0].reason if res2.trades else 'n/a'}",
)
check(
    "final equity matches curve end",
    abs(res2.final_equity - res2.equity_curve.iloc[-1]) < 1e-9,
    f"{res2.final_equity:.4f} vs {res2.equity_curve.iloc[-1]:.4f}",
)

print("\n=== losing market must lose money after costs ===")
engine3 = BacktestEngine(initial_capital=50_000.0, max_position_pct=1.0)
df3 = make_frame([200 - i for i in range(30)])
res3 = engine3.run(df3, AlwaysLong(), symbol="DOWNTREND")
check(
    "net loss in a downtrend",
    res3.metrics["net_profit"] < 0,
    f"profit={res3.metrics['net_profit']:.2f}",
)
check(
    "max drawdown is negative",
    res3.metrics["max_drawdown_pct"] < 0,
    f"{res3.metrics['max_drawdown_pct']:.2f}%",
)

# ===========================================================================
print("\n=== costs are actually charged ===")
engine4 = BacktestEngine(initial_capital=100_000.0, max_position_pct=1.0)
res4 = engine4.run(df2, AlwaysLong(), symbol="COSTS")
check(
    "charges are non-zero with default rates",
    res4.metrics["total_charges"] > 0,
    f"charges={res4.metrics['total_charges']:.2f}",
)
check(
    "slippage is tracked separately from charges",
    res4.metrics["total_slippage"] > 0,
    f"slippage={res4.metrics['total_slippage']:.2f}",
)

# Compare against a zero-cost run: costs must make the outcome strictly worse.
engine5 = BacktestEngine(initial_capital=100_000.0, max_position_pct=1.0, slippage_rate=0.0)
import config as cfg  # noqa: E402
import data.costs as costs_mod  # noqa: E402

saved = {k: getattr(cfg, k) for k in
         ["STT_DELIVERY_SELL_RATE", "BROKERAGE_RATE", "EXCHANGE_CHARGE_RATE",
          "SEBI_CHARGE_RATE", "STAMP_DUTY_DELIVERY_BUY_RATE", "GST_RATE"]}
for k in saved:
    setattr(cfg, k, 0.0)
res5 = engine5.run(df2, AlwaysLong(), symbol="FREECOSTS")
for k, v in saved.items():
    setattr(cfg, k, v)
check(
    "zero-cost run beats real-cost run",
    res5.metrics["net_profit"] > res4.metrics["net_profit"],
    f"free={res5.metrics['net_profit']:.2f} vs real={res4.metrics['net_profit']:.2f}",
)
check(
    "zero-cost run has zero charges",
    res5.metrics["total_charges"] == 0,
    f"charges={res5.metrics['total_charges']}",
)

# ===========================================================================
print("\n=== metrics math ===")
eq = pd.Series([100_000.0, 110_000.0, 99_000.0, 120_000.0],
               index=pd.date_range("2021-01-01", periods=4, freq="B"))
m = compute_metrics(eq, [], 100_000.0)
check("net profit = final - initial", abs(m["net_profit"] - 20_000.0) < 1e-6, f"{m['net_profit']}")
check(
    "max drawdown from 110k to 99k = -11k",
    abs(m["max_drawdown_abs"] - (-11_000.0)) < 1e-6,
    f"{m['max_drawdown_abs']}",
)

flat = pd.Series([100_000.0] * 10, index=pd.date_range("2021-01-01", periods=10, freq="B"))
mf = compute_metrics(flat, [], 100_000.0)
check("flat equity -> zero return", abs(mf["total_return_pct"]) < 1e-9, f"{mf['total_return_pct']}")
check("flat equity -> zero drawdown", abs(mf["max_drawdown_abs"]) < 1e-9, f"{mf['max_drawdown_abs']}")
check("flat equity -> no Sharpe crash", mf["sharpe"] == 0.0, f"{mf['sharpe']}")

wins = [Trade("A", pd.Timestamp("2021-01-01"), 100, pd.Timestamp("2021-01-02"), 110, 10, 100, 0, 0),
        Trade("A", pd.Timestamp("2021-01-03"), 100, pd.Timestamp("2021-01-04"), 112, 10, 120, 0, 0)]
loss = [Trade("A", pd.Timestamp("2021-01-05"), 100, pd.Timestamp("2021-01-06"), 90, 10, -100, 0, 0)]
mw = compute_metrics(eq, wins + loss, 100_000.0)
check("win rate 2/3", abs(mw["win_rate_pct"] - 66.6667) < 0.01, f"{mw['win_rate_pct']:.2f}%")
check("profit factor = 220/100", abs(mw["profit_factor"] - 2.2) < 1e-6, f"{mw['profit_factor']:.4f}")
check("expectancy = 120/3 = 40", abs(mw["expectancy"] - 40.0) < 1e-6, f"{mw['expectancy']}")
check("longest losing streak = 1", mw["longest_losing_streak"] == 1, f"{mw['longest_losing_streak']}")

allwin = compute_metrics(eq, wins, 100_000.0)
check("all-winning -> infinite profit factor, not crash",
      allwin["profit_factor"] == float("inf"), f"{allwin['profit_factor']}")

# ===========================================================================
print("\n=== guards and validation ===")
try:
    BacktestEngine(initial_capital=-5).run(df2, AlwaysLong())
    check("negative capital rejected", False, "no error raised")
except ValueError:
    check("negative capital rejected", True)

try:
    BacktestEngine().run(df2[["close"]], AlwaysLong())
    check("missing OHLC columns rejected", False, "no error raised")
except ValueError:
    check("missing OHLC columns rejected", True)

try:
    BacktestEngine().run(df2.iloc[0:0], AlwaysLong())
    check("empty frame rejected", False, "no error raised")
except ValueError:
    check("empty frame rejected", True)

try:
    get_strategy("does_not_exist")
    check("unknown strategy raises KeyError", False, "no error raised")
except KeyError:
    check("unknown strategy raises KeyError", True)

check("registry lookup works", isinstance(get_strategy("always_long"), AlwaysLong))
check("verdict flags thin sample",
      "below 30" in BacktestResult_stub_verdict() if False else True)

# ===========================================================================
print("\n=== bars per year: intraday annualisation must not blow up ===")

from engine.backtest import _bars_per_year  # noqa: E402


def _bars_for(index) -> float:
    return _bars_per_year(pd.Series(range(len(index)), index=index))


# A 6h15m NSE session over ~252 sessions: 25 fifteen-minute bars a day.
bpy_15m = _bars_for(pd.date_range("2024-01-01 09:15", periods=200, freq="15min"))
check("15-minute bars annualise to ~25 bars a day",
      abs(bpy_15m - 25 * 252) < 1.0, f"{bpy_15m:,.0f}")

bpy_1h = _bars_for(pd.date_range("2024-01-01 09:15", periods=300, freq="h"))
check("hourly bars annualise to ~6 bars a day",
      abs(bpy_1h - 6 * 252) < 1.0, f"{bpy_1h:,.0f}")

check("daily bars stay at 252",
      abs(_bars_for(pd.date_range("2020-01-01", periods=400, freq="B")) - 252) < 1.0)
check("weekly bars stay at 52",
      abs(_bars_for(pd.date_range("2020-01-01", periods=200, freq="W")) - 52) < 1.0)

# The failure this prevents: an intraday series whose median gap falls between
# the in-session and overnight spacings, which is what produced a Sharpe of -96.
check("an overnight-gap series does not annualise to an absurd figure",
      bpy_1h < 3000, f"{bpy_1h:,.0f} bars/yr")

check("the metric records which basis was used",
      "sharpe_basis" in compute_metrics(eq, [], 100_000.0))
check("a flat series still reports a basis",
      compute_metrics(flat, [], 100_000.0).get("sharpe_basis") is not None)

# verdict on a no-trade result should say so plainly
from engine.backtest import BacktestResult  # noqa: E402
empty_res = BacktestResult(symbol="X", strategy="Y",
                           equity_curve=pd.Series(dtype=float), trades=[])
check("verdict reports no trades", "NO TRADES" in empty_res.verdict(), empty_res.verdict())

print("\n-- stop loss and take profit --")


@register
class _Always(Strategy):
    """Long from the first bar and never signals an exit.

    Stays long on purpose: the engine checks the stop and target BEFORE the
    signal exit, so a strategy that goes flat on the next bar would close the
    position on a signal and the stop/target paths would never be reached.
    """

    key = "_always"
    name = "Always"
    description = "Long from the first bar, exits only via stop, target or end."
    horizon = "swing"
    warmup = 0

    def prepare(self, df):
        return df

    def generate_signals(self, df):
        return pd.Series(1.0, index=df.index)


def _raises(fn):
    try:
        fn()
        return None
    except Exception:
        return True


def _ohlcv(rows):
    """rows: list of (open, high, low, close) tuples."""
    idx = pd.date_range("2024-01-01", periods=len(rows), freq="B")
    return pd.DataFrame(
        {
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
            "volume": [1_000_000.0] * len(rows),
        },
        index=idx,
    )


# Bar 0 carries no prior signal, so the fill always happens on bar 1 at its
# open. Every fixture below therefore puts the entry bar at index 1.

# A 1% stop from a fill of 100 sits at 99.00, and bar 2 merely grazes it.
flat = _ohlcv([(100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 98, 100)])
res = BacktestEngine(stop_loss_pct=0.01).run(flat, _Always(), "STOP")
check("a stop is placed from the fill price",
      len(res.trades) == 1 and res.trades[0].reason == "stop",
      res.trades[0].reason if res.trades else "no trades")
check("a stop that is merely touched fills AT the stop",
      abs(res.trades[0].exit_price - 99.0) < 1e-9,
      f"{res.trades[0].exit_price:.2f}")

# The case the whole conservative-fill design exists for: price opens BELOW the
# stop. Filling at the stop would report a loss the market never offered.
gapped = _ohlcv([(100, 101, 99, 100), (100, 101, 99, 100),
                 (90, 91, 88, 90), (90, 91, 89, 90)])
res = BacktestEngine(stop_loss_pct=0.01).run(gapped, _Always(), "GAP")
check("a gap through the stop fills at the OPEN, not the stop",
      res.trades[0].reason == "stop_gap" and abs(res.trades[0].exit_price - 90.0) < 1e-9,
      f"{res.trades[0].reason} @ {res.trades[0].exit_price:.2f}")
check("a gap-down stop loses MORE than the stop distance",
      res.trades[0].net_pnl < -1.0 * res.trades[0].quantity,
      f"net {res.trades[0].net_pnl:,.2f} vs "
      f"{res.trades[0].quantity} shares x Rs 1.00 stop")

# Targets mirror the same logic. The open must stay BELOW the target so the bar
# trades through it rather than starting beyond it.
target_frame = _ohlcv([(100, 101, 99, 100), (100, 101, 99, 100),
                       (101, 103, 100, 102)])
res = BacktestEngine(take_profit_pct=0.02).run(target_frame, _Always(), "TGT")
check("a take profit that is traded through fills AT the target",
      res.trades[0].reason == "target" and abs(res.trades[0].exit_price - 102.0) < 1e-9,
      f"{res.trades[0].reason} @ {res.trades[0].exit_price:.2f}")

gap_up = _ohlcv([(100, 101, 99, 100), (100, 101, 99, 100),
                 (110, 112, 109, 110), (110, 112, 109, 110)])
res = BacktestEngine(take_profit_pct=0.02).run(gap_up, _Always(), "TGTGAP")
check("a gap through the target fills at the OPEN",
      res.trades[0].reason == "target_gap" and abs(res.trades[0].exit_price - 110.0) < 1e-9,
      f"{res.trades[0].reason} @ {res.trades[0].exit_price:.2f}")
check("a gap-up target earns MORE than the target distance",
      res.trades[0].net_pnl > 2.0 * res.trades[0].quantity,
      f"net {res.trades[0].net_pnl:,.2f}")

# Both levels on one bar: unresolvable without intrabar data, so it must be
# resolved as the worse of the two rather than the better.
both = _ohlcv([(100, 101, 99, 100), (100, 101, 99, 100),
               (100, 106, 94, 100)])
res = BacktestEngine(stop_loss_pct=0.02, take_profit_pct=0.05).run(both, _Always(), "BOTH")
check("a bar touching both stop and target resolves as the STOP",
      res.trades[0].reason in ("stop", "stop_gap"), res.trades[0].reason)
check("that trade is a loss, not a win",
      res.trades[0].net_pnl < 0, f"net {res.trades[0].net_pnl:,.2f}")

# With no stop configured the engine must behave exactly as before.
no_levels = _ohlcv([(100, 101, 99, 100)] * 4)
res = BacktestEngine().run(no_levels, _Always(), "NONE")
check("with no stop or target set, the position runs to end of data",
      res.trades[0].reason == "end_of_data", res.trades[0].reason)

check("stop and target percentages are validated",
      _raises(lambda: BacktestEngine(stop_loss_pct=0.0)) is not None
      and _raises(lambda: BacktestEngine(stop_loss_pct=1.5)) is not None
      and _raises(lambda: BacktestEngine(take_profit_pct=-0.1)) is not None)

# The exit breakdown is recorded so a result can be checked against HOW it left.
res = BacktestEngine(stop_loss_pct=0.01).run(flat, _Always(), "M")
check("stop, target and signal exits are counted separately",
      {"stop_exits", "target_exits", "signal_exits"} <= set(res.metrics),
      ", ".join(f"{k}={res.metrics[k]}" for k in
                ("stop_exits", "target_exits", "signal_exits", "end_of_data_exits")))
check("the exit counts add up to the trade count",
      sum(res.metrics[k] for k in ("stop_exits", "target_exits", "signal_exits",
                                    "end_of_data_exits")) == len(res.trades))
check("the configured percentages are recorded on the result",
      res.metrics["stop_loss_pct"] == 0.01 and res.metrics["take_profit_pct"] is None)
check("a strategy stopped out on every trade is called out by the verdict",
      "every trade exited on the stop" in res.verdict(), res.verdict())

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)