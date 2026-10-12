"""
LIVE HORIZON CHECK - not part of the test suite
================================================
Runs all five horizons against real NSE data, including the refusal path.

    .\\.venv\\Scripts\\python.exe tests\\live_horizon_check.py

The unit tests prove the logic on synthetic frames. This proves the horizons
work on real history - where free data sources have caps, gaps and only ~60
days of intraday bars, which is exactly where the feasibility check earns its
keep.
"""

import sys
import time
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from analysis import horizons as hz  # noqa: E402
from analysis import report  # noqa: E402
from analysis.base import INSUFFICIENT_DATA  # noqa: E402
from data.errors import ProviderError  # noqa: E402
from data.providers import get_provider  # noqa: E402
from strategies import load_all, strategy_for_horizon  # noqa: E402

WIDE = "=" * 74


def line(label, value=""):
    print(f"  {label:<22} {value}")


def main() -> int:
    provider = get_provider()
    print(WIDE)
    print(f"  LIVE HORIZON CHECK - {provider.describe()}")
    print(WIDE)

    failures = 0
    symbol = "RELIANCE"

    try:
        context = provider.get_market_context()
        line("market", ", ".join(
            f"{a}={b['trend']}" for a, b in
            [(k, {"trend": v.trend}) for k, v in context.indices.items()]))
    except ProviderError as exc:
        line("market context", f"unavailable -> {exc.kind}")
        context = None
        failures += 1

    try:
        quote = provider.get_quote(symbol)
        fundamentals = provider.get_fundamentals(symbol)
        line("symbol", f"{symbol} Rs {quote.price:,.2f} "
                       f"({quote.change_pct:+.2f}%)" if quote.change_pct is not None
             else f"{symbol} Rs {quote.price:,.2f}")
        line("fundamentals coverage", f"{fundamentals.coverage_pct():.0f}%")
    except ProviderError as exc:
        line("quote", f"FAILED -> {exc.kind}")
        return 1

    # ------------------------------------------------------------------
    print(f"\n{'#' * 74}\n# HORIZON SELECTOR\n{'#' * 74}")
    for key in hz.available_horizons():
        horizon = hz.get_horizon(key)
        print(f"\n{horizon.name.upper()}  ({horizon.key})")
        line("holding period", horizon.holding_period)
        line("modules", " -> ".join(horizon.modules))
        line("interval / min bars", f"{horizon.interval} / {horizon.min_bars}")
        line("needs intraday", str(horizon.requires_intraday))
        line("fundamental sections", ", ".join(horizon.fundamental_sections) or "(none)")
        line("risk per trade", f"{horizon.risk_per_trade_pct:.2%}")

        # Fetch the data this horizon actually needs.
        started = time.perf_counter()
        try:
            history = provider.get_history(symbol, interval=horizon.interval,
                                          period=horizon.history_period)
        except ProviderError as exc:
            failures += 1
            line("data", f"FAILED -> {exc.kind}: {exc.message}")
            continue

        built = report.build_horizon_report(
            history, symbol, "NSE", horizon, source=provider.name,
            quote=quote, fundamentals=fundamentals, context=context,
            interval=horizon.interval,
        )
        elapsed = time.perf_counter() - started

        line("bars fetched", f"{len(history)}")
        if not built["feasible"]:
            line("VERDICT", INSUFFICIENT_DATA)
            for problem in built["feasibility"]["problems"]:
                print(f"      refused: {problem}")
            failures += 1
            continue

        line("modules run", ", ".join(built["modules_run"]))
        line("trend", f"{built['trend']['direction']} "
                     f"(confidence {built['trend']['confidence']}, {built['trend']['strength']})")
        line("momentum", built["momentum"]["state"])
        line("evidence", built["evidence_summary"]["read"])
        line("risk", built["risk"]["state"] if built["risk"]["available"] else INSUFFICIENT_DATA)
        if built["fundamentals"]["available"]:
            line("fundamentals", f"{built['fundamentals']['state']} "
                                 f"({', '.join(built['fundamentals']['data']['sections_computed'][:3])}...)")
        else:
            line("fundamentals", "not run for this horizon")
        tech = built["technicals"]["data"]
        if tech.get("vwap") is not None:
            line("VWAP", f"Rs {tech['vwap']:,.2f}")
        orb = tech.get("opening_range")
        if orb:
            line("opening range", f"{orb['low']:,.2f} - {orb['high']:,.2f} "
                                 f"({orb['width_pct']:.2f}%) {orb['position']}")
        line("elapsed", f"{elapsed:.2f}s")
        if built["warnings"]:
            print("      limitations:")
            for warning in built["warnings"][:3]:
                print(f"        - {warning}")
            if len(built["warnings"]) > 3:
                print(f"        ... and {len(built['warnings']) - 3} more")

    # ------------------------------------------------------------------
    # The refusal path, which is the part most worth seeing on real data.
    print(f"\n{'#' * 74}\n# REFUSAL: jobbing horizon fed DAILY bars\n{'#' * 74}")
    try:
        daily_bars = provider.get_history(symbol, interval="1d", period="1mo")
        refused = report.build_horizon_report(
            daily_bars, symbol, "NSE", hz.get_horizon("jobbing"),
            source=provider.name, quote=quote, interval="1d",
        )
        line("state", refused["state"])
        line("modules run", str(refused["modules_run"]))
        for problem in refused["feasibility"]["problems"]:
            print(f"    refused: {problem}")
        if refused["state"] == INSUFFICIENT_DATA and not refused["modules_run"]:
            line("ok", "correctly refused instead of producing a daily-bar answer")
        else:
            line("PROBLEM", "it should have refused")
            failures += 1
    except ProviderError as exc:
        line("daily bars", f"FAILED -> {exc.kind}")
    print()

    # Intraday feasibility inferred from the frame, with no interval stated.
    print(f"{'#' * 74}\n# INTERVAL INFERRED FROM THE DATA, NOT STATED\n{'#' * 74}")
    try:
        intraday_bars = provider.get_history(symbol, interval="15m", period="5d")
        inferred = report.build_horizon_report(
            intraday_bars, symbol, "NSE", hz.get_horizon("intraday"),
            source=provider.name, quote=quote,
        )
        line("inferred interval", report.infer_interval(intraday_bars))
        line("feasible", str(inferred["feasible"]))
        if inferred["feasible"]:
            line("bars", str(len(intraday_bars)))
            line("trend", inferred["trend"]["direction"])
        else:
            for problem in inferred["feasibility"]["problems"]:
                print(f"    refused: {problem}")
    except ProviderError as exc:
        line("intraday", f"FAILED -> {exc.kind}")
    print()

    # ------------------------------------------------------------------
    # Strategies against real data.
    print(f"{'#' * 74}\n# STRATEGIES ON REAL DATA\n{'#' * 74}")
    load_all()
    from engine.backtest import BacktestEngine

    for key in hz.available_horizons():
        horizon = hz.get_horizon(key)
        try:
            history = provider.get_history(symbol, interval=horizon.interval,
                                          period=horizon.history_period)
        except ProviderError as exc:
            line(horizon.name, f"no data -> {exc.kind}")
            continue
        if len(history) < 30:
            line(horizon.name, f"only {len(history)} bars - too few to run")
            continue

        try:
            strategy = strategy_for_horizon(key)
        except KeyError as exc:
            line(horizon.name, f"no strategy -> {exc}")
            failures += 1
            continue

        engine = BacktestEngine(initial_capital=100_000.0, max_position_pct=0.25)
        result = engine.run(history.copy(), strategy, symbol=symbol)
        trades = result.metrics.get("total_trades", 0)
        line(horizon.name,
             f"{strategy.name:<20} bars={len(history):<4} trades={trades:<3} "
             f"win={result.metrics.get('win_rate_pct', 0):.0f}% "
             f"return={result.metrics.get('total_return_pct', 0):+.1f}%")
        verdict = result.verdict()
        print(f"      verdict: {verdict}")
        if "guarantee" in verdict.lower() or "sure" in verdict.lower():
            line("PROBLEM", "verdict overclaims")
            failures += 1

    print()
    print(WIDE)
    if failures:
        print(f"  {failures} step(s) FAILED.")
    else:
        print("  Horizons and strategies work on real data.")
    print(WIDE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())