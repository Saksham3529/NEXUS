"""
LIVE NETWORK CHECK - not part of the test suite
================================================
Verifies the provider against the real yfinance endpoint. Run manually:

    .\\.venv\\Scripts\\python.exe tests\\live_check.py

Separated from `run_tests.py` on purpose. A suite that depends on a third-party
endpoint fails when that endpoint rate-limits, goes down, or changes shape, and
then the failure says nothing about NEXUS. This file is for confirming the real
path works; the suite is for proving the logic is right.

It is also deliberately read-mostly: a couple of quotes, one history pull, one
fundamentals call, one market-context call. Enough to prove the plumbing, not
enough to earn a rate limit.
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

from data.errors import ProviderError  # noqa: E402
from data.providers import get_provider  # noqa: E402

WIDE = "=" * 70


def line(label, value):
    print(f"  {label:<24} {value}")


def main() -> int:
    provider = get_provider()
    print(WIDE)
    print(f"  LIVE CHECK - provider: {provider.describe()}")
    print(WIDE)

    failures = 0

    # -- Quotes -----------------------------------------------------------
    print("\n[1] Quotes (NSE + BSE + index)")
    for symbol, exchange in [("RELIANCE", "NSE"), ("TCS", "NSE"), ("INFY", "BSE"), ("NIFTY", "NSE")]:
        started = time.perf_counter()
        try:
            quote = provider.get_quote(symbol, exchange)
            elapsed = time.perf_counter() - started
            change = "n/a" if quote.change is None else f"{quote.change:+.2f} ({quote.change_pct:+.2f}%)"
            line(f"{symbol} [{exchange}]", f"Rs {quote.price:>12,.2f}   chg {change:>22}   ({elapsed:.2f}s)")
            line("  as_of / state", f"{quote.as_of}  session={quote.market_state}  stale={quote.is_stale}")
        except ProviderError as exc:
            failures += 1
            line(f"{symbol} [{exchange}]", f"FAILED -> {exc.kind}: {exc.message}")
        print()

    # -- History ----------------------------------------------------------
    print("[2] History")
    for symbol, interval, period in [("RELIANCE", "1d", "1y"), ("TCS", "1d", "3mo")]:
        started = time.perf_counter()
        try:
            frame = provider.get_history(symbol, interval=interval, period=period)
            elapsed = time.perf_counter() - started
            line(f"{symbol} {interval} {period}",
                 f"{len(frame):>5} rows  {frame.index[0].date()} -> {frame.index[-1].date()}  ({elapsed:.2f}s)")
            line("  columns", str(list(frame.columns)))
            line("  last close", f"{float(frame['close'].iloc[-1]):,.2f}")
        except ProviderError as exc:
            failures += 1
            line(f"{symbol} {interval}", f"FAILED -> {exc.kind}: {exc.message}")
        print()

    # -- Indicators over real data ---------------------------------------
    print("[3] Existing indicator engine against real data")
    try:
        frame = provider.get_history("RELIANCE", interval="1d", period="2y")
        from engine import indicators

        frame = indicators.add_all(frame)
        row = frame.iloc[-1]
        line("rows with indicators", f"{int(frame['close'].notna().sum())} of {len(frame)}")
        line("RSI(14)", f"{float(row['rsi_14']):.2f}")
        line("MACD / signal", f"{float(row['macd']):.3f} / {float(row['macd_signal']):.3f}")
        line("SMA20 / SMA50", f"{float(row['sma_20']):,.2f} / {float(row['sma_50']):,.2f}")
        line("ATR(14)", f"{float(row['atr_14']):,.2f}  ({indicators.atr_percent(frame['atr_14'], frame['close']).iloc[-1]:.2f}% of price)")
        line("Bollinger upper", f"{float(row['bb_upper']):,.2f}")
    except Exception as exc:  # noqa: BLE001
        failures += 1
        line("indicators", f"FAILED -> {type(exc).__name__}: {exc}")
    print()

    # -- Fundamentals -----------------------------------------------------
    print("[4] Fundamentals (the honesty check)")
    for symbol in ["RELIANCE", "TCS"]:
        try:
            fundamentals = provider.get_fundamentals(symbol)
            line(f"{symbol} coverage", f"{fundamentals.coverage_pct():.0f}%  "
                                      f"({len(fundamentals.available_fields())} available, "
                                      f"{len(fundamentals.missing_fields())} missing)")
            for name in ("revenue", "net_profit", "eps", "pe_ratio", "pb_ratio",
                         "roe_pct", "roce_pct", "debt_to_equity",
                         "operating_margin_pct", "dividend_yield_pct", "sector"):
                metric = getattr(fundamentals, name)
                if metric.available:
                    period = f" [{metric.period}]" if metric.period else ""
                    if metric.is_numeric:
                        rendered = f"{metric.value:,.4f}{period}"
                    else:
                        rendered = f"{str(metric.value)[:58]}{period}"
                    line(f"  {name}", rendered)
                else:
                    line(f"  {name}", "MISSING (reported as absent, not zero)")
            missing = fundamentals.missing_fields()
            line("  missing list", ", ".join(missing[:8]) + (" ..." if len(missing) > 8 else ""))
        except ProviderError as exc:
            failures += 1
            line(f"{symbol} fundamentals", f"FAILED -> {exc.kind}: {exc.message}")
        print()

    # -- Market context ---------------------------------------------------
    print("[5] Market context")
    try:
        context = provider.get_market_context()
        for alias, snapshot in context.indices.items():
            change = "n/a" if snapshot.change_pct is None else f"{snapshot.change_pct:+.2f}%"
            line(alias, f"{snapshot.name}  {snapshot.last:,.2f}  ({change})  trend={snapshot.trend}")
        for note in context.notes:
            line("note", note)
        line("usable", str(context.is_usable))
    except ProviderError as exc:
        failures += 1
        line("market context", f"FAILED -> {exc.kind}: {exc.message}")
    print()

    # -- Cache ------------------------------------------------------------
    print("[6] Cache")
    from data.cache import get_cache

    cache = get_cache()
    line("stats", str(cache.stats()))
    started = time.perf_counter()
    provider.get_quote("RELIANCE")
    line("cached quote re-fetch", f"{time.perf_counter() - started:.3f}s (should be near-instant)")
    print()

    # -- Error handling ---------------------------------------------------
    print("[7] Graceful failure")
    for bad in ["NOT_A_REAL_TICKER_XYZ", "ZZZZZZZZZZ", "TATAMOTORS"]:
        try:
            provider.get_history(bad, interval="1d", period="5d")
            line(f"{bad}", "UNEXPECTEDLY SUCCEEDED")
            failures += 1
        except ProviderError as exc:
            line(f"{bad}", f"handled -> {exc.kind}")
            if exc.hint:
                line("  hint", exc.hint)
    # A symbol with no company record must be reported as such, not scored as a
    # company that happens to publish no financials.
    try:
        provider.get_fundamentals("TATAMOTORS")
        line("no-record symbol", "UNEXPECTEDLY SUCCEEDED")
        failures += 1
    except ProviderError as exc:
        line("no-record (fundamentals)", f"handled -> {exc.kind}")
    print()

    print(WIDE)
    if failures:
        print(f"  {failures} step(s) FAILED. See above for which.")
    else:
        print("  All live checks completed. The data path works end to end.")
    print(WIDE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())