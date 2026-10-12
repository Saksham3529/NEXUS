"""
Verify the horizon registry and the five strategies.

THE TWO THINGS WORTH TESTING CAREFULLY
--------------------------------------
1. Horizons must actually change what runs. A selector that changes the label
   but not the analysis is worse than no selector, so the module sets are
   asserted to genuinely differ.

2. Strategies must not look ahead. A strategy that peeks one bar forward
   produces a beautiful backtest and a losing live account. Each strategy is
   run against a frame whose FINAL bar is rewritten, and its signal on the
   second-to-last bar must be unchanged - because that bar cannot possibly know
   what the final bar does.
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

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import horizons as hz  # noqa: E402
from analysis import report  # noqa: E402
from analysis.base import INSUFFICIENT_DATA  # noqa: E402
from analysis.fundamentals import analyse as analyse_fundamentals  # noqa: E402
from data.models import Fundamentals, IndexSnapshot, MarketContext, Metric  # noqa: E402
from engine.backtest import BacktestEngine  # noqa: E402
from engine.strategy import available_strategies, get_strategy  # noqa: E402
from strategies import HORIZON_STRATEGIES, load_all, strategy_for_horizon  # noqa: E402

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
    import json
    try:
        json.dumps(obj)
        return True
    except TypeError as exc:
        print(f"      json error: {exc}")
        return False


def _raises(fn, exc_type) -> bool:
    try:
        fn()
        return False
    except exc_type:
        return True


def daily(n=320, start=100.0, drift=0.08, noise=1.5, seed=7):
    """Daily frame with a mild drift and reproducible noise."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(drift, noise, n)
    closes = start * np.exp(np.cumsum(steps) / 100.0)
    idx = pd.date_range("2022-01-03", periods=n, freq="B")
    return pd.DataFrame({
        "open": closes * (1 + rng.normal(0, 0.002, n)),
        "high": closes * (1 + abs(rng.normal(0.004, 0.002, n))),
        "low": closes * (1 - abs(rng.normal(0.004, 0.002, n))),
        "close": closes,
        "volume": rng.integers(800_000, 3_000_000, n).astype(float),
    }, index=idx)


def intraday(days=6, per_day=25, start=100.0, seed=11):
    """
    15-minute frame across several DISTINCT sessions.

    The date must advance per session. Reusing one timestamp produces duplicate
    index entries, which breaks session grouping and silently makes opening-range
    detection impossible - so the day is offset explicitly rather than by
    incrementing minutes.
    """
    rng = np.random.default_rng(seed)
    rows, idx = [], []
    first_day = pd.Timestamp("2024-06-03")
    price = start
    for day in range(days):
        session_start = (first_day + pd.Timedelta(days=day)) + pd.Timedelta(hours=9, minutes=15)
        session_start = session_start.tz_localize("Asia/Kolkata")
        for bar in range(per_day):
            price *= (1 + rng.normal(0.02, 0.25))
            o = price * (1 + rng.normal(0, 0.05))
            h = max(o, price) * (1 + abs(rng.normal(0.08, 0.04)))
            l = min(o, price) * (1 - abs(rng.normal(0.08, 0.04)))
            rows.append((o, h, l, price, float(rng.integers(50_000, 400_000))))
            idx.append(session_start + pd.Timedelta(minutes=15 * bar))
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"],
                        index=pd.DatetimeIndex(idx))


FULL_FUNDAMENTALS = Fundamentals(
    symbol="TEST", exchange="NSE",
    revenue=Metric.of(1000.0, "TTM"), revenue_growth_pct=Metric.of(20.0, "TTM"),
    net_profit=Metric.of(150.0, "TTM"), profit_growth_pct=Metric.of(25.0, "TTM"),
    eps=Metric.of(10.0, "TTM"), pe_ratio=Metric.of(18.0), pb_ratio=Metric.of(2.0),
    roe_pct=Metric.of(18.0), operating_margin_pct=Metric.of(20.0),
    net_margin_pct=Metric.of(15.0), debt_to_equity=Metric.of(0.4),
    operating_cash_flow=Metric.of(120.0, "TTM"), free_cash_flow=Metric.of(40.0, "TTM"),
    total_debt=Metric.of(50.0), sector=Metric.of("Technology"),
    industry=Metric.of("Software"), long_business_summary=Metric.of("A test company."),
)
BULL_CONTEXT = MarketContext(indices={
    "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bullish"),
})


# ===========================================================================
section("The registry holds all five horizons")
# ===========================================================================

keys = hz.available_horizons()
check("five horizons are available", len(keys) == 5, str(keys))
check("they are the expected five",
      keys == ["jobbing", "intraday", "swing", "positional", "long_term"], str(keys))

for key in keys:
    horizon = hz.get_horizon(key)
    check(f"{key}: has a name and description", bool(horizon.name) and bool(horizon.description))
    check(f"{key}: declares modules to run", len(horizon.modules) >= 3, str(horizon.modules))
    check(f"{key}: all modules are real", all(m in report.DEFAULT_PRIORITY for m in horizon.modules),
          str([m for m in horizon.modules if m not in report.DEFAULT_PRIORITY]))
    check(f"{key}: declares its bar interval", bool(horizon.interval))
    check(f"{key}: declares a minimum bar count", horizon.min_bars > 0, str(horizon.min_bars))
    check(f"{key}: states what it cannot do", len(horizon.not_supported) > 0,
          f"{len(horizon.not_supported)} items")

check("friendly keys resolve", hz.get_horizon("LongTerm").key == "long_term")
check("friendly keys resolve with a dash", hz.get_horizon("long-term").key == "long_term")
try:
    hz.get_horizon("scalping_ultra")
    check("an unknown horizon is rejected", False, "no error")
except KeyError:
    check("an unknown horizon is rejected", True)

check("a horizon serialises for the UI",
      "modules" in hz.get_horizon("swing").as_dict())


# ===========================================================================
section("Horizons genuinely differ in what they run")
# ===========================================================================

module_sets = {k: hz.get_horizon(k).modules for k in keys}
check("jobbing and long-term share no leading module",
      module_sets["jobbing"][0] != module_sets["long_term"][0],
      f"{module_sets['jobbing'][0]} vs {module_sets['long_term'][0]}")
check("jobbing runs no fundamentals module", "fundamentals" not in module_sets["jobbing"],
      str(module_sets["jobbing"]))
check("long-term runs no candlestick module", "candlestick" not in module_sets["long_term"],
      str(module_sets["long_term"]))
check("long-term leads with fundamentals",
      module_sets["long_term"][0] == "fundamentals", str(module_sets["long_term"]))
check("jobbing leads with technicals",
      module_sets["jobbing"][0] == "technical", str(module_sets["jobbing"]))
check("every horizon includes the risk module",
      all("risk" in m for m in module_sets.values()))

# Order matters as well as membership - priority is what the spec is describing.
ordered = {k: tuple(v) for k, v in module_sets.items()}
check("the five horizons are not all the same module list",
      len(set(ordered.values())) == 5, str({k: len(v) for k, v in ordered.items()}))
check("jobbing and intraday differ in ORDER even though they overlap",
      ordered["jobbing"] != ordered["intraday"], f"{ordered['jobbing']} / {ordered['intraday']}")

check("intraday horizons declare that they need intraday data",
      hz.get_horizon("jobbing").requires_intraday and hz.get_horizon("intraday").requires_intraday)
check("swing and beyond do not require intraday",
      not any(hz.get_horizon(k).requires_intraday for k in ("swing", "positional", "long_term")))

check("long-term reads valuation and business quality first",
      hz.get_horizon("long_term").fundamental_sections[:2] == ("valuation", "business"),
      str(hz.get_horizon("long_term").fundamental_sections))
check("swing asks for no fundamental sections at all",
      hz.get_horizon("swing").fundamental_sections == ())

check("risk per trade rises as turnover falls",
      hz.get_horizon("jobbing").risk_per_trade_pct < hz.get_horizon("long_term").risk_per_trade_pct,
      f"{hz.get_horizon('jobbing').risk_per_trade_pct} -> {hz.get_horizon('long_term').risk_per_trade_pct}")


# ===========================================================================
section("Feasibility - the selector must refuse, not guess")
# ===========================================================================

jobbing = hz.get_horizon("jobbing")

wrong = hz.check_feasibility(jobbing, bars=250, interval="1d")
check("asking for jobbing on DAILY bars is refused", wrong.ok is False)
check("...and says why", any("intraday" in p.lower() for p in wrong.problems), str(wrong.problems))
check("...and says what to request instead",
      any("5m" in p for p in wrong.problems), str(wrong.problems))
check("...and reports INSUFFICIENT DATA as its state", wrong.state == INSUFFICIENT_DATA)

right = hz.check_feasibility(jobbing, bars=60, interval="5m")
check("asking for jobbing on 5-minute bars is allowed", right.ok is True, str(right.problems))
check("...and reports available", right.state == "available")

short = hz.check_feasibility(jobbing, bars=10, interval="5m")
check("too few bars is refused even on the right interval", short.ok is False)
check("...naming the requirement", any("at least" in p for p in short.problems), str(short.problems))

swing = hz.get_horizon("swing")
check("swing on daily bars is allowed", hz.check_feasibility(swing, 200, "1d").ok is True)
mismatch = hz.check_feasibility(swing, 200, "5m")
check("swing on 5-minute bars is allowed but cautioned",
      mismatch.ok is True and mismatch.suggestions, str(mismatch.suggestions))
check("...and intraday frames are not silently accepted as a recommendation",
      any("noisy" in s for s in mismatch.suggestions), str(mismatch.suggestions))

check("feasibility serialises", "ok" in wrong.as_dict() and "problems" in wrong.as_dict())


# ===========================================================================
section("Horizon reports run only their own modules")
# ===========================================================================

built_swing = report.build_horizon_report(
    daily(), "TEST", "NSE", swing, source="test",
    quote=None, fundamentals=FULL_FUNDAMENTALS, context=BULL_CONTEXT)

check("swing runs no fundamentals module",
      "fundamentals" not in built_swing["modules_run"], str(built_swing["modules_run"]))
check("swing runs exactly its declared modules",
      set(built_swing["modules_run"]) == set(swing.modules), str(built_swing["modules_run"]))
check("the horizon is identified in the output", built_swing["horizon"]["key"] == "swing")
check("feasibility is recorded", built_swing["feasible"] is True)
check("the horizon's limitations are carried into the output",
      any("Fundamental data changes too slowly" in w for w in built_swing["warnings"]),
      str(built_swing["warnings"][:2]))
check("the output is JSON-serialisable", _json_ok(built_swing))

long_term = hz.get_horizon("long_term")
built_long = report.build_horizon_report(
    daily(600, start=50.0), "TEST", "NSE", long_term, source="test",
    fundamentals=FULL_FUNDAMENTALS, context=BULL_CONTEXT)
check("long-term runs only fundamentals, trend, risk and context",
      set(built_long["modules_run"]) == set(long_term.modules), str(built_long["modules_run"]))
check("long-term computes only its declared fundamental sections",
      built_long["fundamentals"]["data"]["sections_computed"][:2] == ["valuation", "business"],
      str(built_long["fundamentals"]["data"]["sections_computed"]))
check("long-term says valuation leads", "valuation" in built_long["fundamentals"]["summary"],
      built_long["fundamentals"]["summary"][:90])

# The infeasible path must not produce a confident answer.
refused = report.build_horizon_report(daily(), "TEST", "NSE", jobbing, source="test")
check("an infeasible request returns INSUFFICIENT DATA, not a daily-bar answer",
      refused["state"] == INSUFFICIENT_DATA, str(refused["state"]))
check("...runs no modules at all", refused["modules_run"] == [], str(refused["modules_run"]))
check("...and still names the horizons' modules it would have run",
      refused["modules_requested"] == list(jobbing.modules))
check("...and explains the problem", bool(refused["warnings"]))
check("...and still carries a disclaimer", "not investment advice" in refused["disclaimer"].lower())
check("...and is JSON-serialisable", _json_ok(refused))

# Intraday horizon on real intraday bars.
built_intra = report.build_horizon_report(
    intraday(), "TEST", "NSE", hz.get_horizon("intraday"), source="test",
    context=BULL_CONTEXT)
check("intraday horizon runs on intraday bars", built_intra["feasible"] is True,
      str(built_intra["feasibility"]))
check("...and surfaces VWAP",
      built_intra["technicals"]["data"]["vwap"] is not None,
      str(built_intra["technicals"]["data"]["vwap"]))
check("...and surfaces an opening range",
      built_intra["technicals"]["data"]["opening_range"] is not None,
      str(built_intra["technicals"]["data"]["opening_range"]))


# ===========================================================================
section("Fundamental sections")
# ===========================================================================

only_valuation = analyse_fundamentals(FULL_FUNDAMENTALS, sections=("valuation",))
labels = {f.label for f in only_valuation.findings}
check("a single section computes only that section",
      labels and labels <= {"P/E", "P/B", "Dividend yield"}, str(labels))
check("the sections computed are recorded",
      only_valuation.data["sections_computed"] == ["valuation"])

bad = analyse_fundamentals(FULL_FUNDAMENTALS, sections=("nonsense",))
check("an unknown section is ignored and reported, not fatal",
      bad.verdict == INSUFFICIENT_DATA and any("nonsense" in w for w in bad.warnings),
      str(bad.warnings[:1]))

check("no sections means all sections",
      len(analyse_fundamentals(FULL_FUNDAMENTALS).data["sections_computed"]) == 5)


# ===========================================================================
section("Strategies register")
# ===========================================================================

loaded = load_all()
check("all five strategies register", len(loaded) >= 5, str(loaded))
for key, name in HORIZON_STRATEGIES.items():
    check(f"{key} -> {name} is registered", name in loaded, str(loaded))
    check(f"{key}: strategy builds", strategy_for_horizon(key).name == name)

check("calling load_all twice is harmless", len(load_all()) == len(loaded))
check("an unknown horizon raises rather than defaulting",
      _raises(lambda: strategy_for_horizon("scalping"), KeyError))


# ===========================================================================
section("Strategies respect the no-lookahead rule")
# ===========================================================================

DAILY = daily(400)
INTRADAY = intraday(days=8, per_day=30)

frames = {
    "jobbing_momentum": INTRADAY,
    "intraday_trend": INTRADAY,
    "swing_pullback": DAILY,
    "positional_trend": DAILY,
    "long_term_trend": DAILY,
}

for name, frame in frames.items():
    strategy = get_strategy(name)
    before_columns = list(frame.columns)
    before_close = frame["close"].to_numpy().copy()
    before_volume = frame["volume"].to_numpy().copy()
    enriched = strategy.prepare(frame.copy())
    signals = strategy.generate_signals(enriched)

    check(f"{name}: signals align to the frame", len(signals) == len(frame),
          f"{len(signals)} vs {len(frame)}")
    check(f"{name}: signals are only -1/0/+1",
          set(signals.dropna().unique()) <= {-1.0, 0.0, 1.0},
          str(sorted(set(signals.dropna().unique()))))
    check(f"{name}: has a warm-up period", strategy.warmup > 0, str(strategy.warmup))

    # prepare IS meant to add indicator columns, but must not alter the input
    # it was handed. Both are asserted, because "adds columns" alone would pass
    # a prepare() that silently mutated the caller's data too.
    check(f"{name}: prepare adds its indicator columns",
          len(enriched.columns) > len(before_columns),
          f"{len(before_columns)} -> {len(enriched.columns)}")
    check(f"{name}: prepare did not mutate the caller's frame",
          list(frame.columns) == before_columns
          and np.array_equal(frame["close"].to_numpy(), before_close)
          and np.array_equal(frame["volume"].to_numpy(), before_volume))

    # THE LOOKAHEAD TEST.
    # Rewrite the final bar to something extreme. A strategy reading only bars
    # up to n-2 must produce an identical signal at n-2, because it cannot
    # possibly know about bar n-1.
    tampered = frame.copy()
    tampered.iloc[-1] = [
        tampered["open"].iloc[-1] * 3, tampered["high"].iloc[-1] * 3,
        tampered["low"].iloc[-1] * 0.2, tampered["close"].iloc[-1] * 3,
        tampered["volume"].iloc[-1] * 50,
    ]
    tampered_signals = strategy.generate_signals(strategy.prepare(tampered))

    check(f"{name}: signal before the final bar is unchanged by it",
          signals.iloc[-2] == tampered_signals.iloc[-2],
          f"{signals.iloc[-2]} vs {tampered_signals.iloc[-2]}")
    check(f"{name}: signal ON the final bar may differ (it is allowed to see it)",
          len(signals) == len(tampered_signals))

    # Signal at bar t must not depend on bar t+1 either.
    check(f"{name}: signal two bars back is also unaffected",
          signals.iloc[-3] == tampered_signals.iloc[-3])

    # The daily strategies sit out their own warm-up, because SMA200 is undefined
    # until 200 bars have elapsed and NaN comparisons are False.
    if name in ("swing_pullback", "positional_trend", "long_term_trend"):
        warm = signals.iloc[:strategy.warmup]
        check(f"{name}: stays flat during its own warm-up",
              not (warm == 1).any(), f"{(warm == 1).sum()} long signals inside warm-up")

    # THE WARM-UP GUARANTIE ITSELF lives in the engine, which refuses to open a
    # position before warm-up bars have elapsed. Asserting it on the raw signal
    # series for the intraday strategies would be asserting something the
    # strategy contract does not promise - VWAP is defined from bar 0, so an
    # early signal is legitimate provided nothing trades on it.
    outcome = BacktestEngine(initial_capital=200_000.0, max_position_pct=0.25).run(
        frame.copy(), strategy, symbol="TEST")
    if outcome.trades:
        first_entry_bar = frame.index.get_loc(outcome.trades[0].entry_bar)
        check(f"{name}: the engine refuses to trade inside the warm-up",
              first_entry_bar >= strategy.warmup,
              f"first entry at bar {first_entry_bar}, warmup {strategy.warmup}")
    else:
        check(f"{name}: the engine produced no trades (warm-up respected)", True)


# ===========================================================================
section("Strategies run in the backtest engine")
# ===========================================================================

engine = BacktestEngine(initial_capital=200_000.0, max_position_pct=0.25)

for name, frame in [("long_term_trend", DAILY), ("swing_pullback", DAILY),
                    ("positional_trend", DAILY), ("intraday_trend", INTRADAY),
                    ("jobbing_momentum", INTRADAY)]:
    strategy = get_strategy(name)
    try:
        result = engine.run(frame.copy(), strategy, symbol="TEST")
        check(f"{name}: backtest completes", True,
              f"{result.metrics.get('total_trades', 0)} trades, "
              f"win rate {result.metrics.get('win_rate_pct', 0):.0f}%")
        check(f"{name}: verdict is produced and cautious",
              "NO TRADES" in result.verdict() or "WEAK RESULT" in result.verdict()
              or "RESULT IS STRONG" in result.verdict(), result.verdict())
        check(f"{name}: equity curve is finite",
              np.isfinite(result.equity_curve.to_numpy()).all())
    except Exception as exc:  # noqa: BLE001
        check(f"{name}: backtest completes", False, f"{type(exc).__name__}: {exc}")

# No strategy may claim an edge it cannot have.
spx = engine.run(DAILY.copy(), get_strategy("long_term_trend"), symbol="TEST")
check("a backtest result never claims certainty",
      "still paper-trade" in spx.verdict().lower() or "weak" in spx.verdict().lower(),
      spx.verdict())


# ===========================================================================
section("Strategies are honest about their own limits")
# ===========================================================================

for key in ("jobbing", "intraday"):
    text = " ".join(hz.get_horizon(key).not_supported).lower()
    check(f"{key} admits its data limits", "intraday history" in text or "60 days" in text, text[:120])

check("long-term admits no moat or governance analysis",
      any("moat" in w.lower() for w in hz.get_horizon("long_term").not_supported))
check("swing admits fundamentals are excluded",
      any("fundamental" in w.lower() for w in hz.get_horizon("swing").not_supported))

from engine.strategy import Strategy  # noqa: E402
check("every strategy documents its intended bar size",
      all("bars" in s.description.lower()
          for s in (get_strategy(n) for n in HORIZON_STRATEGIES.values())),
      str([s.description for s in (get_strategy(n) for n in HORIZON_STRATEGIES.values())]))


print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)