"""
LIVE ANALYSIS CHECK - not part of the test suite
================================================
Runs the Phase 2 analysis engine against real NSE data.

    .\\.venv\\Scripts\\python.exe tests\\live_analysis_check.py

Complements `live_check.py`, which verifies the data layer. This one verifies
that the modules produce sensible readings on real, messy price history rather
than on the clean synthetic ramps the unit tests use - because real data has
gaps, flat sessions and regime changes that a straight line never has.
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

from analysis import report  # noqa: E402
from analysis.base import INSUFFICIENT_DATA  # noqa: E402
from data.errors import ProviderError  # noqa: E402
from data.providers import get_provider  # noqa: E402

WIDE = "=" * 72


def line(label, value=""):
    print(f"  {label:<26} {value}")


def section(title):
    print(f"\n{title}\n{'-' * len(title)}")


def show(report_dict, indent="  "):
    trend = report_dict["trend"]
    print(f"{indent}TREND          {trend['direction']}  "
          f"(confidence {trend['confidence']}, {trend['strength']}, "
          f"structure: {trend['structure']})")
    print(f"{indent}MOMENTUM      {report_dict['momentum']['state']}  "
          f"({report_dict['momentum']['detail']})")

    tech = report_dict["technicals"]
    if tech["available"]:
        d = tech["data"]
        rsi = d.get("rsi_14")
        print(f"{indent}RSI(14)        {rsi:.1f}" if rsi is not None else f"{indent}RSI(14)        n/a")
        print(f"{indent}ATR%           {d.get('atr_pct'):.2f}" if d.get("atr_pct") is not None
              else f"{indent}ATR%           n/a")
        print(f"{indent}Bollinger pos. {next((f['state'] for f in tech['findings'] if f['label'] == 'Bollinger'), 'n/a')}")
        if d.get("vwap") is not None:
            print(f"{indent}VWAP           {d['vwap']:,.2f}")
    else:
        print(f"{indent}TECHNICALS     {INSUFFICIENT_DATA}")

    vol = report_dict["volume"]
    if vol["available"]:
        d = vol["data"]
        rv = d.get("relative_volume")
        print(f"{indent}Rel. volume    {rv:.2f}x" if rv is not None else f"{indent}Rel. volume    n/a")
        print(f"{indent}OBV / liquidity {d.get('obv_direction')} / {d.get('liquidity')}")
        if d.get("divergence"):
            print(f"{indent}DIVERGENCE     {d['divergence']}")
    else:
        print(f"{indent}VOLUME         {INSUFFICIENT_DATA}")

    lvl = report_dict["levels"]
    if lvl["available"]:
        d = lvl["data"]
        print(f"{indent}S / R          {d.get('nearest_support')} / {d.get('nearest_resistance')}  "
              f"({lvl['state']})")
    else:
        print(f"{indent}S / R          {INSUFFICIENT_DATA}")

    can = report_dict["candlestick"]
    if can["available"] and can["data"].get("patterns"):
        head = can["data"]["headline"]
        status = next((p["status"] for p in can["data"]["patterns"] if p["name"] == head), "n/a")
        print(f"{indent}CANDLE         {head} ({status})")
    elif can["available"]:
        print(f"{indent}CANDLE         none detected")
    else:
        print(f"{indent}CANDLE         {INSUFFICIENT_DATA}")

    risk = report_dict["risk"]
    if risk["available"]:
        d = risk["data"]
        drawdown = d.get("max_drawdown_pct")
        drawdown_text = f"{drawdown:.1f}%" if drawdown is not None else "n/a"
        print(f"{indent}RISK           {risk['state']}  (vol {d.get('volatility_regime')}, "
              f"maxDD {drawdown_text}, liquidity {d.get('liquidity')})")
    else:
        print(f"{indent}RISK           {INSUFFICIENT_DATA}")

    ctx = report_dict["market_context"]
    if ctx["available"]:
        for alias, blob in ctx["data"]["indices"].items():
            print(f"{indent}{alias:<16} {blob['last']:,.2f} ({blob['change_pct']:+.2f}%)  {blob['trend']}")
        print(f"{indent}Stock vs mkt   {ctx['data'].get('alignment_with_stock')}")
    else:
        print(f"{indent}MARKET         {INSUFFICIENT_DATA}")

    fund = report_dict["fundamentals"]
    if fund["available"]:
        print(f"{indent}FUNDAMENTALS   {fund['state']}  "
              f"({fund['data'].get('coverage_pct')}% coverage, "
              f"+{len(fund['data'].get('positives', []))} / -{len(fund['data'].get('negatives', []))})")
    else:
        print(f"{indent}FUNDAMENTALS   {INSUFFICIENT_DATA} "
              f"({fund['data'].get('coverage_pct', 0)}% coverage)")

    ev = report_dict["evidence_summary"]
    print(f"{indent}EVIDENCE       {ev['read']}")
    for item in ev["supporting"][:4]:
        print(f"{indent}  + {item}")
    for item in ev["conflicting"][:4]:
        print(f"{indent}  - {item}")


def main() -> int:
    provider = get_provider()
    print(WIDE)
    print(f"  LIVE ANALYSIS CHECK - {provider.describe()}")
    print(WIDE)

    failures = 0
    symbols = ["RELIANCE", "TCS", "INFY", "HDFCBANK"]

    # Market context fetched once; it is the same for every symbol.
    try:
        context = provider.get_market_context()
    except ProviderError as exc:
        print(f"  market context unavailable -> {exc.kind}")
        context = None
        failures += 1

    for symbol in symbols:
        section(f"[{symbol}] daily")
        started = time.perf_counter()
        try:
            quote = provider.get_quote(symbol)
            history = provider.get_history(symbol, interval="1d", period="1y")
            fundamentals = provider.get_fundamentals(symbol)
        except ProviderError as exc:
            failures += 1
            line(symbol, f"FAILED -> {exc.kind}: {exc.message}")
            continue

        built = report.build_report(
            history, symbol, "NSE", "1d", source=provider.name,
            quote=quote, fundamentals=fundamentals, context=context,
        )
        elapsed = time.perf_counter() - started

        line("price", f"Rs {quote.price:,.2f}  ({quote.change_pct:+.2f}%)" if quote.change_pct is not None
             else f"Rs {quote.price:,.2f}")
        line("bars", f"{len(history)}")
        print()
        show(built)
        line("modules run", ", ".join(built["modules_run"]))
        line("elapsed", f"{elapsed:.2f}s")

        if built["warnings"]:
            print("\n  WARNINGS")
            for warning in built["warnings"][:6]:
                print(f"    ! {warning}")
            if len(built["warnings"]) > 6:
                print(f"    ... and {len(built['warnings']) - 6} more")
        print()

    # --- Intraday, which is where VWAP becomes available -------------------
    section("[RELIANCE] 15-minute intraday")
    try:
        intraday = provider.get_history("RELIANCE", interval="15m", period="5d")
        line("bars", f"{len(intraday)}  {intraday.index[0]} -> {intraday.index[-1]}")
        built_intra = report.build_report(intraday, "RELIANCE", "NSE", "15m",
                                          source=provider.name, context=context)
        vwap = built_intra["technicals"]["data"].get("vwap")
        line("VWAP available", f"Rs {vwap:,.2f}" if vwap is not None else "no (expected on sparse data)")
        line("ATR% intraday", f"{built_intra['technicals']['data'].get('atr_pct'):.3f}"
             if built_intra["technicals"]["data"].get("atr_pct") is not None else "n/a")
        line("risk", built_intra["risk"]["state"])
        notes = built_intra["technicals"]["quality"]["notes"]
        line("data notes", "; ".join(notes) if notes else "none")
    except ProviderError as exc:
        failures += 1
        line("intraday", f"FAILED -> {exc.kind}: {exc.message}")
    print()

    # --- Insufficient data must not crash or invent ------------------------
    section("[short history] must report INSUFFICIENT DATA")
    try:
        full = provider.get_history("TCS", interval="1d", period="1y")
        stub = full.tail(15)
        built_stub = report.build_report(stub, "TCS", "NSE", "1d", source=provider.name)
        line("15 bars -> technicals", built_stub["technicals"]["state"])
        line("15 bars -> trend", built_stub["trend"]["direction"])
        line("15 bars -> S/R", built_stub["levels"]["state"])
        line("15 bars -> risk", built_stub["risk"]["state"])
        if built_stub["technicals"]["state"] != INSUFFICIENT_DATA:
            failures += 1
            line("PROBLEM", "technical analysis answered from 15 bars - it must refuse")
        else:
            line("ok", "refused, as it should")
        line("still has a price", str(built_stub["quote"]["price"]))
    except ProviderError as exc:
        failures += 1
        line("short history", f"FAILED -> {exc.kind}")
    print()

    print(WIDE)
    if failures:
        print(f"  {failures} step(s) FAILED.")
    else:
        print("  Analysis engine works on real data.")
    print(WIDE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())