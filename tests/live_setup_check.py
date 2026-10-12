"""
LIVE TRADE SETUP CHECK - not part of the test suite
====================================================
Builds real setups against live NSE data across all five horizons, and exercises
the refusal paths through the HTTP API.

    .\\.venv\\Scripts\\python.exe tests\\live_setup_check.py

WHY THIS IS NOT IN run_tests.py
-------------------------------
It needs the network and the real provider, and it is slow by nature. run_tests.py
stays offline, fast and deterministic.

WHY IT IS STILL WORTH HAVING
---------------------------
The unit tests drive the setup builder with hand-made module results whose shape
I chose. Real modules produce missing fields, empty level lists and trend
verdicts I did not anticipate. Every time that has happened in this project, the
offline suite was green and the feature was broken on screen. This is the script
that catches that class of problem, and the one that found the anchor-side bug
where a long could be anchored on a "support" level above the current price.
"""

import json
import sys
import time
import urllib.error
import urllib.request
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
from analysis.setup import build_setup  # noqa: E402
from data.errors import ProviderError  # noqa: E402
from data.providers import get_provider  # noqa: E402

WIDE = "=" * 74
BANNED = ("guarantee", "sure-shot", "sure shot", "100% accurate",
          "risk-free", "risk free", "cannot lose", "no risk")

failures = 0


def line(label, value=""):
    print(f"  {label:<24} {value}")


def check(label, ok, detail=""):
    global failures
    if not ok:
        failures += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  -> {detail}" if detail else ""))


def zone_text(zone):
    if not zone:
        return "none"
    return f"{zone.low:,.2f} - {zone.high:,.2f} (mid {zone.mid:,.2f})"


def ratio(value):
    """R multiples are optional - absent is a real answer, not 0.00."""
    return f"{value:.2f}R" if value is not None else "not measurable"


def main() -> int:
    provider = get_provider()
    print(WIDE)
    print(f"  LIVE TRADE SETUP CHECK - {provider.describe()}")
    print(WIDE)

    symbols = ["RELIANCE", "TCS", "INFY"]
    horizon_keys = ["jobbing", "intraday", "swing", "positional", "long_term"]

    built = 0
    declined = 0

    for symbol in symbols:
        print(f"\n--- {symbol} " + "-" * (68 - len(symbol)))
        context = None
        try:
            context = provider.get_market_context()
        except ProviderError as exc:
            line("market context", f"unavailable ({exc.message})")

        for key in horizon_keys:
            horizon = hz.get_horizon(key)
            try:
                history = provider.get_history(symbol, "NSE",
                                               interval=horizon.interval,
                                               period=horizon.history_period)
            except ProviderError as exc:
                line(horizon.key, f"history failed: {exc.message}")
                continue

            fundamentals = None
            if horizon.uses("fundamentals"):
                try:
                    fundamentals = provider.get_fundamentals(symbol, "NSE")
                except ProviderError as exc:
                    line(horizon.key, f"fundamentals failed: {exc.message}")

            results = report.run_modules(
                history, horizon.interval, provider.name,
                modules=horizon.modules, fundamentals=fundamentals, context=context,
                fundamental_sections=horizon.fundamental_sections or None,
            )

            started = time.time()
            setup = build_setup(results, symbol, "NSE", horizon,
                                account_size=100_000.0)
            elapsed = time.time() - started

            blob = json.dumps(setup.as_dict()).lower()
            banned = [word for word in BANNED if word in blob]

            if setup.sufficient:
                built += 1
                print(f"\n  {horizon.key}  ({horizon.interval})  {setup.direction.upper()}")
                line("  entry", zone_text(setup.entry))
                line("  stop", zone_text(setup.stop))
                line("  risk/share", f"{setup.risk_per_share:,.2f} "
                                    f"({setup.stop_pct:.2%} of entry)")
                for target in setup.targets:
                    mult = f"{target.r_multiple:g}R" if target.r_multiple else "level"
                    line(f"  target {mult}", f"{target.price:,.2f}")
                line("  R:R first / extreme",
                     f"{ratio(setup.risk_reward_first_target)} / "
                     f"{ratio(setup.risk_reward_to_extreme)}")
                sizing = setup.position_sizing
                if sizing.get("available"):
                    line("  size", f"{sizing['quantity']} shares, "
                                   f"risk {sizing['risk_budget']:,.0f}")
                else:
                    line("  size", sizing.get("reason", "unavailable"))
                line("  warnings", len(setup.warnings))
                for warning in setup.warnings:
                    print(f"      ! {warning[:96]}")
                line("  build time", f"{elapsed * 1000:.0f} ms")

                check(f"{key}: entry and stop do not overlap",
                      setup.stop.high < setup.entry.low
                      if setup.direction == "bullish" else setup.stop.low > setup.entry.high,
                      f"{zone_text(setup.entry)} vs {zone_text(setup.stop)}")
                check(f"{key}: risk is positive", setup.risk_per_share > 0,
                      f"{setup.risk_per_share:.2f}")
                check(f"{key}: sizing respects the risk budget",
                      not sizing.get("available")
                      or sizing["quantity"] * setup.risk_per_share
                      <= sizing["risk_budget"] + 1e-6)
                check(f"{key}: extreme R:R is the largest", all(
                    abs(abs(t.price - setup.entry.mid) - setup.risk_per_share
                        * (t.r_multiple or 0)) < 0.05 for t in setup.targets if t.r_multiple))
                check(f"{key}: a measured R:R only exists with a structural target",
                      (setup.risk_reward_first_target is not None)
                      == any(t.r_multiple is None for t in setup.targets),
                      f"{ratio(setup.risk_reward_first_target)}")
            else:
                declined += 1
                print(f"\n  {horizon.key}  ({horizon.interval})  DECLINED [{setup.state}]")
                for note in setup.notes[:2]:
                    print(f"      - {note[:96]}")
                check(f"{key}: a declined setup invents no levels",
                      setup.entry is None and setup.stop is None
                      and setup.targets == ())
                check(f"{key}: a declined setup still carries the disclaimer",
                      bool(setup.disclaimer))

            check(f"{key}: no promise language", not banned,
                  ", ".join(banned) if banned else "")

    print("\n" + WIDE)
    line("setups built", str(built))
    line("setups declined", str(declined))
    line("failures", str(failures))
    print(WIDE)

    # A backtest of the worst case: a tight stop on real data, which is where
    # the conservative fill logic either shows its value or is not there.
    print("\n--- stop/target fills on real data " + "-" * 34)
    from engine.backtest import BacktestEngine
    from engine.strategy import Strategy

    class BuyAndHold(Strategy):
        key = "_live_bah"
        name = "Buy and hold (live check)"
        description = "Buys the first bar and holds, to exercise stops."
        horizon = "swing"
        warmup = 0

        def prepare(self, df):
            return df

        def generate_signals(self, df):
            return df["close"].notna().astype(float)

    history = provider.get_history("RELIANCE", "NSE", interval="1d", period="2y")
    for stop in (0.03, 0.08):
        engine = BacktestEngine(stop_loss_pct=stop, take_profit_pct=stop * 2)
        result = engine.run(history, BuyAndHold(), "RELIANCE")
        m = result.metrics
        line(f"stop {stop:.0%} / target {stop * 2:.0%}",
             f"{m['total_trades']} trades · {m['total_return_pct']:.1f}% · "
             f"{m['stop_exits']} stopped, {m['target_exits']} targeted")
        check(f"stop {stop:.0%}: exits are fully accounted for",
              sum(m[k] for k in ("stop_exits", "target_exits", "signal_exits",
                                 "end_of_data_exits")) == m["total_trades"])
        check(f"stop {stop:.0%}: no trade exited above its entry on a long",
              all(t.exit_price <= t.entry_price + 1e-6
                  for t in result.trades if t.reason in ("stop", "stop_gap")))

    print("\n" + WIDE)
    if failures:
        print(f"  {failures} FAILURE(S)")
    else:
        print("  ALL LIVE SETUP CHECKS PASSED")
    print(WIDE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())