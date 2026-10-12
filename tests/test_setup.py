"""
TRADE SETUP TESTS
=================

The setup module is the part of NEXUS most able to mislead a user, because it
produces numbers that look like instructions. These tests therefore check two
separate things, and both matter:

1. **Arithmetic** - are the entry, stop, targets and sizing internally
   consistent? A stop above the entry, or a quantity that exceeds the risk
   budget, is just a wrong number.
2. **Restraint** - does it refuse when the data does not support a scenario,
   and does the language stay inside what is actually known?

The second group is the larger one on purpose. A module that always produces a
setup would pass every arithmetic test and still be useless.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from analysis.base import (  # noqa: E402
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    MIXED,
    DataQuality,
    Evidence,
)
from analysis.horizons import get_horizon  # noqa: E402
from analysis.setup import DISCLAIMER, Zone, build_setup  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


# ---------------------------------------------------------------------------
# Builders for module results
# ---------------------------------------------------------------------------
def ev(module, verdict="available", **data) -> Evidence:
    """A sufficient Evidence carrying the given data dict."""
    return Evidence(module=module, verdict=verdict, summary="test",
                    data=data, quality=DataQuality(bars=200, usable_bars=180,
                                                   required_bars=50, interval="1d"))


def levels(supports, resistances) -> dict:
    """Support/resistance data in the shape the module actually emits.

    `support` is ordered nearest-first descending, `resistance` nearest-first
    ascending - matching analysis/support_resistance.py. Getting this order
    wrong in a test would test a case that never occurs.
    """
    return {
        "support": [{"price": p} for p in sorted(supports, reverse=True)],
        "resistance": [{"price": p} for p in sorted(resistances)],
        "nearest_support": max(supports) if supports else None,
        "nearest_resistance": min(resistances) if resistances else None,
        "price": 100.0,
    }


def bullish_results(price=100.0, atr=2.0, supports=(96.0,), resistances=(108.0, 115.0)):
    return {
        "trend": ev("trend", direction=BULLISH, structure={"pattern": "higher highs"}),
        "technical": ev("technical", price=price, atr_14=atr, atr_pct=atr / price * 100),
        "support_resistance": ev("support_resistance", **levels(supports, resistances)),
        "volume": ev("volume", relative_volume=1.1),
        "market_context": ev("market_context", direction=BULLISH,
                             alignment_with_stock="aligned"),
        "risk": ev("risk", gap_behaviour={"available": True, "max_down_gap_pct": -1.5},
                   liquidity="normal", volatility_regime="normal"),
    }


def bearish_results(price=100.0, atr=2.0, supports=(92.0, 85.0), resistances=(104.0,)):
    return {
        "trend": ev("trend", direction=BEARISH, structure={"pattern": "lower lows"}),
        "technical": ev("technical", price=price, atr_14=atr, atr_pct=atr / price * 100),
        "support_resistance": ev("support_resistance", **levels(supports, resistances)),
        "volume": ev("volume", relative_volume=0.9),
        "market_context": ev("market_context", direction=BEARISH,
                             alignment_with_stock="aligned"),
        "risk": ev("risk", gap_behaviour={"available": True, "max_down_gap_pct": -1.0},
                   liquidity="normal", volatility_regime="normal"),
    }


SWING = get_horizon("swing")


# ===========================================================================
# 1. RESTRAINT - refusing when the data does not support a scenario
# ===========================================================================
print("\n-- restraint: when NEXUS must decline --")

s = build_setup(bullish_results(), "TEST", "NSE", SWING)
check("a well-formed setup is produced when the inputs support one", s.sufficient,
      f"{s.direction}, entry {s.entry.low:.2f}-{s.entry.high:.2f}")

s = build_setup({}, "TEST", "NSE", SWING)
check("no modules at all -> insufficient data", not s.sufficient, s.state)
check("the refusal names its reason", bool(s.notes) and len(s.notes[0]) > 20,
      s.notes[0][:70] if s.notes else "(none)")
check("the refusal invents no price levels",
      s.entry is None and s.stop is None and s.targets == ())

# A mixed trend has no direction to set up. Guessing one is the failure mode.
r = bullish_results()
r["trend"] = ev("trend", direction=MIXED)
s = build_setup(r, "TEST", "NSE", SWING)
check("a mixed trend refuses rather than picking a side", not s.sufficient, s.state)
check("the mixed refusal says why", "disagree" in s.notes[0].lower()
      or "unresolved" in s.notes[0].lower(), s.notes[0][:70])

# No ATR means no justifiable stop distance.
r = bullish_results()
r["technical"] = ev("technical", price=100.0)          # atr_14 absent
s = build_setup(r, "TEST", "NSE", SWING)
check("no ATR -> insufficient data", not s.sufficient, s.state)
check("the no-ATR refusal explains a stop needs volatility",
      "volatility" in s.notes[0].lower() or "atr" in s.notes[0].lower(),
      s.notes[0][:70])

# No structure means nothing to anchor an entry or stop to.
r = bullish_results()
r["support_resistance"] = ev("support_resistance", **levels((), (108.0,)))
s = build_setup(r, "TEST", "NSE", SWING)
check("a long with no support below price refuses", not s.sufficient, s.state)

r = bearish_results()
r["support_resistance"] = ev("support_resistance", **levels((92.0,), ()))
s = build_setup(r, "TEST", "NSE", SWING)
check("a short with no resistance above price refuses", not s.sufficient, s.state)

# The module itself reporting insufficient data must propagate, not be ignored.
r = bullish_results()
r["support_resistance"] = Evidence(module="support_resistance",
                                   verdict=INSUFFICIENT_DATA,
                                   quality=DataQuality(bars=20, usable_bars=0,
                                                       required_bars=50))
s = build_setup(r, "TEST", "NSE", SWING)
check("an upstream insufficient-data verdict propagates", not s.sufficient, s.state)

# A "support" ABOVE the current price is not support - price has already broken
# through it. Anchoring a long there would place the entry above the market.
r = bullish_results()
r["support_resistance"] = ev("support_resistance", **levels((104.0,), (110.0,)))
s = build_setup(r, "TEST", "NSE", SWING)
check("a long anchored on a support ABOVE price refuses", not s.sufficient, s.state)

r = bearish_results()
r["support_resistance"] = ev("support_resistance", **levels((88.0,), (96.0,)))
s = build_setup(r, "TEST", "NSE", SWING)
check("a short anchored on a resistance BELOW price refuses", not s.sufficient, s.state)


# ===========================================================================
# 2. ARITHMETIC - a long setup must be internally consistent
# ===========================================================================
print("\n-- arithmetic: long setup --")

s = build_setup(bullish_results(), "RELIANCE", "NSE", SWING)
check("the entry is a band, not a point", s.entry.high > s.entry.low,
      f"{s.entry.low:.2f} - {s.entry.high:.2f}")
check("the stop sits below the entry for a long",
      s.stop.high < s.entry.low, f"stop {s.stop.low:.2f}-{s.stop.high:.2f} vs "
      f"entry {s.entry.low:.2f}-{s.entry.high:.2f}")
check("the stop clears the support level rather than sitting on it",
      s.stop.high < max(bullish_results()["support_resistance"].data["support"],
                        key=lambda l: l["price"])["price"])
check("the entry and stop zones never overlap",
      s.stop.high < s.entry.low,
      f"stop.high {s.stop.high:.2f} vs entry.low {s.entry.low:.2f}")
check("risk per share spans the whole setup, worst case",
      abs(s.risk_per_share - (s.entry.high - s.stop.low)) < 0.01,
      f"{s.risk_per_share:.2f} (entry.high {s.entry.high:.2f} - stop.low {s.stop.low:.2f})")
check("worst-case risk is never smaller than the midpoint distance",
      s.risk_per_share > abs(s.entry.mid - s.stop.mid),
      f"{s.risk_per_share:.2f} vs midpoint {abs(s.entry.mid - s.stop.mid):.2f}")
check("stop_pct is the stop distance as a fraction of entry",
      abs(s.stop_pct - s.risk_per_share / s.entry.mid) < 0.0001,
      f"{s.stop_pct:.4f}")
check("the stop distance is a sensible fraction of price",
      0.004 <= s.stop_pct <= 0.15, f"{s.stop_pct:.2%}")
check("the stop scales with ATR, not with price",
      abs(s.risk_per_share / 2.0 - 1.1) < 0.001,
      f"{s.risk_per_share / 2.0:.2f} x ATR")

print("\n-- targets --")
check("targets were produced", len(s.targets) >= 2, f"{len(s.targets)} targets")
structural = [t for t in s.targets if t.label == "Structural resistance"]
r_ladder = [t for t in s.targets if t.r_multiple is not None]
check("structural targets come first", bool(structural) and s.targets[0] is structural[0],
      s.targets[0].label)
check("structural targets carry no invented R multiple",
      all(t.r_multiple is None for t in structural))
check("every structural target is above the entry",
      all(t.price > s.entry.mid for t in structural),
      ", ".join(f"{t.price:.2f}" for t in structural))
check("structural targets are ordered nearest first",
      [t.price for t in structural] == sorted(t.price for t in structural))
check("the R ladder offers 1R, 2R and 3R",
      sorted(t.r_multiple for t in r_ladder) == [1.0, 2.0, 3.0])
check("every R target sits exactly N x risk from the entry",
      all(abs(abs(t.price - s.entry.mid) - t.r_multiple * s.risk_per_share) < 0.02
          for t in r_ladder),
      ", ".join(f"{t.r_multiple:g}R={t.price:.2f}" for t in r_ladder))

# A level between the entry and the current price is still real overhead
# resistance for a pullback entry - it must not be discarded just because price
# has already traded through it on the way up.
rp = bullish_results(price=100.0, supports=(90.0,), resistances=(93.0, 108.0))
sp = build_setup(rp, "TEST", "NSE", SWING)
check("a level between entry and price is kept as a target",
      any(abs(t.price - 93.0) < 0.01 for t in sp.targets),
      ", ".join(f"{t.label}={t.price:.2f}" for t in sp.targets))

print("\n-- risk/reward --")
check("risk/reward is computed to the FIRST structural target",
      abs(s.risk_reward_first_target
          - abs(s.targets[0].price - s.entry.mid) / s.risk_per_share) < 0.01,
      f"{s.risk_reward_first_target:.2f}")
check("risk/reward to the extreme target is reported separately",
      s.risk_reward_to_extreme > s.risk_reward_first_target,
      f"{s.risk_reward_first_target:.2f} -> {s.risk_reward_to_extreme:.2f}")

# With no structural target there is no measured R:R. Falling back to the 1R
# line would report a figure that is 1R by definition and says nothing here.
rn = bullish_results(supports=(96.0,), resistances=(101.0, 102.0))
sn = build_setup(rn, "TEST", "NSE", SWING)
no_structural = [t for t in sn.targets if t.r_multiple is None
                 and t.price < sn.entry.mid]
if no_structural:
    check("a structural target below the entry is not offered on a long",
          False, ", ".join(f"{t.price:.2f}" for t in no_structural))
else:
    check("a target below the entry is never offered on a long", True)

rnostruct = bullish_results(supports=(96.0,), resistances=())
snostruct = build_setup(rnostruct, "TEST", "NSE", SWING)
check("a setup with no structural target has no measured R:R",
      snostruct.sufficient and snostruct.risk_reward_first_target is None,
      f"{snostruct.risk_reward_first_target}")
check("that absence is stated rather than filled with 1R",
      any("no measured risk/reward" in w for w in snostruct.warnings),
      next((w for w in snostruct.warnings if "measured" in w), "(none)")[:90])
check("the R ladder is still offered, clearly as arithmetic",
      any(t.r_multiple is not None for t in snostruct.targets))
check("the extreme R:R is still computed from the ladder",
      snostruct.risk_reward_to_extreme is not None
      and abs(snostruct.risk_reward_to_extreme - 3.0) < 0.01,
      f"{snostruct.risk_reward_to_extreme:.2f}")

# A target closer than the risk is a bad setup and must say so. This needs a
# wide stop and a nearby resistance: with a 0.6-ATR stop the geometry otherwise
# pushes the first target well past 1R.
r = bullish_results(price=100.0, atr=8.0, supports=(90.0,), resistances=(93.0, 108.0))
s2 = build_setup(r, "TEST", "NSE", SWING)
check("that setup really does have a sub-1R first target",
      s2.sufficient and s2.risk_reward_first_target < 1.0,
      f"{s2.risk_reward_first_target:.2f}R" if s2.sufficient else s2.state)
check("a first target inside 1R is flagged",
      any("does not pay" in w for w in s2.warnings),
      next((w for w in s2.warnings if "does not pay" in w), "(no warning)")[:90])


# ===========================================================================
# 3. ARITHMETIC - position sizing
# ===========================================================================
print("\n-- position sizing --")

s = build_setup(bullish_results(), "TEST", "NSE", SWING,
                account_size=100_000.0, risk_pct=0.01)
ps = s.position_sizing
check("sizing is available", ps.get("available") is True, str(ps.get("quantity")))
check("the risk budget is account size x risk pct",
      abs(ps["risk_budget"] - 1_000.0) < 0.01, f"Rs {ps['risk_budget']:,.2f}")
check("the quantity never exceeds the risk budget",
      ps["quantity"] * s.risk_per_share <= ps["risk_budget"] + 1e-6,
      f"{ps['quantity']} x {s.risk_per_share:.2f} = "
      f"Rs {ps['quantity'] * s.risk_per_share:,.2f}")
check("the quantity is a whole number of shares",
      isinstance(ps["quantity"], int))
check("one more share WOULD exceed the budget",
      (ps["quantity"] + 1) * s.risk_per_share > ps["risk_budget"])
check("sizing carries its own caveat",
      "gap" in ps.get("caveat", "").lower() and "brokerage" in ps.get("caveat", "").lower())

# A wider stop must produce a smaller position. That is the entire point of
# deriving size from the stop rather than picking a round number.
wide = build_setup(bullish_results(atr=4.0, supports=(88.0,)), "TEST", "NSE", SWING)
narrow = build_setup(bullish_results(atr=0.6, supports=(99.0,)), "TEST", "NSE", SWING)
check("a wider stop produces a smaller position",
      wide.position_sizing["quantity"] < narrow.position_sizing["quantity"],
      f"wide {wide.position_sizing['quantity']} vs "
      f"narrow {narrow.position_sizing['quantity']}")

tiny = build_setup(bullish_results(), "TEST", "NSE", SWING,
                   account_size=200.0, risk_pct=0.005)
check("a budget too small for one share says so instead of rounding up",
      tiny.position_sizing.get("available") is False,
      tiny.position_sizing.get("reason", "")[:70])

zero = build_setup(bullish_results(), "TEST", "NSE", SWING, account_size=0.0)
check("a zero account size is refused, not divided by",
      zero.position_sizing.get("available") is False)


# ===========================================================================
# 4. A SHORT SETUP, AND THE INDIAN MARKET REALITY OF SHORTING
# ===========================================================================
print("\n-- short setup --")

s = build_setup(bearish_results(), "TEST", "NSE", SWING)
check("a bearish trend produces a short scenario", s.sufficient and s.direction == BEARISH,
      s.direction)
check("the stop sits above the entry for a short",
      s.stop.low > s.entry.high,
      f"stop {s.stop.low:.2f}-{s.stop.high:.2f} vs entry {s.entry.low:.2f}-{s.entry.high:.2f}")
check("every short target sits below the entry",
      all(t.price < s.entry.mid for t in s.targets),
      ", ".join(f"{t.price:.2f}" for t in s.targets))
check("a short warns that delivery shorting is restricted",
      any("short" in w.lower() and ("delivery" in w.lower() or "intraday" in w.lower())
          for w in s.warnings),
      next((w for w in s.warnings if "short" in w.lower()), "(none)")[:80])
check("a short also carries the caveat in its notes",
      any("short" in n.lower() for n in s.notes))
check("the short's R ladder runs DOWNWARD from entry",
      all(t.price < s.entry.mid for t in s.targets if t.r_multiple is not None))


# ===========================================================================
# 5. RISK WARNINGS DRAWN FROM MEASURED BEHAVIOUR
# ===========================================================================
print("\n-- stop warnings --")

r = bullish_results()
r["risk"] = ev("risk", gap_behaviour={"available": True, "max_down_gap_pct": -9.0},
               liquidity="normal", volatility_regime="normal")
s = build_setup(r, "TEST", "NSE", SWING)
check("a gap larger than the daily range is called out",
      any("gap" in w.lower() and "9" in w for w in s.warnings),
      next((w for w in s.warnings if "gap" in w.lower()), "(none)")[:90])

r = bullish_results()
r["risk"] = ev("risk", gap_behaviour={"available": True, "max_down_gap_pct": -0.5},
               liquidity="thin", volatility_regime="very high")
s = build_setup(r, "TEST", "NSE", SWING)
check("thin liquidity warns that the exit price may not be achievable",
      any("liquidity" in w.lower() for w in s.warnings))
check("a high volatility regime warns a normal stop gets hit",
      any("volatility" in w.lower() for w in s.warnings))
check("no gap warning is raised when gaps are smaller than the range",
      not any("larger than its average" in w for w in s.warnings))

r = bullish_results()
r["risk"] = Evidence(module="risk", verdict=INSUFFICIENT_DATA)
s = build_setup(r, "TEST", "NSE", SWING)
check("a missing risk module does not stop the setup, and invents no warning",
      s.sufficient and not any("gap" in w.lower() for w in s.warnings))


# ===========================================================================
# 6. VALIDITY AND INVALIDATION
# ===========================================================================
print("\n-- validity and invalidation --")

s = build_setup(bullish_results(), "TEST", "NSE", SWING)
check("validity conditions were produced", len(s.validity) >= 2, f"{len(s.validity)}")
check("the trend structure is quoted as a condition",
      any("higher highs" in v for v in s.validity))
check("volume participation is named as a condition",
      any("volume" in v.lower() for v in s.validity))
check("the entry zone itself is a condition",
      any("entry" in v.lower() or "zone" in v.lower() for v in s.validity))

r = bullish_results()
r["market_context"] = ev("market_context", direction=BEARISH, alignment_with_stock="against")
s2 = build_setup(r, "TEST", "NSE", SWING)
check("a counter-trend setup flags itself as counter-trend",
      any("COUNTER-TREND" in v for v in s2.validity),
      next((v for v in s2.validity if "COUNTER" in v), "(none)")[:80])

check("invalidation names the stop zone",
      any("stop zone" in i for i in s.invalidation))
check("invalidation covers the gap case",
      any("gap" in i.lower() for i in s.invalidation))
check("invalidation covers liquidity",
      any("liquidity" in i.lower() for i in s.invalidation))


# ===========================================================================
# 7. THE HONESTY CONTRACT
# ===========================================================================
print("\n-- honesty contract --")

BANNED = re.compile(
    r"\b(guarantee[ds]?|sure[- ]?shot|100% accurate|risk[- ]?free|"
    r"can'?t lose|no[- ]?risk|assured|certain(?:ly)? (?:profit|win)|"
    r"guaranteed returns?)\b",
    re.IGNORECASE,
)

payload = s.as_dict()
blob = json.dumps(payload).lower()
check("the serialised setup contains no banned promise language",
      BANNED.search(blob) is None, BANNED.search(blob).group(0) if BANNED.search(blob) else "")

short_blob = json.dumps(
    build_setup(bearish_results(), "TEST", "NSE", SWING).as_dict()).lower()
check("the short setup is equally free of promise language",
      BANNED.search(short_blob) is None,
      BANNED.search(short_blob).group(0) if BANNED.search(short_blob) else "")

check("every setup carries the disclaimer", payload["disclaimer"] == DISCLAIMER)
check("the disclaimer says it is not a recommendation",
      "not a recommendation" in DISCLAIMER.lower())
check("the disclaimer says a stop can fill below its level",
      "gap" in DISCLAIMER.lower())
check("targets are described as levels, not forecasts",
      "not forecasts" in DISCLAIMER.lower())

check("an insufficient setup still carries the disclaimer",
      "disclaimer" in build_setup({}, "T", "NSE", SWING).as_dict())
check("insufficient is reported as its own flag",
      build_setup({}, "T", "NSE", SWING).as_dict()["available"] is False)


# ===========================================================================
# 8. Serialisation and shape stability
# ===========================================================================
print("\n-- serialisation --")

d = s.as_dict()
check("the payload is JSON-serialisable", isinstance(json.dumps(d), str))
check("every level is a band with low and high",
      all(k in d["entry"] for k in ("low", "high", "mid", "rationale", "label")))
check("every target carries a rationale",
      all(t["rationale"] for t in d["targets"]))
check("an R multiple is null rather than missing for structural targets",
      all("r_multiple" in t for t in d["targets"]))
check("the horizon is echoed back", d["horizon"] == SWING.key, d["horizon"])
check("quality travels with the setup",
      "bars" in d["quality"] and "interval" in d["quality"])

# The web layer and the UI depend on these keys existing even on refusal.
empty = build_setup({}, "TEST", "NSE", SWING).as_dict()
for key in ("entry", "stop", "targets", "risk_per_share", "risk_reward_first_target",
            "position_sizing", "validity", "invalidation", "warnings", "notes"):
    check(f"'{key}' is present even when there is no setup", key in empty)


# ===========================================================================
# 9. Zone maths
# ===========================================================================
print("\n-- Zone --")

z = Zone(label="t", low=10.0, high=14.0, rationale="r")
check("a zone's mid is its midpoint", abs(z.mid - 12.0) < 1e-9, f"{z.mid}")
check("a zone is never inverted by construction", z.low <= z.high)


print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)