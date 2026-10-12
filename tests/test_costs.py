"""
Verify the Indian cost model against hand-computed numbers.

These are not "does it run" tests. Each expected value below was calculated by
hand from the published rates, because a cost model that is silently wrong
invalidates every backtest result in the project.
"""
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

# Put the PROJECT ROOT on sys.path so `data` and `engine` resolve. Python
# otherwise puts only tests/ there, which makes this file fail with
# "No module named 'data'" when run directly. `run_tests.py` handles this for
# the whole suite; this keeps a single file runnable on its own, which is what
# happens when you press Run in VS Code.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from data.costs import calculate_costs, round_trip_cost_pct  # noqa: E402

PASS, FAIL = 0, 0


def check(label, got, want, tol=0.01):
    global PASS, FAIL
    if abs(got - want) <= tol:
        PASS += 1
        print(f"  PASS  {label:<44} {got:>10.4f}")
    else:
        FAIL += 1
        print(f"  FAIL  {label:<44} {got:>10.4f}  expected {want:.4f}")


V = 100_000.0  # Rs 1,00,000 trade value

print("\n=== DELIVERY, BUY side (Rs 1,00,000) ===")
# STT buy delivery      = 0
# brokerage             = 0        (waived, BROKERAGE_CAP_DELIVERY = 0)
# exchange              = 100000 * 0.0000297 = 2.97
# SEBI                  = 100000 * 0.000001  = 0.10
# stamp duty (buy)      = 100000 * 0.00015   = 15.00
# GST                   = (0 + 2.97 + 0.10) * 0.18 = 0.5526
buy = calculate_costs(V, "buy", "delivery")
check("exchange charge", buy.exchange, 2.97)
check("SEBI charge", buy.sebi, 0.10)
check("stamp duty (delivery buy)", buy.stamp_duty, 15.00)
check("brokerage (waived on delivery)", buy.brokerage, 0.0)
check("STT (none on delivery buy)", buy.stt, 0.0)
check("GST (not on STT or stamp)", buy.gst, 0.5526)
check("charges total (slippage excluded)", buy.charges, 18.6226)
check("all-in total (incl slippage)", buy.all_in, 118.6226)

print("\n=== DELIVERY, SELL side (Rs 1,00,000) ===")
# STT sell delivery = 100000 * 0.001 = 100.00
# stamp duty        = 0
sell = calculate_costs(V, "sell", "delivery")
check("STT (delivery sell only)", sell.stt, 100.00)
check("stamp duty (never on sell)", sell.stamp_duty, 0.0)
check("brokerage", sell.brokerage, 0.0)
check("exchange charge", sell.exchange, 2.97)
check("SEBI charge", sell.sebi, 0.10)
check("GST", sell.gst, 0.5526)
check("charges total (slippage excluded)", sell.charges, 103.6226)

print("\n=== INTRADAY, BUY side (Rs 1,00,000) ===")
# STT intraday both sides = 100000 * 0.00025 = 25.00
# brokerage = min(0.03% of 100000 = 30, cap 20) = 20.00
# stamp     = 100000 * 0.00003 = 3.00
ib = calculate_costs(V, "buy", "intraday")
check("STT (intraday, both sides)", ib.stt, 25.00)
check("brokerage (capped at Rs 20)", ib.brokerage, 20.00)
check("stamp duty (intraday buy)", ib.stamp_duty, 3.00)
check("exchange charge", ib.exchange, 2.97)
check("SEBI charge", ib.sebi, 0.10)
check("GST", ib.gst, (20 + 2.97 + 0.10) * 0.18)

print("\n=== brokerage cap actually binds ===")
# A small order must be capped: 0.03% of Rs 5,000 = Rs 1.50, under the cap.
small = calculate_costs(5_000.0, "buy", "intraday")
check("brokerage on Rs 5,000 (< cap)", small.brokerage, 1.50)

print("\n=== round trip sanity ===")
rt_del = round_trip_cost_pct("delivery")
rt_intra = round_trip_cost_pct("intraday")
print(f"  delivery round trip : {rt_del * 100:.4f}% of trade value")
print(f"  intraday round trip : {rt_intra * 100:.4f}% of trade value")
# delivery: (18.6226 + 103.6226) / 100000 = 0.12225%
check("delivery round trip pct", rt_del, 0.0012225, tol=1e-6)
# The asymmetry matters: delivery is ~3.7x more expensive to exit than enter.
if rt_del > 0.0005:
    PASS += 1
    print(f"  PASS  delivery cost is meaningfully > 0 ({rt_del * 100:.3f}%)")
else:
    FAIL += 1
    print("  FAIL  delivery cost suspiciously low")

print("\n=== input validation ===")
try:
    calculate_costs(V, "hold")
    FAIL += 1
    print("  FAIL  invalid side was not rejected")
except ValueError:
    PASS += 1
    print("  PASS  invalid side rejected with ValueError")

try:
    calculate_costs(-1.0, "buy")
    FAIL += 1
    print("  FAIL  negative value was not rejected")
except ValueError:
    PASS += 1
    print("  PASS  negative value rejected with ValueError")

try:
    calculate_costs("100000", "buy")
    FAIL += 1
    print("  FAIL  non-numeric value was not rejected")
except TypeError:
    PASS += 1
    print("  PASS  non-numeric value rejected with TypeError")

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)