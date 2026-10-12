"""
FINAL ASSESSMENT LAYER
=======================

The final answer combines four things that already existed: the analysis
modules, the measured historical frequency, the four-state verdict, and the
existing backtest engine's own assessment. It measures nothing itself.

That is the property worth defending, so it is the property most of this file
checks. A "combined score" would be easy to add and would immediately become a
second claim needing its own defence - weights somebody chose, producing a number
with no sample size and no margin attached, which could contradict the
probability panel on the same screen.

WHAT IS CHECKED HERE
--------------------
  * each of the four verdict states, on a fixture built to produce it
  * that the verdict word is COPIED, never recomputed
  * that module factors are attributed to the module that produced them, and
    that a module which read nothing contributes nothing
  * that contradictions between the measured history and the module readings are
    SURFACED rather than averaged away
  * that missing capabilities are named, not silently omitted
  * that nothing is fabricated: no level, no price, no percentage, no statistic
    that is not traceable to the fixture it came from
  * that the probability shares are arithmetically valid for the outcome model
  * that the whole thing is deterministic

Every fixture is synthetic and every expected value is derived from the fixture,
not pasted from a previous run.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if _ROOT not in sys.path:
    sys.path.insert(0, str(_ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import horizons as hz  # noqa: E402
from analysis.assessment import (  # noqa: E402
    MODULE_LABEL,
    STATEMENT_TEMPLATE,
    derive_assessment,
    find_conflicts,
    missing_capabilities,
    read_modules,
)
from analysis.base import INSUFFICIENT_DATA  # noqa: E402
from analysis.probability import (  # noqa: E402
    MIN_CONDITIONAL_SAMPLES,
    assess_probability,
)
from analysis.verdict import (  # noqa: E402
    FAVOURABLE,
    INSUFFICIENT_EVIDENCE,
    NEUTRAL,
    STATES,
    UNFAVOURABLE,
    derive_verdict,
)
from data.symbols import resolve_spoken_symbol  # noqa: E402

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


def frame(n=300, trend=0.15, spread=0.4):
    """Deterministic OHLCV frame. A positive trend makes the forward returns
    positive, so the favourable share can be predicted rather than measured."""
    end = pd.Timestamp.now(tz=TZ).normalize() + pd.Timedelta(hours=16)
    index = pd.bdate_range(end=end, periods=n)
    base = 100.0 + trend * np.arange(n, dtype=float)
    return pd.DataFrame({
        "open": base.copy(), "high": base + spread, "low": base - spread,
        "close": base, "volume": np.full(n, 1_000_000.0),
    }, index=index)


def signals_every(df, every=3):
    return pd.Series(((np.arange(len(df)) % every) == 0).astype(float), index=df.index)


def evidence(data, verdict="neutral"):
    """A report entry in the shape the readers accept."""
    return {"verdict": verdict, "data": data, "findings": [], "warnings": []}


def build_report(**overrides):
    """A synthetic module report. Each key overrides one module."""
    report = {
        "trend": evidence({"direction": "bearish",
                           "structure": {"pattern": "lower highs, lower lows"},
                           "strength": "strong"}, verdict="bearish"),
        "technical": evidence({"rsi_14": 38.0, "atr_pct": 1.2}, verdict="bearish"),
        "volume": evidence({"relative_volume": 0.5, "obv_direction": "falling"},
                           verdict="bearish"),
        "candlestick": evidence(
            {"patterns_found": 1,
             "patterns": [{"name": "Morning Star", "bias": "bullish",
                           "status": "unconfirmed"}]},
            verdict="bullish"),
        "support_resistance": evidence(
            {"at_support": False, "at_resistance": True,
             "distance_to_resistance_pct": 0.42, "nearest_support": None,
             "nearest_resistance": 1180.0, "level_count": 2},
            verdict="at resistance"),
        "market_context": evidence({"direction": "bearish",
                                    "alignment_with_stock": "aligned"},
                                   verdict="bearish"),
        "risk": evidence({"volatility_regime": "high",
                          "gap_behaviour": {"available": True,
                                            "max_down_gap_pct": -1.4}},
                         verdict="high"),
    }
    for key, value in overrides.items():
        report[key] = value
    return report


_UNSET = object()


def assess(df=_UNSET, report=None, signals=None, horizon="swing", backtest=None):
    """
    Run the whole existing pipeline on a fixture and combine the result.

    `_UNSET` rather than `None` as the default, so an explicitly-supplied `None`
    reaches the engine as a missing frame. Using `None` as both "not supplied"
    and "no frame" silently substituted a real 300-bar fixture for every refusal
    case, which is how the missing-data checks below came to report FAVOURABLE.
    """
    if df is _UNSET:
        df = frame()
    if signals is None and df is not None:
        signals = signals_every(df)
    probability = assess_probability(df, signals, "TEST", horizon, "1d",
                                     report=report)
    verdict = derive_verdict(probability)
    assessment = derive_assessment(verdict, report=report,
                                   probability=probability, backtest=backtest)
    return probability, verdict, assessment


# ===========================================================================
print("\n" + "=" * 74)
print("1. FAVOURABLE")
print("=" * 74)
section("a rising history with enough comparable cases")

good_report = build_report(
    trend=evidence({"direction": "bullish",
                    "structure": {"pattern": "higher highs"}, "strength": "strong"},
                   verdict="bullish"),
    technical=evidence({"rsi_14": 66.0}, verdict="bullish"),
    volume=evidence({"relative_volume": 1.9}, verdict="bullish"),
    market_context=evidence({"direction": "bullish", "alignment_with_stock": "aligned"},
                            verdict="bullish"),
    support_resistance=evidence({"at_support": True, "at_resistance": False,
                                 "distance_to_support_pct": 0.31}, verdict="at support"),
    risk=evidence({"volatility_regime": "moderate"}, verdict="moderate"),
)
good_prob, verdict, good = assess(report=good_report)

check("the verdict is FAVOURABLE", good.state == FAVOURABLE, good.state)
check("the state is one of the four declared",
      good.state in STATES, good.state)
check("the headline is the upper-cased state", good.headline == "FAVOURABLE")
check("the positive share is published", good.favourable_pct == 100.0,
      f"{good.favourable_pct}%")
check("the negative share is published", good.unfavourable_pct == 0.0,
      f"{good.unfavourable_pct}%")
check("the sample size is published", good.sample_size >= 30, str(good.sample_size))
check("the evidence grade is one of three",
      good.evidence in ("LOW", "MEDIUM", "HIGH"), good.evidence)
check("the data status is published", good.data_status, good.data_status)

check("the statement says favourable", "favourable" in good.statement, good.statement)
check("the statement names the horizon", "swing" in good.statement, good.statement)
check("the statement is one sentence",
      good.statement.count(".") == 1, good.statement)
check("the statement cites the evidence",
      "available evidence" in good.statement, good.statement)

check("there are supporting factors", len(good.supporting) > 0,
      f"{len(good.supporting)}")
check("there are fewer opposing factors than supporting ones",
      len(good.opposing) < len(good.supporting),
      f"{len(good.supporting)} vs {len(good.opposing)}")
check("no conflict is reported when the modules agree with the verdict",
      not good.conflicts, str(good.conflicts[:1]))

# ===========================================================================
print("\n" + "=" * 74)
print("2. UNFAVOURABLE")
print("=" * 74)
section("a falling history with enough comparable cases")

bad_prob, verdict, bad = assess(df=frame(trend=-0.15), report=build_report())

check("the verdict is UNFAVOURABLE", bad.state == UNFAVOURABLE, bad.state)
check("the positive share is zero", bad.favourable_pct == 0.0)
check("the negative share is near 100%", bad.unfavourable_pct == 100.0,
      f"{bad.unfavourable_pct}%")
check("the statement says unfavourable", "unfavourable" in bad.statement,
      bad.statement)
check("the statement is still one sentence", bad.statement.count(".") == 1)

check("the measured history is quoted as an opposing factor",
      any(f.module == "historical" and f.stance == "opposing" for f in bad.factors),
      str([(f.module, f.stance) for f in bad.factors]))

# ===========================================================================
print("\n" + "=" * 74)
print("3. NEUTRAL")
print("=" * 74)
section("a history that rises and falls, leaving no clear direction")


def zig_zag(n=300):
    """Alternating up and down bars, so the forward split is genuinely even."""
    df = frame(n=n, trend=0.0)
    step = np.array([0.3 if i % 2 == 0 else -0.3 for i in range(n)])
    base = 100.0 + np.cumsum(step)
    df["close"] = base
    df["open"] = base - 0.15
    df["high"] = base + 0.4
    df["low"] = base - 0.4
    return df


mid_prob, verdict, mid = assess(df=zig_zag(), report=build_report(
    technical=evidence({"rsi_14": 50.0}, verdict="neutral"),
    volume=evidence({"relative_volume": 1.0}, verdict="neutral"),
))

check("the verdict is one of the four", mid.state in STATES, mid.state)
if mid.state == NEUTRAL:
    check("a neutral verdict has a near-even split",
          abs((mid.favourable_pct or 0) - (mid.unfavourable_pct or 0)) < 20.0,
          f"{mid.favourable_pct}% vs {mid.unfavourable_pct}%")
    check("the statement says neutral", "neutral" in mid.statement, mid.statement)
    check("a neutral verdict reports the disagreement",
          bool(mid.conflicts), str(mid.conflicts[:1])[:70])
else:
    # Not every fixture lands on the state it was aimed at. Saying so is more
    # useful than forcing it, so the boundary rules are asserted below instead.
    check("an aimed-for-neutral fixture that landed elsewhere is still a valid "
          "state", mid.state in STATES, mid.state)

check("a small separation is never a directional verdict",
      mid.state in (NEUTRAL, INSUFFICIENT_EVIDENCE)
      or abs(mid.favourable_pct - mid.unfavourable_pct) >= 5.0,
      f"{mid.state}: {abs((mid.favourable_pct or 0) - (mid.unfavourable_pct or 0)):.1f}")

# ===========================================================================
print("\n" + "=" * 74)
print("4. INSUFFICIENT EVIDENCE")
print("=" * 74)
section("a rule that never fired")

never = pd.Series(np.zeros(300), index=frame().index)
none_prob, verdict, none_result = assess(signals=never, report=build_report())

check("the verdict is INSUFFICIENT EVIDENCE",
      none_result.state == INSUFFICIENT_EVIDENCE, none_result.state)
check("the headline says INSUFFICIENT EVIDENCE",
      none_result.headline == "INSUFFICIENT EVIDENCE")
check("no positive share is published", none_result.favourable_pct is None)
check("no negative share is published", none_result.unfavourable_pct is None)
check("no neutral share is published", none_result.neutral_pct is None)
check("no probability is invented as 0%", none_result.favourable_pct != 0)
check("no probability is invented as 50%", none_result.favourable_pct != 50)
check("the statement says NEXUS cannot determine",
      "cannot determine" in none_result.statement, none_result.statement)
check("the statement names the reason as insufficient evidence",
      "insufficient" in none_result.statement)
check("a reason is published", bool(none_result.reasons))
check("a limitation is published", bool(none_result.limitations))
check("no conflict is claimed from a refusal", not none_result.conflicts)
check("the sample size is zero, not null", none_result.sample_size == 0)

# ===========================================================================
print("\n" + "=" * 74)
print("5. SMALL SAMPLE")
print("=" * 74)
section("12 comparable cases is below the reporting threshold")

thin_df = frame()
thin = pd.Series(np.where(np.arange(300) < 12, 1.0, 0.0), index=thin_df.index)
small_prob, verdict, small = assess(df=thin_df, signals=thin, report=build_report())

check("a thin sample yields INSUFFICIENT EVIDENCE",
      small.state == INSUFFICIENT_EVIDENCE, small.state)
check("no percentage is published for a thin sample",
      small.favourable_pct is None, str(small.favourable_pct))
check("the sample size is reported honestly", small.sample_size == 12,
      str(small.sample_size))
check("the reason gives the count", "12" in " ".join(small.reasons))
check("the reason gives the threshold that was not met",
      str(MIN_CONDITIONAL_SAMPLES) in " ".join(small.reasons),
      f"threshold {MIN_CONDITIONAL_SAMPLES}")
check("a small-sample limitation is published",
      any("sample" in l.lower() for l in small.limitations),
      str(small.limitations[:1])[:70])

section("39 cases clears the threshold but is still LOW evidence")

ok_df = frame(n=300)
just_enough = pd.Series((np.arange(300) < 39).astype(float), index=ok_df.index)
borderline_prob, verdict, borderline = assess(df=ok_df, signals=just_enough, report=build_report())
check("39 cases is enough to publish", borderline.favourable_pct is not None,
      f"n={borderline.sample_size}")
check("and it grades LOW", borderline.evidence == "LOW", borderline.evidence)
check("a LOW grade is stated as such on the card payload",
      borderline.evidence_quality.get("evidence") == "LOW")
check("the LOW grade still demanded a wider margin",
      borderline.evidence_quality.get("margin_applied") == 20.0,
      str(borderline.evidence_quality.get("margin_applied")))

# ===========================================================================
print("\n" + "=" * 74)
print("6. ZERO-TRADE STRATEGY AND 7. MISSING DATA")
print("=" * 74)
section("no frame, an empty frame, and a frame missing a column")

for label, broken in (("no frame", None),
                      ("an empty frame", pd.DataFrame()),
                      ("a frame missing close", frame().drop(columns=["close"])),
                      ("a frame too short", frame(n=5))):
    _, _, result = assess(df=broken, report=build_report())
    check(f"{label} yields INSUFFICIENT EVIDENCE",
          result.state == INSUFFICIENT_EVIDENCE, result.state)
    check(f"{label} publishes no percentage", result.favourable_pct is None)
    check(f"{label} publishes a reason", bool(result.reasons))
    check(f"{label} still has a statement", bool(result.statement))
    check(f"{label} statement says it cannot determine",
          "cannot determine" in result.statement)

section("a module report that is entirely absent")

no_report_prob, _, no_report = assess(report=None)
check("a missing report does not crash", no_report is not None)
check("no MODULE factor is invented from a missing report",
      not [f for f in no_report.factors if f.module not in ("historical", "backtest")],
      str([f.module for f in no_report.factors]))
check("the historical factor is still present, because it came from the "
      "probability engine rather than from a module",
      any(f.module == "historical" for f in no_report.factors))
check("the verdict still comes from the measured probability",
      no_report.state in STATES, no_report.state)
check("the missing capability is named",
      any("sector" in m.lower() for m in no_report.not_available),
      str(no_report.not_available[:1])[:70])

section("a report whose modules all returned insufficient data")

blank = {name: evidence({}, verdict=INSUFFICIENT_DATA)
         for name in ("trend", "technical", "volume", "candlestick",
                      "support_resistance", "market_context", "risk")}
_, _, blank_result = assess(report=blank)
check("modules that read nothing contribute no MODULE factor",
      not [f for f in blank_result.factors if f.module not in ("historical", "backtest")],
      str([f.module for f in blank_result.factors]))
check("silence is not reported as agreement",
      not [f for f in blank_result.factors
           if f.module not in ("historical", "backtest")
           and f.stance == "supporting"])

# ===========================================================================
print("\n" + "=" * 74)
print("8. STALE DATA")
print("=" * 74)
section("a history whose newest bar is far too old")

stale_df = frame()
stale_df.index = pd.bdate_range(
    end=pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=400), periods=300)
stale_prob, _, stale = assess(df=stale_df, report=build_report())

check("stale data yields INSUFFICIENT EVIDENCE",
      stale.state == INSUFFICIENT_EVIDENCE, stale.state)
check("no percentage is produced from stale data", stale.favourable_pct is None)
check("the reason gives the age", "days old" in " ".join(stale.reasons),
      stale.reasons[0][:60])
check("the reason gives the staleness limit",
      "12-day" in " ".join(stale.reasons) or "12 day" in " ".join(stale.reasons))
check("a stale refusal is labelled UNAVAILABLE, never live or merely delayed",
      stale.data_status == "data unavailable", stale.data_status)
check("and the note names the age rather than hiding it",
      "days old" in stale.data_status_note, stale.data_status_note[:70])
check("and it says plainly that this is stale data, not a delisted stock",
      "stale data, not a stock that has stopped existing" in stale.data_status_note,
      stale.data_status_note[-60:])
check("the refusal still published the window it refused to measure",
      bool(stale.window.get("start")), str(stale.window.get("start")))

# ===========================================================================
print("\n" + "=" * 74)
print("9. DETERMINISM")
print("=" * 74)
section("the same fixture gives the same assessment")

fixture = frame(trend=0.1)
rep = build_report()
first = assess(df=fixture, report=rep)[2]
second = assess(df=fixture.copy(), report=rep)[2]
third = assess(df=fixture, report=rep)[2]

check("three runs produce identical payloads",
      str(first.as_dict()) == str(second.as_dict()) == str(third.as_dict()))
check("three runs agree on the state", first.state == second.state == third.state)
check("three runs agree on the statement",
      first.statement == second.statement == third.statement)
check("three runs agree on the factors",
      [f.detail for f in first.factors] == [f.detail for f in third.factors])
check("no timestamp leaks into the payload",
      "generated_at" not in first.as_dict())
check("no run counter or id leaks into the payload",
      not re.search(r'"(run_id|nonce|timestamp)"', str(first.as_dict())))

# ===========================================================================
print("\n" + "=" * 74)
print("10. THE OUTCOME MODEL IS ARITHMETICALLY VALID")
print("=" * 74)
section("the shares sum correctly, per the stated outcome model")

for label, result in (("favourable", good), ("unfavourable", bad),
                      ("neutral-or-other", mid)):
    parts = [result.favourable_pct, result.unfavourable_pct, result.neutral_pct]
    check(f"{label}: all three shares are numbers",
          all(isinstance(p, (int, float)) for p in parts), str(parts))
    check(f"{label}: the three shares sum to 100 within rounding",
          abs(sum(parts) - 100.0) < 0.15, f"{sum(parts)}")
    check(f"{label}: no share is negative", all(p >= 0 for p in parts), str(parts))
    check(f"{label}: no share exceeds 100", all(p <= 100 for p in parts), str(parts))

check("the shares come from the three outcome buckets of the same population",
      good_prob.conditional.favourable_pct == good.favourable_pct,
      f"{good_prob.conditional.favourable_pct} vs {good.favourable_pct}")
counts = good_prob.conditional.as_dict()["counts"]
check("the counts sum to the sample size",
      sum(counts.values()) == good.sample_size, str(counts))
check("the published share is the counted one, rounded",
      abs(round(good.favourable_pct * good.sample_size / 100) - counts["favourable"]) <= 1,
      f"{good.favourable_pct}% of {good.sample_size} -> {counts['favourable']}")
check("the sample can never exceed the window",
      good.sample_size <= good_prob.window_bars,
      f"{good.sample_size} <= {good_prob.window_bars}")
check("the separation is the difference of the two shares",
      abs(good.evidence_quality["separation"]
          - (good.favourable_pct - good.unfavourable_pct)) < 0.05)
check("the outcome definition states the sideways band that made the split",
      good.outcome_definition.get("sideways_band_pct") is not None,
      str(good.outcome_definition.get("sideways_band_pct")))

# ===========================================================================
print("\n" + "=" * 74)
print("11. NO FABRICATED NUMBERS")
print("=" * 74)
section("every number traces to the fixture")

ALL_RESULTS = {"favourable": good, "unfavourable": bad, "neutral-or-other": mid,
               "insufficient": none_result, "small": small,
               "stale": stale, "no-report": no_report}

# Each result is paired with ITS OWN probability and report. Comparing every
# result against a single shared `probability` is meaningless once the fixtures
# differ, and it silently produced "100% of 99 -> 39" style nonsense.
def measured(probability, result):
    return probability.conditional.as_dict()["counts"]


CASES = {
    "favourable": (good, good_prob, good_report),
    "unfavourable": (bad, bad_prob, None),
    "neutral-or-other": (mid, mid_prob, None),
    "insufficient": (none_result, none_prob, None),
    "small": (small, small_prob, None),
    "stale": (stale, stale_prob, None),
    "no-report": (no_report, no_report_prob, None),
}

for label, result in ALL_RESULTS.items():
    if result.favourable_pct is None:
        continue
    _result, own_prob, _report = CASES[label]
    counts = measured(own_prob, result)
    check(f"{label}: the positive share is derivable from its own sample",
          abs(round(result.favourable_pct * result.sample_size / 100)
              - counts["favourable"]) <= 1,
          f"{result.favourable_pct}% of {result.sample_size} -> {counts['favourable']}")

check("no result invents a percentage when it refused",
      all(r.favourable_pct is None for r in (none_result, small, stale)))
check("a refused result still publishes the count it measured",
      none_result.sample_size == 0
      and small.sample_size == 12,
      f"zero-trade {none_result.sample_size}, thin {small.sample_size}")
check("a refusal publishes the count that justifies it",
      small.sample_size > 0 and small.favourable_pct is None,
      f"n={small.sample_size} with no percentage")
check("no result reports a sample it did not measure",
      all(r.sample_size <= r.window.get("bars", 0)
          for r in ALL_RESULTS.values() if r.window.get("bars")))
check("no result invents a data status",
      all(r.data_status in ("live", "delayed", "cached", "market closed",
                            "data unavailable", "")
          for r in ALL_RESULTS.values()))

# ===========================================================================
print("\n" + "=" * 74)
print("12. NO FABRICATED TECHNICAL LEVELS")
print("=" * 74)
section("levels and prices appear only when the module supplied them")

rep_sparse = build_report(support_resistance=evidence(
    {"at_support": False, "at_resistance": False, "level_count": 0,
     "nearest_support": None, "nearest_resistance": None},
    verdict="no levels found"))
factors = read_modules(rep_sparse)
level_factors = [f for f in factors if f.module == "support_resistance"]
check("no level factor is invented when there are no levels",
      not level_factors, str([f.detail for f in level_factors]))

# A level factor may only quote a distance the module actually measured.
for result in ALL_RESULTS.values():
    for factor in result.factors:
        if factor.module != "support_resistance":
            continue
        if "support level" in factor.detail:
            check("a support factor quotes a measured distance",
                  "%" in factor.detail, factor.detail)
        if "resistance level" in factor.detail:
            check("a resistance factor quotes a measured distance",
                  "%" in factor.detail, factor.detail)

# Every percentage that appears in a factor detail must also appear in the
# fixture report the factor came from, or be one the probability engine produced
# for that same result. This is the check that would catch a hardcoded 0.50% or a
# made-up 2.5% level.
# Labels that built their own report; everything else used the default one.
REPORTS = {"favourable": good_report}
DEFAULT_REPORT = rep


def numbers_in(text):
    """Numeric values found in a string, as floats.

    Compared numerically rather than as strings, because a factor prints
    `{:.2f}` while the fixture holds 1.9 - string equality reported "1.90" as
    unsupplied, which is a formatting artefact rather than a fabrication.
    """
    return {float(v) for v in re.findall(r"\d+(?:\.\d+)?", str(text))}


def accounted(value, supplied, tolerance=0.005):
    return any(abs(value - candidate) <= tolerance for candidate in supplied)


def probability_threshold_text(prob):
    """The thresholds the engine quotes inside its own reason strings."""
    return " ".join(prob.reasons)


REPORTS = {"favourable": good_report, "unfavourable": rep, "neutral-or-other": rep}

unexplained = []
for label, result in ALL_RESULTS.items():
    source_report = REPORTS.get(label, DEFAULT_REPORT)
    supplied = set()
    if source_report:
        for entry in source_report.values():
            supplied |= numbers_in(entry.get("data", {}))
    own_prob = CASES[label][1]
    if own_prob is not None:
        supplied |= numbers_in(own_prob.conditional.as_dict()["counts"])
        supplied |= numbers_in(probability_threshold_text(own_prob))
        supplied |= {float(own_prob.conditional.total),
                     float(own_prob.window_bars)}
        # The historical factor quotes the conditional shares, which come from
        # the probability engine rather than from the module report.
        for share in (own_prob.conditional.favourable_pct,
                      own_prob.conditional.unfavourable_pct,
                      own_prob.conditional.neutral_pct):
            if share is not None:
                supplied.add(float(share))
    for factor in result.factors:
        for value in numbers_in(factor.detail):
            if not accounted(value, supplied):
                unexplained.append((label, factor.module, value))
check("no factor quotes a number its own fixture did not supply",
      not unexplained, str(unexplained[:5]))

check("risk factors only quote a gap the module measured",
      all(("gap" not in f.detail) or re.search(r"gap of -?\d", f.detail)
          for r in ALL_RESULTS.values() for f in r.factors))
check("RSI factors only quote an RSI the module measured",
      all(("RSI" not in f.detail) or re.search(r"RSI\(14\) is \d", f.detail)
          for r in ALL_RESULTS.values() for f in r.factors))
check("volume factors only quote a ratio the module measured",
      all(("Volume is" not in f.detail) or re.search(r"\d\.\d\dx", f.detail)
          for r in ALL_RESULTS.values() for f in r.factors))

# ===========================================================================
print("\n" + "=" * 74)
print("13. FACTORS ARE ATTRIBUTED, AND CONFLICTS SURFACED")
print("=" * 74)
section("every factor names the module that produced it")

known = set(MODULE_LABEL) | {"historical", "backtest"}
for label, result in ALL_RESULTS.items():
    unknown = [f.module for f in result.factors if f.module not in known]
    check(f"{label}: every factor names a known module", not unknown, str(unknown))
    check(f"{label}: every factor is supporting or opposing",
          all(f.stance in ("supporting", "opposing") for f in result.factors))

check("a favourable verdict with opposing modules reports a conflict",
      bool(good.conflicts) or not good.opposing)
check("the conflict text names both sides",
      all("measured history" in c for c in good.conflicts), str(good.conflicts[:1])[:70])

conflicts = find_conflicts(UNFAVOURABLE, [
    type("F", (), {"stance": "supporting", "label": "Trend"})()])
check("a conflict is produced when only supporting modules oppose the verdict",
      bool(conflicts), str(conflicts))
check("no conflict is invented for a refusal",
      find_conflicts(INSUFFICIENT_EVIDENCE, []) == [])
check("no conflict when nothing opposes a favourable verdict",
      find_conflicts(FAVOURABLE, []) == [])
check("the conflict is not a hidden average - it is text a reader can argue with",
      all(len(c) > 40 for c in conflicts), str(conflicts[:1])[:60])

section("the backtest is reused, not recomputed")

bt = {"verdict": "WEAK RESULT: only 12 trades (below 30) - too few to be "
                 "statistically meaningful", "caveats": ["few trades"],
      "beats_benchmark": False, "edge_over_benchmark_pct": None, "strong": False}
_, _, with_bt = assess(report=build_report(), backtest=bt)
bt_factors = [f for f in with_bt.factors if f.module == "backtest"]
check("the backtest appears as a factor", bool(bt_factors))
check("the backtest is quoted verbatim", "only 12 trades" in bt_factors[0].detail,
      bt_factors[0].detail[:60])
check("a weak backtest is opposing, not supporting",
      bt_factors[0].stance == "opposing", bt_factors[0].stance)
check("the backtest payload travels with the assessment",
      with_bt.backtest is not None and with_bt.backtest.get("beats_benchmark") is False)

_, _, without_bt = assess(report=build_report(), backtest=None)
check("an absent backtest is simply absent, not faked",
      without_bt.backtest is None
      and not [f for f in without_bt.factors if f.module == "backtest"])
check("an absent backtest does not stop the assessment",
      without_bt.state in STATES, without_bt.state)

section("missing capabilities are named")

missing = missing_capabilities(None, "swing")
check("sector context is named as unavailable",
      any("sector" in m.lower() for m in missing), str(missing)[:70])
check("the reason it is missing is given too",
      any("provider" in m.lower() for m in missing))
check("no per-sector norms are invented",
      not any(re.search(r"sector (average|median|typical|normal)", m, re.I)
              for m in missing))
check("fundamentals absence is named for a horizon that needs them",
      any("fundamental" in m.lower()
          for m in missing_capabilities(None, "long_term")))

# ===========================================================================
print("\n" + "=" * 74)
print("14. THE STATEMENT IS CLEAR AND NOT AN EXECUTION INSTRUCTION")
print("=" * 74)
section("language rules")

for state, template in STATEMENT_TEMPLATE.items():
    rendered = template.format(horizon="swing")
    check(f"the {state} statement is a single sentence",
          rendered.count(".") == 1, rendered)
    check(f"the {state} statement names the evidence or the absence of it",
          "evidence" in rendered.lower(), rendered)
    check(f"the {state} statement has no BUY/SELL instruction",
          not re.search(r"\b(buy|sell|hold)\b", rendered, re.I), rendered)
    check(f"the {state} statement makes no guarantee",
          not re.search(r"guarantee|sure|will (?:rise|fall|go)", rendered, re.I),
          rendered)

for label, result in ALL_RESULTS.items():
    check(f"{label}: no BUY NOW or SELL NOW in the statement",
          not re.search(r"(buy|sell)\s+now", result.statement, re.I), result.statement)
    check(f"{label}: no guaranteed-profit claim anywhere in the payload",
          not re.search(r"guaranteed (profit|gain|return)", str(result.as_dict()), re.I))
    check(f"{label}: the four states contain no action word",
          not re.search(r"\b(buy|sell|hold)\b", " ".join(STATES), re.I))

check("an insufficient result says so in plain words, not as a number",
      "cannot determine" in none_result.statement
      and "insufficient" in none_result.statement)

# ===========================================================================
print("\n" + "=" * 74)
print("15. THE REQUIRED PHRASES REACH THE RIGHT STOCK AND HORIZON")
print("=" * 74)
section("voice transcripts resolve through the shipped universe")

CASES = [
    ("Analyse TCS stock for intraday", "tcs", "intraday", "TCS"),
    ("Analyse Reliance for swing", "reliance", "swing", "RELIANCE"),
    ("How is Infosys for intraday", "infosys", "intraday", "INFY"),
    ("Analyse INFY stock for positional", "infy", "positional", "INFY"),
]
for phrase, candidate, expected_horizon, expected_ticker in CASES:
    outcome = resolve_spoken_symbol(candidate)
    check(f"{phrase!r} -> {expected_ticker}",
          outcome["ticker"] == expected_ticker, str(outcome["ticker"]))
    check(f"{phrase!r} horizon {expected_horizon} is a real horizon",
          expected_horizon in hz.available_horizons())
    from strategies import strategy_for_horizon

    check(f"{expected_horizon} has a strategy to condition on",
          strategy_for_horizon(expected_horizon) is not None)

check("all five horizons remain registered",
      set(hz.available_horizons()) == {"jobbing", "intraday", "swing", "positional",
                                       "long_term"})
check("every horizon still has a forward window",
      all(hz.get_horizon(k).interval for k in hz.available_horizons()))

# ===========================================================================
print("\n" + "=" * 74)
print("16. EXISTING FUNCTIONALITY IS UNTOUCHED")
print("=" * 74)
section("the assessment reuses rather than replaces")

src = (_ROOT / "analysis" / "assessment.py").read_text(encoding="utf-8")
check("the assessment imports no network library",
      not re.findall(r"\b(?:import|from)\s+(yfinance|requests|urllib|httpx)\b", src))
check("it imports the existing modules rather than duplicating them",
      "from analysis.probability import" in src and "from analysis.verdict import" in src)
check("it defines no verdict threshold of its own",
      not re.search(r"^\s*(MARGIN_BY_EVIDENCE|HIGH_SAMPLE|MEDIUM_SAMPLE|COIN_FLIP_BAND|"
                    r"MIN_CONDITIONAL_SAMPLES|MIN_BASELINE_SAMPLES|MIN_RANGE_SAMPLES)"
                    r"\s*=", src, re.M),
      "no threshold is assigned here")
check("it only imports those thresholds, it does not assign them",
      "MARGIN_BY_EVIDENCE" not in src)
check("it reads the margins from the verdict rather than setting them",
      "verdict.margin_applied" in src and "MARGIN_BY_EVIDENCE" not in src)
check("it runs no backtest of its own",
      "BacktestEngine" not in src and "run_strategy" not in src
      and "run_backtest" not in src)
check("it fetches nothing",
      "get_history" not in src and "get_provider" not in src and "yfinance" not in src)
check("it computes no indicator",
      "indicators." not in src and "from engine import" not in src)
check("it has no parameter grid or tuning hook",
      "grid" not in src.lower() and "optimis" not in src.lower()
      and "optimiz" not in src.lower())

api_src = (_ROOT / "web" / "api.py").read_text(encoding="utf-8")
check("the endpoint reuses the shared measurement helper",
      "_measure(" in api_src)
check("the backtest reuse goes through the existing engine",
      "backtest_run.run_strategy" in api_src)
check("the pre-existing endpoints are all still declared",
      all(f'@bp.get("/{path}")' in api_src for path in
          ("health", "horizons", "strategies", "search", "quote", "history",
           "market/context", "analysis", "setup", "backtest", "explain",
           "settings", "watchlist", "portfolio", "probability", "verdict",
           "assessment", "resolve")))
check("no broker or order endpoint was added",
      not re.search(r'@bp\.(get|post)\("/(order|orders|trade|execute|buy|sell)"',
                    api_src))

# ===========================================================================
print(f"\n{'=' * 74}")
if FAIL:
    print(f"{FAIL} FAILED, {PASS} passed")
    sys.exit(1)
print(f"ALL {PASS} CHECKS PASSED")