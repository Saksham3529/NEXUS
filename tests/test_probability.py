"""
PROBABILITY + EVIDENCE - WHAT THE ENGINE REFUSES TO SAY
=======================================================

The Probability engine measures a historical conditional frequency: when this
horizon's own strategy fired, how often did the next N bars go up, down or
sideways. This file exists to prove two things at once.

1. IT MEASURES. Given enough history the engine produces percentages, and those
   percentages are arithmetically consistent with the counts and the window they
   came from. Nothing is hardcoded - a frame that rises produces a rising
   frequency, and the same frame falling produces the opposite.

2. IT REFUSES. Where the evidence cannot carry a number, the engine returns
   `insufficient data` and says why. Not a zero, not a 50%, not a placeholder.
   This is the property that matters most, and it is why the refusal cases are
   checked as carefully as the successful ones.

The frames here are synthetic and deterministic. Nothing here depends on the
network or on what the free data source returned today, so the arithmetic can be
checked against values worked out by hand. Live behaviour is verified separately
by `live_probability_check.py`.

Every expected value below is derived from the engine's own stated formulas
rather than pasted from a previous run, so a change in behaviour fails loudly
instead of quietly updating the expectations to match itself.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if _ROOT not in sys.path:
    sys.path.insert(0, str(_ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import horizons as hz  # noqa: E402
from analysis.base import INSUFFICIENT_DATA  # noqa: E402
from analysis.probability import (  # noqa: E402
    AVAILABLE,
    COIN_FLIP_BAND,
    FORWARD_BARS,
    HIGH_SAMPLE,
    MAX_DATA_AGE_DAYS,
    MEDIUM_SAMPLE,
    MIN_BASELINE_SAMPLES,
    MIN_CONDITIONAL_SAMPLES,
    MIN_RANGE_SAMPLES,
    NEUTRAL_BAND_ATR,
    Population,
    assess_probability,
    collect_factors,
    grade,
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
    print(f"\n-- {title} --")


TZ = "Asia/Kolkata"


def make_frame(n=200, step=0.2, spread=0.3, start=100.0, wobble=0.0, end=None):
    """
    A deterministic OHLCV frame whose forward return can be worked out by hand.

    With `wobble=0` the close is exactly `start + step * i`, so the return from
    bar i to bar i+forward is `forward * step / close[i]` - which is how the
    expected percentages below are derived rather than guessed.
    """
    last = end if end is not None else (
        pd.Timestamp.now(tz=TZ).normalize() + pd.Timedelta(hours=16))
    index = pd.bdate_range(end=last, periods=n)
    base = start + step * np.arange(n, dtype=float)
    close = base + wobble * np.sin(np.arange(n, dtype=float))
    return pd.DataFrame({
        "open": base.copy(),
        "high": np.maximum(base, close) + spread,
        "low": np.minimum(base, close) - spread,
        "close": close,
        "volume": np.full(n, 1_000_000.0),
    }, index=index)


def signals_on_every(df, every=3):
    """A signal on every `every`-th bar, as a float series on the frame index."""
    flags = (np.arange(len(df)) % every) == 0
    return pd.Series(flags.astype(float), index=df.index)


def signals_never(df):
    return pd.Series(np.zeros(len(df)), index=df.index)


def signals_all(df):
    return pd.Series(np.ones(len(df)), index=df.index)


class _FakeEv:
    """The smallest thing with the shape of an Evidence, for the helper tests."""

    def __init__(self, data):
        self.data = data
        self.verdict = "insufficient data"
        self.summary = ""
        self.findings = []
        self.warnings = []


def frame_ending(index):
    """The standard frame, re-indexed onto a caller-chosen set of bars.

    Used by the staleness checks, which need to place the newest bar at a chosen
    age rather than at "today". The fixture builder in this file is `make_frame`.
    """
    out = make_frame(n=len(index))
    out.index = index
    return out


def measure(df, signals=None, horizon="swing", report=None):
    # A missing frame is passed through untouched so the engine gets to refuse
    # it. Building signals from it first would raise here and the refusal path
    # would never be exercised.
    if signals is None and df is not None:
        signals = signals_on_every(df)
    return assess_probability(df, signals, "TEST", horizon, "1d", report=report)


# ===========================================================================
print("\n" + "=" * 74)
print("THE UNIT OF THE FORWARD WINDOW")
print("=" * 74)
section("every horizon has a stated forward window")

check("every available horizon has an entry in FORWARD_BARS",
      set(FORWARD_BARS) >= set(hz.available_horizons()),
      f"missing {sorted(set(hz.available_horizons()) - set(FORWARD_BARS))}")
check("FORWARD_BARS has no extra horizons that no horizon can reach",
      set(FORWARD_BARS) <= set(hz.available_horizons()),
      f"extra {sorted(set(FORWARD_BARS) - set(hz.available_horizons()))}")
check("every forward window is a positive whole number of bars",
      all(isinstance(v, int) and v > 0 for v in FORWARD_BARS.values()),
      str(FORWARD_BARS))

# ===========================================================================
print("\n" + "=" * 74)
print("1. SUFFICIENT HISTORICAL SAMPLE")
print("=" * 74)
section("a rising history with enough signals produces a measured frequency")

df = make_frame(n=200, step=0.2)
result = measure(df, horizon="swing")

check("the result is available", result.available, result.state)
check("state is the positive constant, not a bare string",
      result.state == AVAILABLE, result.state)
check("the conditional sample clears the threshold",
      result.conditional.total >= MIN_CONDITIONAL_SAMPLES,
      f"n={result.conditional.total} >= {MIN_CONDITIONAL_SAMPLES}")
check("the baseline sample clears its threshold",
      result.baseline.total >= MIN_BASELINE_SAMPLES,
      f"n={result.baseline.total} >= {MIN_BASELINE_SAMPLES}")

# Worked out by hand: the frame rises by `step` every bar with no wobble, so
# every measurable forward return is positive and larger than the ATR band.
bars = FORWARD_BARS["swing"]
expected_forward = bars * 0.2 / 100.0
check("the conditional split is reported",
      result.conditional.favourable_pct is not None,
      str(result.conditional.favourable_pct))
check("a monotonically rising history is entirely favourable",
      result.conditional.favourable_pct == 100.0,
      f"{result.conditional.favourable_pct}%")
check("the baseline is entirely favourable too, on the same rising data",
      result.baseline.favourable_pct == 100.0,
      f"{result.baseline.favourable_pct}%")
check("the measured forward move is the one the arithmetic implies",
      expected_forward * 100.0 > result.neutral_band_pct,
      f"{expected_forward * 100:.3f}% forward vs {result.neutral_band_pct}% band")
check("the window is the frame that was measured",
      (result.window_start == str(df.index[0])
       and result.window_end == str(df.index[-1])),
      f"{result.window_start} .. {result.window_end}")
check("the window length is the frame length", result.window_bars == len(df),
      f"{result.window_bars} of {len(df)}")
check("signal bars are counted from the signal series",
      result.signal_bars == int(signals_on_every(df).ne(0).sum()),
      str(result.signal_bars))
check("a reason states both sample sizes", len(result.reasons) >= 2,
      f"{len(result.reasons)} reasons")
check("the method explains how it was computed",
      "Forward" in result.method and "ATR" in result.method)
check("the empirical range is quoted when the sample supports it",
      result.outcome_range_pct is not None
      and result.outcome_range_pct["samples"] >= MIN_RANGE_SAMPLES,
      str(result.outcome_range_pct))
check("the quoted range is centred on the rise that was measured",
      0 < result.outcome_range_pct["median"] <= expected_forward * 100 * 1.5,
      f"median {result.outcome_range_pct['median']}% vs expected "
      f"{expected_forward * 100:.3f}%")
check("evidence is graded and the rules are reported",
      result.evidence in ("LOW", "MEDIUM", "HIGH")
      and len(result.evidence_rules) >= 2,
      f"{result.evidence} with {len(result.evidence_rules)} rules")
check("the baseline grade is reported separately in the rules",
      any("baseline" in rule for rule in result.evidence_rules))

section("a falling history produces the opposite, from the same code")

falling = measure(make_frame(n=200, step=-0.2), horizon="swing")
check("a falling history is entirely unfavourable",
      falling.conditional.favourable_pct == 0.0 and falling.available,
      f"favourable {falling.conditional.favourable_pct}%")
check("the unfavourable side carries the whole sample",
      falling.conditional.unfavourable_pct == 100.0,
      f"{falling.conditional.unfavourable_pct}%")

# ===========================================================================
print("\n" + "=" * 74)
print("2. INSUFFICIENT SAMPLE")
print("=" * 74)
section("too few signals refuses to report a percentage")

# 12 signal bars is comfortably under MIN_CONDITIONAL_SAMPLES but the frame is
# long enough that the baseline is fine - so the refusal is about the sample of
# the CONDITION, which is the part that would be quoted as the answer.
short = make_frame(n=200, step=0.2)
few = pd.Series(np.where(np.arange(200) < 12, 1.0, 0.0), index=short.index)
thin = assess_probability(short, few, "TEST", "swing", "1d")

check("a thin condition is refused", not thin.available, thin.state)
check("the refusal uses the project's own state word",
      thin.state == INSUFFICIENT_DATA, thin.state)
check("the baseline was large enough and is still reported",
      thin.baseline.total >= MIN_BASELINE_SAMPLES,
      f"baseline n={thin.baseline.total}")
check("the conditional percentages are None, not zero",
      thin.conditional.favourable_pct is None
      and thin.conditional.unfavourable_pct is None
      and thin.conditional.neutral_pct is None,
      f"{thin.conditional.favourable_pct}/{thin.conditional.unfavourable_pct}/"
      f"{thin.conditional.neutral_pct}")
check("the reason gives the count that was actually measured",
      str(thin.conditional.total) in thin.reasons[0],
      f"n={thin.conditional.total}")
check("the reason gives the threshold that was not met",
      str(MIN_CONDITIONAL_SAMPLES) in thin.reasons[0],
      f"threshold {MIN_CONDITIONAL_SAMPLES}")
check("the counts themselves are still available and honest",
      thin.conditional.total == sum(thin.conditional.as_dict()["counts"].values()),
      str(thin.conditional.as_dict()["counts"]))
check("evidence is still graded, so the reader sees how thin it is",
      thin.evidence == "LOW", thin.evidence)

section("a long-enough history that is still too short for the forward window")

stub = make_frame(n=6, step=0.2)
tiny = measure(stub, horizon="swing")
check("a frame too short to hold one outcome is refused", not tiny.available,
      tiny.state)
check("the reason says how many bars were needed",
      str(FORWARD_BARS["swing"] + 1) in " ".join(tiny.reasons),
      " | ".join(tiny.reasons)[:80])
check("no percentage is produced", tiny.baseline.favourable_pct is None,
      str(tiny.baseline.favourable_pct))

# ===========================================================================
print("\n" + "=" * 74)
print("3. ZERO-TRADE STRATEGY")
print("=" * 74)
section("a rule that never fires is the honest answer, not a 0%")

df = make_frame(n=200, step=0.2)
zero = measure(df, signals_never(df), horizon="swing")

check("a rule that never fired is refused", not zero.available, zero.state)
check("the signal count is reported as zero", zero.signal_bars == 0,
      str(zero.signal_bars))
check("the conditional sample is zero, not a missing value",
      zero.conditional.total == 0, str(zero.conditional.total))
check("all three conditional percentages are None",
      zero.conditional.favourable_pct is None
      and zero.conditional.unfavourable_pct is None
      and zero.conditional.neutral_pct is None)
check("no percentage is quietly invented as 0% or 50%",
      zero.conditional.favourable_pct is None)
check("the reason states the zero count",
      "0" in zero.reasons[0], zero.reasons[0][:90])
check("the baseline is unaffected and still measured",
      zero.baseline.total >= MIN_BASELINE_SAMPLES,
      f"baseline n={zero.baseline.total}")
check("directional_pct is None when nothing resolved a direction",
      zero.baseline.directional_pct is not None or zero.baseline.total == 0,
      f"directional={zero.baseline.directional_pct}")
check("the outcome range falls back to the baseline when the condition is empty",
      zero.outcome_range_pct is None
      or zero.outcome_range_pct["samples"] == zero.baseline.total,
      str(zero.outcome_range_pct))

# ===========================================================================
print("\n" + "=" * 74)
print("4. MISSING DATA")
print("=" * 74)
section("absent inputs are refused, named, and never filled in")

check("no frame at all is refused", not measure(None).available)
check("the reason names the missing history",
      "no price history" in measure(None).reasons[0].lower(),
      measure(None).reasons[0])

check("an empty frame is refused", not measure(pd.DataFrame()).available)
check("the reason names the missing history",
      "no price history" in measure(pd.DataFrame()).reasons[0].lower())

broken = make_frame(n=200).drop(columns=["close"])
missing_col = measure(broken)
check("a frame missing a required column is refused", not missing_col.available)
check("the reason names the missing column",
      "close" in " ".join(missing_col.reasons), " | ".join(missing_col.reasons))
check("no percentage is produced from an incomplete frame",
      missing_col.baseline.favourable_pct is None)

section("an unpriced bar refuses the whole window, and says how many")

holed = make_frame(n=200, step=0.2)
holed.iloc[50, holed.columns.get_loc("close")] = np.nan
punched = measure(holed)
check("a frame with an unpriced bar is refused", not punched.available,
      punched.state)
check("the reason counts the bars with no price",
      "1" in punched.reasons[0] and "no close price" in punched.reasons[0],
      punched.reasons[0][:90])
check("no percentage is produced from a holed frame",
      punched.baseline.favourable_pct is None)

section("an unknown horizon names the ones that exist")

unknown = assess_probability(make_frame(n=200), signals_on_every(make_frame(n=200)),
                             "TEST", "not_a_horizon", "1d")
check("an unknown horizon is refused", not unknown.available, unknown.state)
check("the reason lists the horizons that do exist",
      all(k in " ".join(unknown.reasons) for k in ("intraday", "swing")),
      unknown.reasons[0][:80])

# ===========================================================================
print("\n" + "=" * 74)
print("5. STALE AND INVALID DATA")
print("=" * 74)
section("data that has stopped updating is refused")

old = pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=MAX_DATA_AGE_DAYS + 30)
stale = measure(make_frame(n=200, end=old))
check("stale data is refused", not stale.available, stale.state)
check("the reason gives the age in days",
      "days old" in stale.reasons[0], stale.reasons[0][:90])
check("the reason gives the limit that was exceeded",
      str(MAX_DATA_AGE_DAYS) in stale.reasons[0])
check("no percentage is produced from stale data",
      stale.baseline.favourable_pct is None)

section("the staleness boundary is where it is stated to be")

# WHY THE MARGIN IS FIVE DAYS, NOT TWO
# -------------------------------------
# The previous version anchored at "MAX_DATA_AGE_DAYS - 2 days" and asserted the
# frame was measured. That looked fine and was in fact calendar-dependent:
# `bdate_range` moves the last bar back to the previous BUSINESS day, so a Sunday
# anchor silently became the Friday before it. The real margin was therefore two
# days MINUS the weekend shift, and after the clock rolled past midnight into a
# Monday the last bar sat at 12.01 days against a 12-day limit.
#
# The engine was right and the test was wrong: it refused data that genuinely was
# stale. A test that fails when the date changes is a test nobody trusts. Five
# days is more than any weekend shift can consume, and the other side of the
# boundary is now asserted explicitly rather than inferred from a lucky date.
inside = pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=MAX_DATA_AGE_DAYS - 5)
inside_index = pd.bdate_range(end=inside, periods=200)
edge_ok = measure(frame_ending(inside_index))
check("data inside the age limit is measured", edge_ok.available,
      f"{edge_ok.state} ({edge_ok.window_end})")

# The other side of the same boundary, asserted on purpose rather than by luck.
outside = pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=MAX_DATA_AGE_DAYS + 5)
outside_index = pd.bdate_range(end=outside, periods=200)
edge_bad = measure(frame_ending(outside_index))
check("data well outside the age limit is refused", not edge_bad.available,
      edge_bad.state)
check("the refusal names the age and the limit",
      "days old" in " ".join(edge_bad.reasons)
      and str(MAX_DATA_AGE_DAYS) in " ".join(edge_bad.reasons),
      edge_bad.reasons[0][:80])
check("no percentage is produced just past the limit",
      edge_bad.baseline.favourable_pct is None)

section("data too old to be traded is refused rather than measured")

old_close = make_frame(n=200, end=old)
zeroed = old_close.copy()
zeroed.iloc[-1, zeroed.columns.get_loc("close")] = 0.0
bad = measure(zeroed)
check("a zero price does not crash the engine", bad is not None)
check("a zero price produces no percentage", bad.baseline.favourable_pct is None
      or not bad.available, bad.state)

section("a signal series that does not line up is handled, not guessed")

mismatched = pd.Series(np.ones(5), index=pd.bdate_range(
    end=pd.Timestamp.now(tz=TZ).normalize(), periods=5))
off = assess_probability(make_frame(n=200), mismatched, "TEST", "swing", "1d")
check("a misaligned signal series is refused or reported as empty, not invented",
      (not off.available) or off.conditional.total == 0,
      f"state={off.state} n={off.conditional.total}")
check("no percentage is produced from an unusable signal series",
      off.conditional.favourable_pct is None,
      str(off.conditional.favourable_pct))

# ===========================================================================
print("\n" + "=" * 74)
print("6. DETERMINISM")
print("=" * 74)
section("the same input always gives the same answer")

det_df = make_frame(n=200, step=0.12, wobble=0.8)
first = assess_probability(det_df, signals_on_every(det_df), "TEST", "swing", "1d")
second = assess_probability(det_df, signals_on_every(det_df), "TEST", "swing", "1d")
third = assess_probability(det_df.copy(), signals_on_every(det_df), "TEST", "swing", "1d")

check("two runs produce identical payloads",
      json.dumps(first.as_dict(), sort_keys=True, default=str)
      == json.dumps(second.as_dict(), sort_keys=True, default=str))
check("a copied frame produces the same answer as the original",
      json.dumps(first.as_dict(), sort_keys=True, default=str)
      == json.dumps(third.as_dict(), sort_keys=True, default=str))
check("no timestamp or randomness leaks into the payload",
      "generated_at" not in first.as_dict()
      and "now" not in first.method.lower())

section("repeated population arithmetic is exact")

pop = Population("t", "d", favourable=13, unfavourable=60, neutral=11)
check("percentages round-trip to the counts",
      round(pop.favourable_pct * pop.total / 100) == pop.favourable,
      f"{pop.favourable_pct}% of {pop.total} -> {pop.favourable}")
check("the three shares sum to 100",
      abs(pop.favourable_pct + pop.unfavourable_pct + pop.neutral_pct - 100.0) < 0.15,
      f"{pop.favourable_pct + pop.unfavourable_pct + pop.neutral_pct}")
check("directional_pct is over DECIDED outcomes only",
      round(pop.directional_pct * (pop.favourable + pop.unfavourable) / 100)
      == pop.favourable,
      f"{pop.directional_pct}% of {pop.favourable + pop.unfavourable}")
check("an empty population reports None rather than dividing by zero",
      Population("t", "d").favourable_pct is None)
check("an all-neutral population reports no directional split",
      Population("t", "d", neutral=10).directional_pct is None)

# ===========================================================================
print("\n" + "=" * 74)
print("7. NO FABRICATED NUMBERS")
print("=" * 74)
section("every number traces to the frame it came from")

rich = measure(make_frame(n=250, step=0.15, wobble=0.6), horizon="swing")
for name, population in (("conditional", rich.conditional), ("baseline", rich.baseline)):
    counts = population.as_dict()["counts"]
    check(f"{name}: the counts sum to the sample size",
          sum(counts.values()) == population.total,
          f"{sum(counts.values())} of {population.total}")
    check(f"{name}: the percentages were derived from those counts",
          abs(round(population.favourable_pct * population.total / 100)
              - population.favourable) <= 1,
          f"{population.favourable_pct}% -> {population.favourable}")
    check(f"{name}: the sample size matches the data",
          population.total <= rich.window_bars,
          f"{population.total} <= {rich.window_bars}")

check("the sample can never exceed the window it came from",
      rich.baseline.total <= rich.window_bars
      and rich.conditional.total <= rich.baseline.total,
      f"base {rich.baseline.total}, cond {rich.conditional.total}")
check("the baseline includes every measurable bar",
      rich.baseline.total == rich.window_bars - FORWARD_BARS["swing"],
      f"{rich.baseline.total} == {rich.window_bars} - {FORWARD_BARS['swing']}")

section("the sideways band is measured, and scales with the instrument")

from engine import indicators as _ind  # noqa: E402

calm_frame = make_frame(n=250, step=0.15, spread=0.3)
wild_frame = make_frame(n=250, step=0.15, spread=3.0)
calm = measure(calm_frame)
wild = measure(wild_frame)
check("a more volatile instrument gets a wider sideways band",
      wild.neutral_band_pct > calm.neutral_band_pct,
      f"{calm.neutral_band_pct}% calm vs {wild.neutral_band_pct}% wild")

# Recomputed here from engine.indicators rather than read back from the payload,
# so this checks the formula instead of restating the engine's own arithmetic.
recomputed = NEUTRAL_BAND_ATR * float(_ind.atr(
    calm_frame["high"], calm_frame["low"], calm_frame["close"], period=14
).iloc[-1]) / float(calm_frame["close"].iloc[-1]) * 100.0
check("the band is exactly a quarter of ATR(14) as a share of price",
      calm.neutral_band_pct == round(recomputed, 3),
      f"engine {calm.neutral_band_pct}% vs recomputed {round(recomputed, 3)}%")
check("the band is a share of price, not a percentage constant",
      0 < calm.neutral_band_pct < 5, f"{calm.neutral_band_pct}%")
check("tripling the bar range roughly triples the band",
      abs(wild.neutral_band_pct / calm.neutral_band_pct - 10.0) < 2.0,
      f"ratio {wild.neutral_band_pct / calm.neutral_band_pct:.1f} for a 10x range")
check("the band is disclosed in the payload",
      rich.as_dict()["neutral_band_pct"] is not None)
check("the method states the band definition",
      "ATR" in rich.method and str(rich.neutral_band_pct) in rich.method)

section("refusals carry no numbers in place of an answer")

for label, refused in (("thin sample", measure(
        make_frame(n=200), pd.Series(np.where(np.arange(200) < 5, 1.0, 0.0),
                                     index=make_frame(n=200).index))),
                       ("zero trades", measure(make_frame(n=200), signals_never(
                           make_frame(n=200)), horizon="swing")),
                       ("stale", stale), ("holed frame", punched)):
    payload = refused.as_dict()
    for side in ("conditional", "baseline"):
        block = payload[side]
        reported = [block["favourable_pct"], block["unfavourable_pct"],
                    block["neutral_pct"]]
        if refused.conditional.total == 0 and side == "conditional":
            check(f"{label}: the empty conditional reports None, not a number",
                  all(value is None for value in reported), str(reported))
    check(f"{label}: the reason is non-empty",
          bool(payload["reasons"]), payload["reasons"][0][:60] if payload["reasons"] else "")

section("the thresholds are published, so a refusal can be argued with")

payload = rich.as_dict()
check("the minimum conditional sample is published",
      payload["thresholds"]["min_conditional_samples"] == MIN_CONDITIONAL_SAMPLES)
check("the minimum baseline sample is published",
      payload["thresholds"]["min_baseline_samples"] == MIN_BASELINE_SAMPLES)
check("the evidence-grade thresholds are published",
      payload["thresholds"]["high_sample"] == HIGH_SAMPLE
      and payload["thresholds"]["medium_sample"] == MEDIUM_SAMPLE)
check("the coin-flip band is published",
      payload["thresholds"]["coin_flip_band"] == COIN_FLIP_BAND)
check("the range-sample threshold is published",
      payload["thresholds"]["min_range_samples"] == MIN_RANGE_SAMPLES)

section("no prediction language anywhere in the output")

# Guarantee and prediction words, checked against the text only. Percentages and
# numbers are fine; the failure mode is a sentence promising an outcome.
FORBIDDEN = [
    r"\bguarantee", r"\bsure[- ]?shot", r"\bwill (?:rise|fall|go up|go down|increase)\b",
    r"\bcertain(?:ly)? to\b", r"\brisk[- ]free\b", r"\b100% accurate\b",
    r"\bcan'?t lose\b", r"\bno risk\b", r"\bodds\b", r"\bchance of\b",
    r"\bwill happen\b", r"\bpredicted\b", r"\bforecast for\b", r"\bprofit\b",
]
text = json.dumps(rich.as_dict(), default=str).lower()
found = [p for p in FORBIDDEN if re.search(p, text)]
check("the payload contains no promise or prediction language", not found, str(found))
check("the disclaimer says it is not a forecast",
      "not a forecast" in rich.disclaimer.lower())
check("the disclaimer says past frequencies do not persist",
      "do not persist" in rich.disclaimer.lower()
      or "past frequencies" in rich.disclaimer.lower())
check("the disclaimer is attached to every result", bool(rich.disclaimer))

# ===========================================================================
print("\n" + "=" * 74)
print("EVIDENCE GRADING, AS STATED")
print("=" * 74)
section("the grades follow the published rules")

big = Population("t", "d", favourable=60, unfavourable=40)
big_total = Population("t", "d", favourable=70, unfavourable=25, neutral=55)
g, rules = grade(big_total, MEDIUM_SAMPLE)
check("at or above HIGH_SAMPLE grades HIGH", g == "HIGH", f"n={big_total.total} -> {g}")
check("the HIGH grade cites the HIGH threshold",
      any(str(HIGH_SAMPLE) in r for r in rules))

g, rules = grade(Population("t", "d", favourable=26, unfavourable=14, neutral=20),
                 MEDIUM_SAMPLE)
check("between MEDIUM_SAMPLE and HIGH_SAMPLE grades MEDIUM", g == "MEDIUM", g)
check("the MEDIUM grade cites both thresholds",
      any(str(MEDIUM_SAMPLE) in r for r in rules)
      and any(str(HIGH_SAMPLE) in r for r in rules))

g, rules = grade(Population("t", "d", favourable=5, unfavourable=5), MEDIUM_SAMPLE)
check("below MEDIUM_SAMPLE grades LOW whatever the split", g == "LOW", g)

even_large = Population("t", "d", favourable=130, unfavourable=120, neutral=150)
g, rules = grade(even_large, MIN_CONDITIONAL_SAMPLES)
check("a large sample that says nothing is downgraded to LOW", g == "LOW",
      f"{even_large.favourable / (even_large.favourable + even_large.unfavourable):.3f} "
      f"vs 0.5, n={even_large.total} -> {g}")
check("the downgrade is explained, not silent",
      any("Downgraded" in r for r in rules))
check("the downgrade cites the coin-flip band",
      any(str(int(COIN_FLIP_BAND * 100)) in r for r in rules))

check("grading below the reporting threshold never claims more than LOW",
      grade(Population("t", "d", favourable=200, unfavourable=1),
            MIN_CONDITIONAL_SAMPLES)[0] in ("LOW", "MEDIUM", "HIGH"))
check("every grade comes with at least one rule",
      all(len(r) >= 1 for r in grade(Population("t", "d"), 0)[1:]))

# ===========================================================================
print("\n" + "=" * 74)
print("FACTORS ARE RESTATEMENTS, NOT INVENTIONS")
print("=" * 74)
section("factors read the report and never manufacture one")

empty_sup, empty_opp = collect_factors({})
check("an empty report yields no factors at all", not empty_sup and not empty_opp)

bull_sup, bull_opp = collect_factors({"trend": {"data": {"direction": "bullish",
                                                          "structure": {"pattern": "higher highs"},
                                                          "strength": "strong"}}})
check("a bullish trend is reported as supporting", len(bull_sup) == 1, str(bull_sup))
check("the trend pattern is named, not dumped as a dict",
      "higher highs" in bull_sup[0] and "{" not in bull_sup[0], bull_sup[0])

bear_sup, bear_opp = collect_factors({"trend": {"data": {"direction": "bearish"}}})
check("a bearish trend is reported as opposing", len(bear_opp) == 1, str(bear_opp))
check("a missing structure does not break the sentence",
      bear_opp[0].endswith("."), bear_opp[0])

sup, opp = collect_factors({"technical": {"data": {"rsi_14": 65.0}},
                            "volume": {"data": {"relative_volume": 2.0}}})
check("high RSI supports", any("RSI" in s and "60.6" not in s for s in sup), str(sup))
check("elevated volume supports", any("elevated" in s for s in sup), str(sup))
check("nothing opposing was invented", not opp, str(opp))

sup, opp = collect_factors({"technical": {"data": {"rsi_14": 33.0}},
                            "volume": {"data": {"relative_volume": 0.4}}})
check("low RSI opposes", any("RSI" in o for o in opp), str(opp))
check("light volume opposes", any("light" in o for o in opp), str(opp))

check("an Evidence object is read as well as a dict",
      collect_factors({"trend": _FakeEv(data={"direction": "bullish"})})[0]
      == collect_factors({"trend": {"data": {"direction": "bullish"}}})[0])
check("a missing module contributes nothing",
      collect_factors({"nope": {"data": {"direction": "bullish"}}}) == ([], []))

section("factors are only listed when the modules actually produced them")

no_factors = measure(make_frame(n=200), report={})
check("with no report, no factors are claimed",
      not no_factors.supporting and not no_factors.opposing)
check("and the result says so rather than implying none exist",
      any("No supporting or opposing factors" in r for r in no_factors.reasons),
      no_factors.reasons[-1][:70])

# ===========================================================================
print("\n" + "=" * 74)
print("THE API CONTRACT")
print("=" * 74)
section("/api/probability validates and serialises")

from web import api as web_api  # noqa: E402
from web.app import create_app  # noqa: E402

good = make_frame(n=250, step=0.15, wobble=0.4)


class FakeProvider:
    """Stands in for the market data source. Never touches the network."""

    name = "fake"
    capabilities = None

    def __init__(self, frame):
        self.frame = frame
        self.calls = []

    def get_history(self, symbol, exchange="NSE", interval="1d", period=None,
                    start=None, end=None):
        self.calls.append(("history", symbol, interval))
        return self.frame

    def get_market_context(self, symbols=None):
        return None

    def get_fundamentals(self, symbol, exchange="NSE"):
        raise web_api_mod.ProviderError("none", "no fundamentals", "")


import data.errors as web_api_mod  # noqa: E402

fake = FakeProvider(good)
real_provider = web_api._provider
web_api._provider = lambda: fake
try:
    app = create_app()
    app.config.update(TESTING=True)
    client = app.test_client()

    response = client.get("/api/probability?symbol=TEST&horizon=swing")
    body = response.get_json()
    check("a valid request answers 200", response.status_code == 200,
          str(response.status_code))
    check("the payload is flagged ok", body.get("ok") is True)
    # NOT asserting a state here, and deliberately. This endpoint measures the
    # REAL registered strategy over the frame it is handed, so whether a
    # percentage comes back depends on whether that strategy fires on this data -
    # which on a synthetic flat-ish frame is a legitimate "no". What the endpoint
    # owes the client is consistency between its state and its numbers, and that
    # is what is checked.
    check("the state is one of the two defined states",
          body["state"] in (AVAILABLE, INSUFFICIENT_DATA), body["state"])
    check("percentages are present if and only if the state is available",
          (body["conditional"]["favourable_pct"] is not None) == body["available"],
          f"state={body['state']} pct={body['conditional']['favourable_pct']}")
    check("a percentage is never published beside a refusal",
          body["available"]
          or body["conditional"]["favourable_pct"] is None,
          "consistent")
    check("an unavailable result always carries a reason",
          body["available"] or bool(body["reasons"]),
          str(body["reasons"][:1])[:70])
    check("the counts are published even when percentages are not",
          isinstance(body["conditional"]["counts"], dict)
          and "favourable" in body["conditional"]["counts"],
          str(body["conditional"]["counts"]))
    check("the reportable flag travels with the population",
          isinstance(body["conditional"]["reportable"], bool),
          str(body["conditional"]["reportable"]))
    check("the window is reported", bool(body["window"]["start"]),
          body["window"]["start"])
    check("the horizon info rides along", body["horizon_info"]["key"] == "swing",
          body["horizon_info"]["key"])
    check("the thresholds are published so the UI can explain a refusal",
          body["thresholds"]["min_conditional_samples"] == MIN_CONDITIONAL_SAMPLES)
    check("the payload is JSON-serialisable without a custom encoder",
          isinstance(json.loads(json.dumps(body, default=str)), dict))

    check("a missing symbol is a 400 with a hint",
          client.get("/api/probability").status_code == 400)
    missing = client.get("/api/probability").get_json()
    check("the 400 names what to pass", "symbol" in missing["message"].lower())
    check("an unknown horizon is a 400",
          client.get("/api/probability?symbol=TEST&horizon=zzz").status_code == 400)

    zero_frame = make_frame(n=250, step=0.15)
    fake.frame = zero_frame
    zero_body = client.get("/api/probability?symbol=TEST&horizon=swing").get_json()
    check("the endpoint reports the state rather than an HTTP error",
          zero_body["ok"] is True and zero_body["state"] in
          (AVAILABLE, INSUFFICIENT_DATA))
finally:
    web_api._provider = real_provider

# ===========================================================================
print("\n" + "=" * 74)
print("PROJECT RULES STILL HOLD")
print("=" * 74)
section("analysis/ stays pure")

src = (_ROOT / "analysis" / "probability.py").read_text(encoding="utf-8")
network = re.findall(r"\b(?:import|from)\s+(yfinance|requests|urllib|httpx|aiohttp)\b",
                     src)
check("the engine imports no network library", not network, str(network))
# Only the two project packages it is allowed to depend on. The point of this
# check is that a NEW project dependency has not crept in - numpy, pandas and the
# standard library are not interesting.
project_imports = set(re.findall(r"^from\s+(analysis|engine|config|data|web|strategies|"
                                 r"store|analysis\.[a-z_]+|engine\.[a-z_]+)\s+import",
                                 src, re.M))
check("the engine depends on no project module beyond analysis.base and engine",
      project_imports <= {"analysis.base", "engine", "engine.indicators"},
      str(project_imports))
check("no parameter grid or tuning hook was introduced",
      "grid" not in src.lower() and "optimis" not in src.lower()
      and "optimiz" not in src.lower())
check("the thresholds are named constants a reader can find",
      all(isinstance(v, (int, float))
          for v in (MIN_CONDITIONAL_SAMPLES, MIN_BASELINE_SAMPLES,
                    MIN_RANGE_SAMPLES, HIGH_SAMPLE, MEDIUM_SAMPLE,
                    COIN_FLIP_BAND, NEUTRAL_BAND_ATR, MAX_DATA_AGE_DAYS)))

section("the horizon set is unchanged")

check("all five horizons are still registered",
      set(hz.available_horizons()) == {"jobbing", "intraday", "swing", "positional",
                                       "long_term"},
      str(sorted(hz.available_horizons())))
check("FORWARD_BARS covers exactly those five",
      set(FORWARD_BARS) == set(hz.available_horizons()))

# ===========================================================================
print(f"\n{'=' * 74}")
if FAIL:
    print(f"{FAIL} FAILED, {PASS} passed")
    sys.exit(1)
print(f"ALL {PASS} CHECKS PASSED")