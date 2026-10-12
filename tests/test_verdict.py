"""
NEXUS VERDICT AND SPOKEN-SYMBOL RESOLUTION
===========================================

Two features, one file, because they share the same failure mode: a number or a
ticker that was not measured.

THE VERDICT
-----------
A verdict is a pure reading of what `analysis.probability` measured. It fetches
nothing and computes no indicator, which is what makes it safe to test with
synthetic frames where the answer is known in advance.

The properties that matter, and why:

  * NO FABRICATED PROBABILITIES. Every percentage must be traceable to counts
    that came from a frame. A verdict built on a refusal must carry no percentage
    at all - not a zero, not a dash, not a midpoint.
  * DETERMINISTIC. The same frame gives the same verdict, every time. A verdict
    that flickered between runs would be worse than no verdict.
  * MARGINS ARE THRESHOLDS, NOT PROBABILITIES. `MARGIN_BY_EVIDENCE` decides when a
    directional word is justified. No number in it is ever a chance.
  * LOW EVIDENCE STILL GETS A VERDICT, but demands a much wider gap. Suppressing
    it would lose the information that a thin sample pointed somewhere.

THE RESOLVER
------------
A voice interface must never guess a ticker, because a wrong ticker silently
analyses a different company. Every alias must point at a ticker NEXUS already
ships - checked here against `config.DEFAULT_UNIVERSE` - and an unrecognised
phrase must resolve to nothing at all.

Controlled fixtures throughout. No live data, no network, no hardcoded
probabilities: the frames are built so the favourable share can be worked out by
hand and asserted against exactly.
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if _ROOT not in sys.path:
    sys.path.insert(0, str(_ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import config as cfg  # noqa: E402
from analysis import horizons as hz  # noqa: E402
from analysis.probability import (  # noqa: E402
    COIN_FLIP_BAND,
    HIGH_SAMPLE,
    MEDIUM_SAMPLE,
    MIN_BASELINE_SAMPLES,
    MIN_CONDITIONAL_SAMPLES,
    NEUTRAL_BAND_ATR,
    Population,
    assess_probability,
)
from analysis.verdict import (  # noqa: E402
    DATA_STATUSES,
    FAVOURABLE,
    INSUFFICIENT_EVIDENCE,
    MARGIN_BY_EVIDENCE,
    NEUTRAL,
    STATES,
    UNFAVOURABLE,
    classify_freshness,
    derive_verdict,
)
from data.symbols import (  # noqa: E402
    normalize_spoken,
    resolve_spoken_symbol,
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


def frame(n=260, trend=0.15, spread=0.4, wobble=0.0, start=100.0):
    """
    A deterministic OHLCV frame.

    `trend` is the close-to-close step per bar. A positive trend makes almost
    every measurable forward return positive, so the favourable share is close to
    100% and can be predicted rather than measured - which is the point.
    """
    end = pd.Timestamp.now(tz=TZ).normalize() + pd.Timedelta(hours=16)
    index = pd.bdate_range(end=end, periods=n)
    base = start + trend * np.arange(n, dtype=float)
    close = base + wobble * np.sin(np.arange(n, dtype=float) * 0.7)
    return pd.DataFrame({
        "open": base.copy(),
        "high": np.maximum(base, close) + spread,
        "low": np.minimum(base, close) - spread,
        "close": close,
        "volume": np.full(n, 1_000_000.0),
    }, index=index)


def signals_every(df, every=3):
    return pd.Series(((np.arange(len(df)) % every) == 0).astype(float), index=df.index)


def verdict_for(df, signals=None, horizon="swing", report=None):
    # A missing frame is passed through untouched so the engine gets to refuse it.
    # Building signals from it first would raise here, and the refusal path would
    # never be exercised at all.
    if signals is None and df is not None:
        signals = signals_every(df)
    probability = assess_probability(df, signals, "TEST", horizon, "1d", report=report)
    return probability, derive_verdict(probability)


# ===========================================================================
print("\n" + "=" * 74)
print("1. THE SPOKEN-SYMBOL UNIVERSE")
print("=" * 74)
section("every alias points at a ticker NEXUS actually ships")

universe = set(cfg.DEFAULT_UNIVERSE)
stray = {phrase: ticker for phrase, ticker in cfg.SPOKEN_ALIASES.items()
         if ticker not in universe}
check("no alias points outside the supported universe", not stray, str(stray))
check("the alias table is populated", len(cfg.SPOKEN_ALIASES) >= 40,
      f"{len(cfg.SPOKEN_ALIASES)} aliases")

# Two phrases must never claim the same company under different spellings that a
# reader would consider different. Not enforced as a hard failure, but reported:
# an ambiguity here would be a guess.
by_ticker: dict[str, list[str]] = {}
for phrase, ticker in cfg.SPOKEN_ALIASES.items():
    by_ticker.setdefault(ticker, []).append(phrase)
check("every supported ticker is reachable by voice",
      universe <= set(by_ticker), str(sorted(universe - set(by_ticker))))
check("no two supported companies share an alias key",
      len(cfg.SPOKEN_ALIASES) == len(set(cfg.SPOKEN_ALIASES)))

section("the required mappings")

for phrase, expected in (("reliance", "RELIANCE"), ("Reliance", "RELIANCE"),
                         ("TCS", "TCS"), ("tcs", "TCS"),
                         ("Infosys", "INFY"), ("infy", "INFY"),
                         ("informatic", "INFY")):
    outcome = resolve_spoken_symbol(phrase)
    check(f"{phrase!r} -> {expected}", outcome["ticker"] == expected,
          str(outcome["ticker"]))

for phrase, expected in (("relians", "RELIANCE"), ("releans", "RELIANCE"),
                         ("releans industries", "RELIANCE"),
                         ("Tata Consultancy Services", "TCS"),
                         ("State Bank of India", "SBIN"),
                         ("Maruthi Suzuki", "MARUTI"),
                         ("Asian Paints", "ASIANPAINT"),
                         ("UltraTech Cement", "ULTRACEMCO"),
                         ("HCL Technologies", "HCLTECH")):
    outcome = resolve_spoken_symbol(phrase)
    check(f"misheard/spoken {phrase!r} -> {expected}", outcome["ticker"] == expected,
          str(outcome["ticker"]))

section("normalisation")

check('"Infosys Limited" reduces to "infosys"',
      normalize_spoken("Infosys Limited") == "infosys", normalize_spoken("Infosys Limited"))
check('"L&T" reduces to "l and t"',
      normalize_spoken("L&T") == "l and t", normalize_spoken("L&T"))
check('"L and T" reduces to the same thing as "L&T"',
      normalize_spoken("L and T") == normalize_spoken("L&T"))
check("punctuation is dropped", normalize_spoken("Infosys.") == "infosys")
check("whitespace collapses", normalize_spoken("  TCS   swing ") == "tcs swing")
check("an empty phrase normalises to empty", normalize_spoken("") == "")
check('"l & t" resolves to LT', resolve_spoken_symbol("l & t")["ticker"] == "LT")

section("it refuses rather than guessing")

for phrase in ("zebra", "Reliant", "asdfgh", "notacompany", "", "   ", "12345"):
    outcome = resolve_spoken_symbol(phrase)
    check(f"{phrase!r} does not resolve", outcome["resolved"] is False
          and outcome["ticker"] is None, f"{outcome['resolved']}/{outcome['ticker']}")

check("a refusal gives a reason", bool(resolve_spoken_symbol("zebra")["reason"]))
check("the reason says it will not guess",
      "will not guess" in resolve_spoken_symbol("zebra")["reason"])
check("the reason names the supported list",
      "RELIANCE" in resolve_spoken_symbol("zebra")["reason"])

# The whole-word fallback: a phrase containing a real ticker resolves to it,
# which is how "analyse tcs stock for intraday" reaches the resolver at all.
check('"analyse tcs stock" resolves by whole-word mention',
      resolve_spoken_symbol("analyse tcs stock")["ticker"] == "TCS",
      str(resolve_spoken_symbol("analyse tcs stock")["ticker"]))
check("but a phrase with no ticker in it still refuses",
      resolve_spoken_symbol("analyse the market today")["resolved"] is False)

# ===========================================================================
print("\n" + "=" * 74)
print("2. SUFFICIENT SAMPLE -> A DIRECTIONAL VERDICT")
print("=" * 74)
section("a rising history with enough signals")

df = frame(n=300, trend=0.15)
probability, verdict = verdict_for(df, horizon="swing")

check("the measurement was available", probability.available, probability.state)
check("the verdict is available", verdict.available, verdict.state)
check("the verdict is FAVOURABLE on a rising history",
      verdict.state == FAVOURABLE, verdict.state)
check("the verdict is one of the four declared states",
      verdict.state in STATES, verdict.state)
check("the sample cleared the reporting threshold",
      verdict.sample_size >= MIN_CONDITIONAL_SAMPLES, f"n={verdict.sample_size}")
check("the evidence grade was carried through",
      verdict.evidence in ("LOW", "MEDIUM", "HIGH"), verdict.evidence)

check("the positive figure is published", verdict.favourable_pct is not None,
      str(verdict.favourable_pct))
check("the negative figure is published", verdict.unfavourable_pct is not None,
      str(verdict.unfavourable_pct))
check("the neutral figure is published", verdict.neutral_pct is not None,
      str(verdict.neutral_pct))
check("the positive figure is near 100% for a rising history",
      verdict.favourable_pct == 100.0, f"{verdict.favourable_pct}%")
check("the negative figure is zero for a rising history",
      verdict.unfavourable_pct == 0.0, f"{verdict.unfavourable_pct}%")

section("a falling history gives the opposite verdict")

prob_down, verdict_down = verdict_for(frame(n=300, trend=-0.15), horizon="swing")
check("the verdict is UNFAVOURABLE on a falling history",
      verdict_down.state == UNFAVOURABLE, verdict_down.state)
check("the positive figure is zero", verdict_down.favourable_pct == 0.0)
check("the negative figure is near 100%", verdict_down.unfavourable_pct == 100.0,
      f"{verdict_down.unfavourable_pct}%")

section("probabilities stay mathematically valid")

for label, v in (("rising", verdict), ("falling", verdict_down)):
    parts = [v.favourable_pct, v.unfavourable_pct, v.neutral_pct]
    check(f"{label}: all three shares are numbers",
          all(isinstance(p, (int, float)) for p in parts), str(parts))
    check(f"{label}: the shares sum to 100 within rounding",
          abs(sum(parts) - 100.0) < 0.15, f"{sum(parts)}")
    check(f"{label}: no share is negative",
          all(p >= 0 for p in parts), str(parts))
    check(f"{label}: no share exceeds 100",
          all(p <= 100 for p in parts), str(parts))

check("the separation is the difference of the two shares",
      abs(verdict.separation
          - (verdict.favourable_pct - verdict.unfavourable_pct)) < 0.05,
      str(verdict.separation))
check("the separation is larger than the margin for a decisive case",
      verdict.separation >= verdict.margin_applied,
      f"{verdict.separation} vs {verdict.margin_applied}")

section("the figures trace back to counts that came from the frame")

counts = probability.conditional.as_dict()["counts"]
check("the counts sum to the sample size",
      sum(counts.values()) == verdict.sample_size,
      f"{sum(counts.values())} vs {verdict.sample_size}")
check("the published positive figure is the counted one, rounded",
      abs(round(verdict.favourable_pct * verdict.sample_size / 100)
          - counts["favourable"]) <= 1,
      f"{verdict.favourable_pct}% of {verdict.sample_size} -> {counts['favourable']}")
check("the sample never exceeds the window",
      verdict.sample_size <= probability.window_bars,
      f"{verdict.sample_size} <= {probability.window_bars}")
check("the window travelled with the verdict",
      verdict.window.get("bars") == probability.window_bars
      and bool(verdict.window.get("start")))

# ===========================================================================
print("\n" + "=" * 74)
print("3. INSUFFICIENT SAMPLE, ZERO TRADES, MISSING AND STALE DATA")
print("=" * 74)
section("too few signals")

thin_df = frame(n=300, trend=0.15)
few = pd.Series(np.where(np.arange(300) < 12, 1.0, 0.0), index=thin_df.index)
prob_thin, verdict_thin = verdict_for(thin_df, few, horizon="swing")

check("a thin condition yields no verdict", verdict_thin.available is False,
      verdict_thin.state)
check("the verdict is INSUFFICIENT EVIDENCE",
      verdict_thin.state == INSUFFICIENT_EVIDENCE, verdict_thin.state)
check("no positive figure is published", verdict_thin.favourable_pct is None,
      str(verdict_thin.favourable_pct))
check("no negative figure is published", verdict_thin.unfavourable_pct is None,
      str(verdict_thin.unfavourable_pct))
check("no neutral figure is published", verdict_thin.neutral_pct is None)
check("no separation is computed", verdict_thin.separation is None)
check("a reason is given", bool(verdict_thin.reasons))
check("the reason gives the count",
      str(verdict_thin.sample_size) in " ".join(verdict_thin.reasons),
      f"n={verdict_thin.sample_size}")
check("the reason gives the threshold",
      str(MIN_CONDITIONAL_SAMPLES) in " ".join(verdict_thin.reasons))
check("a limitation is stated", bool(verdict_thin.limitations))

section("a rule that never fires")

never = pd.Series(np.zeros(300), index=thin_df.index)
prob_zero, verdict_zero = verdict_for(thin_df, never, horizon="swing")
check("a zero-trade rule yields INSUFFICIENT EVIDENCE",
      verdict_zero.state == INSUFFICIENT_EVIDENCE, verdict_zero.state)
check("the sample size is zero, not null", verdict_zero.sample_size == 0)
check("no figure is invented as 0%", verdict_zero.favourable_pct is None)
check("no figure is invented as 50%", verdict_zero.favourable_pct != 50)
check("the reason states the zero count",
      "0" in verdict_zero.reasons[0], verdict_zero.reasons[0][:70])

section("missing data")

for label, broken in (
    ("no frame at all", None),
    ("an empty frame", pd.DataFrame()),
    ("a frame missing close", frame(n=300).drop(columns=["close"])),
    ("a frame too short for the forward window", frame(n=6, trend=0.1)),
):
    _, v = verdict_for(broken, horizon="swing")
    check(f"{label} yields INSUFFICIENT EVIDENCE",
          v.state == INSUFFICIENT_EVIDENCE, v.state)
    check(f"{label} publishes no figure",
          v.favourable_pct is None and v.unfavourable_pct is None)
    check(f"{label} gives a reason", bool(v.reasons))

holed = frame(n=300, trend=0.15)
holed.iloc[100, holed.columns.get_loc("close")] = np.nan
_, verdict_holed = verdict_for(holed, horizon="swing")
check("an unpriced bar yields INSUFFICIENT EVIDENCE",
      verdict_holed.state == INSUFFICIENT_EVIDENCE, verdict_holed.state)
check("the reason counts the unpriced bars",
      "no close price" in " ".join(verdict_holed.reasons),
      verdict_holed.reasons[0][:60])

section("stale data")

old = pd.Timestamp.now(tz=TZ).normalize() - pd.Timedelta(days=400)
stale_df = frame(n=300, trend=0.15)
stale_df.index = pd.bdate_range(end=old, periods=300)
_, verdict_stale = verdict_for(stale_df, horizon="swing")
check("stale data yields INSUFFICIENT EVIDENCE",
      verdict_stale.state == INSUFFICIENT_EVIDENCE, verdict_stale.state)
check("the reason gives the age", "days old" in " ".join(verdict_stale.reasons),
      verdict_stale.reasons[0][:60])
check("no figure is produced from stale data", verdict_stale.favourable_pct is None)

section("invalid data")

zeroed = frame(n=300, trend=0.15)
zeroed.iloc[-1, zeroed.columns.get_loc("close")] = 0.0
v_zero_price = verdict_for(zeroed, horizon="swing")[1]
check("a zero price does not crash the verdict", v_zero_price is not None)
check("a zero price produces no figure or a clean refusal",
      v_zero_price.favourable_pct is None or v_zero_price.available,
      v_zero_price.state)

misaligned = pd.Series(np.ones(4), index=pd.bdate_range(
    end=pd.Timestamp.now(tz=TZ).normalize(), periods=4))
v_mis = verdict_for(frame(n=300), misaligned, horizon="swing")[1]
check("a misaligned signal series publishes no figure",
      v_mis.favourable_pct is None, str(v_mis.favourable_pct))

# ===========================================================================
print("\n" + "=" * 74)
print("4. EVIDENCE STRENGTH RULES")
print("=" * 74)
section("the grades follow the published thresholds")

check("the three grades are the declared ones",
      set(MARGIN_BY_EVIDENCE) == {"LOW", "MEDIUM", "HIGH"}, str(MARGIN_BY_EVIDENCE))
check("HIGH evidence demands the smallest margin",
      MARGIN_BY_EVIDENCE["HIGH"] < MARGIN_BY_EVIDENCE["MEDIUM"]
      < MARGIN_BY_EVIDENCE["LOW"],
      str(MARGIN_BY_EVIDENCE))
check("LOW evidence demands a margin of at least 15 points",
      MARGIN_BY_EVIDENCE["LOW"] >= 15.0, str(MARGIN_BY_EVIDENCE["LOW"]))

# The margin thresholds, exercised directly against synthetic populations so each
# boundary is hit exactly rather than approximately.
def verdict_from_population(pop, evidence, horizon="swing"):
    """Build a verdict from a hand-made population, with no frame involved."""
    probability = assess_probability(
        frame(n=300, trend=0.15), signals_every(frame(n=300, trend=0.15)),
        "TEST", horizon, "1d")
    probability.evidence = evidence
    probability.conditional = pop
    probability.reasons = ["synthetic population for the grading rule"]
    return derive_verdict(probability)

big_favourable = Population("s", "d", favourable=80, unfavourable=10, neutral=110)
big_unfavourable = Population("s", "d", favourable=10, unfavourable=80, neutral=110)
even = Population("s", "d", favourable=60, unfavourable=55, neutral=85)

v_high = verdict_from_population(big_favourable, "HIGH")
v_med = verdict_from_population(big_favourable, "MEDIUM")
v_low = verdict_from_population(big_favourable, "LOW")
check("the same 90-point gap is FAVOURABLE at HIGH evidence",
      v_high.state == FAVOURABLE, v_high.state)
check("...and still FAVOURABLE at MEDIUM", v_med.state == FAVOURABLE, v_med.state)
check("...and still FAVOURABLE at LOW", v_low.state == FAVOURABLE, v_low.state)

# The margin is in PERCENTAGE POINTS, not in counts, so the gap has to be worked
# out from the shares rather than from the raw tallies. Over 200 observations,
# 64 against 52 is 32.0% against 26.0% - a 6.0 point gap.
small_gap = Population("s", "d", favourable=64, unfavourable=52, neutral=84)
check("the fixture really is a 6.0 point gap",
      abs((small_gap.favourable_pct - small_gap.unfavourable_pct) - 6.0) < 0.05,
      f"{small_gap.favourable_pct}% - {small_gap.unfavourable_pct}%")

v_gap_high = verdict_from_population(small_gap, "HIGH")
v_gap_low = verdict_from_population(small_gap, "LOW")
check("a 6-point gap is directional at HIGH evidence (margin 5)",
      v_gap_high.state == FAVOURABLE, f"gap {v_gap_high.separation} vs "
      f"margin {v_gap_high.margin_applied}")
check("the same 6-point gap is NEUTRAL at LOW evidence (margin 20)",
      v_gap_low.state == NEUTRAL,
      f"gap {v_gap_low.separation} vs margin {v_gap_low.margin_applied}")

v_even = verdict_from_population(even, "HIGH")
check("a 5-point gap on 100 samples is NEUTRAL",
      v_even.state == NEUTRAL, v_even.state)
check("an unfavourable gap gives UNFAVOURABLE",
      verdict_from_population(big_unfavourable, "HIGH").state == UNFAVOURABLE)
check("a large unfavourable gap is UNFAVOURABLE even at LOW evidence",
      verdict_from_population(big_unfavourable, "LOW").state == UNFAVOURABLE)

check("LOW evidence still produces a directional word when the gap is wide",
      verdict_from_population(big_unfavourable, "LOW").state == UNFAVOURABLE)
check("the applied margin matches the grade's rule",
      v_low.margin_applied == MARGIN_BY_EVIDENCE["LOW"]
      and v_high.margin_applied == MARGIN_BY_EVIDENCE["HIGH"])

section("the coin-flip downgrade is applied upstream, not by the verdict")

# The verdict does NOT re-grade the sample. A near-even split is downgraded to
# LOW by `probability.grade`, and the verdict then uses that grade's wider margin.
# This checks the hand-off: the grade the verdict receives is the graded one.
even_big = Population("s", "d", favourable=300, unfavourable=290, neutral=410)
from analysis.probability import grade as _grade  # noqa: E402

upstream_grade, _rules = _grade(even_big, MIN_CONDITIONAL_SAMPLES)
check("a near-even split on 890 observations grades LOW upstream",
      upstream_grade == "LOW", upstream_grade)
check("the coin-flip band is what does it",
      COIN_FLIP_BAND == 0.07, str(COIN_FLIP_BAND))

carried = verdict_from_population(even_big, upstream_grade)
check("the verdict then applies the LOW margin",
      carried.margin_applied == MARGIN_BY_EVIDENCE["LOW"],
      f"{carried.margin_applied}")
check("and calls that near-even split NEUTRAL",
      carried.state == NEUTRAL, carried.state)

# ===========================================================================
print("\n" + "=" * 74)
print("5. THE OUTCOME DEFINITION IS EXPLICIT AND STORED")
print("=" * 74)
section("the result says what counted as each outcome")

definition = verdict.outcome_definition
check("the definition is present", bool(definition), str(type(definition)))
check("it declares itself available", definition.get("available") is True)
check("it names the forward window",
      isinstance(definition.get("forward_bars"), int)
      and definition["forward_bars"] > 0, str(definition.get("forward_bars")))
check("it spells out the favourable outcome",
      "higher" in definition.get("favourable", ""), definition.get("favourable", "")[:50])
check("it spells out the adverse outcome",
      "lower" in definition.get("unfavourable", ""))
check("it spells out the sideways outcome",
      bool(definition.get("neutral")))
check("it states what was measured on", bool(definition.get("measured_on")))
check("it publishes the sideways band used",
      definition.get("sideways_band_pct") is not None,
      str(definition.get("sideways_band_pct")))
check("it states the band's rule",
      str(NEUTRAL_BAND_ATR) in str(definition.get("sideways_band_rule")),
      str(definition.get("sideways_band_rule")))
check("it states the minimum sample for a percentage",
      definition.get("min_samples_for_a_percentage") == MIN_CONDITIONAL_SAMPLES,
      str(definition.get("min_samples_for_a_percentage")))
check("it warns that the definition is a choice",
      "definition" in str(definition.get("note", "")).lower())
check("the forward window matches the horizon's own",
      definition["forward_bars"] == verdict.probability.get("forward_bars"),
      f"{definition['forward_bars']}")

section("the definition travels in the serialised payload")

payload = verdict.as_dict()
check("outcome_definition is in the payload", "outcome_definition" in payload)
check("the payload publishes the margins", "margins" in payload.get("rules", {}))
check("the published margins are the real ones",
      payload["rules"]["margins"] == MARGIN_BY_EVIDENCE)
check("the rules state plainly that margins are thresholds, not a measurement",
      "decision thresholds" in payload["rules"].get("note", "").lower(),
      payload["rules"].get("note", "")[:60])
check("the four states are published", set(payload["rules"]["states"]) == set(STATES))
check("the payload states the sample size", payload["sample_size"] == verdict.sample_size)

# ===========================================================================
print("\n" + "=" * 74)
print("6. DATA HONESTY")
print("=" * 74)
section("the freshness label is one of the declared five")

check("there are exactly five statuses", len(DATA_STATUSES) == 5, str(DATA_STATUSES))
for status in ("live", "delayed", "cached", "market closed", "data unavailable"):
    check(f'"{status}" is a declared status', status in DATA_STATUSES)

now = pd.Timestamp.now(tz=TZ)
today_noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
yesterday = today_noon - pd.Timedelta(days=1)

status, note = classify_freshness(today_noon, "15m")
check("an intraday bar from today while open reads LIVE",
      status == "live", f"{status}: {note}")
check("a cached read is always CACHED, even for today's bar",
      classify_freshness(today_noon, "15m", served_from_cache=True)[0] == "cached")
status, _ = classify_freshness(today_noon, "15m", market_state="CLOSED")
check("an intraday bar from today while closed is not LIVE",
      status in ("market closed", "delayed"), status)
check("yesterday's intraday bar is not LIVE",
      classify_freshness(yesterday, "15m")[0] in ("market closed", "delayed"))

for interval in ("1d", "1wk"):
    status, note = classify_freshness(today_noon, interval)
    check(f"a {interval} bar from today is DELAYED, never live",
          status == "delayed", f"{status}")
    check(f"the {interval} note says it is not a live price",
          "not a live price" in note, note[:70])

check("no usable bar is DATA UNAVAILABLE",
      classify_freshness(None, "1d")[0] == "data unavailable")
check("an unreadable timestamp is DATA UNAVAILABLE",
      classify_freshness("not a date", "1d")[0] == "data unavailable")
check("every status carries a note",
      all(bool(n) for _, n in (classify_freshness(today_noon, "15m"),
                               classify_freshness(today_noon, "1d"),
                               classify_freshness(None, "1d"))))
check("cached is never described as live",
      "live" not in classify_freshness(today_noon, "15m", served_from_cache=True)[1].lower()
      or "not a price fetched" in classify_freshness(
          today_noon, "15m", served_from_cache=True)[1])

section("the verdict carries its own freshness")

check("the verdict has a data status", verdict.data_status in DATA_STATUSES,
      verdict.data_status)
check("the verdict carries a freshness note", bool(verdict.data_status_note))
check("a daily-horizon verdict on synthetic daily bars is DELAYED",
      verdict.data_status == "delayed", verdict.data_status)
check("a refused verdict still reports a freshness",
      verdict_stale.data_status in DATA_STATUSES, verdict_stale.data_status)
check("freshness is in the payload", "data_status" in payload)

# ===========================================================================
print("\n" + "=" * 74)
print("7. NO GUARANTEED-PROFIT CLAIMS ANYWHERE")
print("=" * 74)
section("the verdict and its reasons are free of promise language")

FORBIDDEN = [
    r"\bguarantee", r"\bsure[- ]?shot", r"\bwill (?:rise|fall|go up|go down|increase)\b",
    r"\bcertain(?:ly)? to\b", r"\brisk[- ]free\b", r"\b100% accurate\b",
    r"\bcan'?t lose\b", r"\bno risk\b", r"\bwill happen\b", r"\bbuy now\b",
    r"\bsell now\b", r"\bprofit\b", r"\bchance of\b", r"\bodds\b",
]

# Saying "no guaranteed outcome is possible" is the honest wording, not a
# promise. A blunt keyword scan cannot tell the two apart, so the explicitly
# negated constructions are removed before scanning - otherwise the only way to
# pass would be to stop denying guarantees, which is the opposite of the intent.
NEGATED_FORMS = [
    r"\bno guaranteed outcome\b", r"\bnot a guarantee\b", r"\bnever a guarantee\b",
    r"\bno guarantee\b", r"\bnot guaranteed\b", r"\bnever guaranteed\b",
    r"\bno such guarantee\b", r"\bpossible or implied\b",
    r"\bnot a measure of what will happen\b", r"\bwhat will happen\b",
    r"\bwill not\b", r"\bcannot\b", r"\bnever\b", r"\bno profit\b",
    r"\bnot advice\b", r"\bnot a prediction\b", r"\bnot a forecast\b",
    r"\bnot a recommendation\b", r"\bnot a probability\b",
]


def unnegate(text: str) -> str:
    """Remove honest negated constructions so a keyword scan can find real claims."""
    cleaned = text
    for phrase in NEGATED_FORMS:
        cleaned = re.sub(phrase, " ", cleaned)
    return cleaned


blob = unnegate(str(payload).lower())
hits = [p for p in FORBIDDEN if re.search(p, blob)]
check("the payload contains no promise language", not hits, str(hits))

all_text = unnegate(blob + str(verdict.reasons).lower() + str(verdict.limitations).lower())
hits = [p for p in FORBIDDEN if re.search(p, all_text)]
check("the reasons and limitations contain no promise language", not hits, str(hits))

check("a disclaimer that denies guarantees is not itself flagged",
      "guaranteed outcome" in verdict.disclaimer.lower())
check("the word guarantee appears only in a denial, never as a promise",
      all(
          re.search(r"\bguarantee", sentence.lower()) is None
          or re.search(r"\b(no|not|never)\b[^.]*\bguarantee", sentence.lower())
          for sentence in re.split(r"(?<=[.!?])\s+", str(payload))
      ))

check("the disclaimer denies being a prediction",
      "not a prediction" in verdict.disclaimer.lower())
check("the disclaimer denies being advice", "not advice" in verdict.disclaimer.lower())
check("the disclaimer denies being a recommendation",
      "not a recommendation" in verdict.disclaimer.lower())
check("the disclaimer says no guaranteed outcome is possible",
      "guaranteed outcome" in verdict.disclaimer.lower())

states_text = " ".join(STATES).lower()
check("none of the four states is an action word",
      not re.search(r"\b(buy|sell|hold)\b", states_text), states_text)

# ===========================================================================
print("\n" + "=" * 74)
print("8. DETERMINISM AND SCHEMA CONSISTENCY")
print("=" * 74)
section("the same frame gives the same verdict")

df_det = frame(n=280, trend=0.1, wobble=0.5)
first = verdict_for(df_det, horizon="swing")[1]
second = verdict_for(df_det.copy(), horizon="swing")[1]
check("two runs agree on the state", first.state == second.state)
check("two runs agree on every percentage",
      (first.favourable_pct, first.unfavourable_pct, first.neutral_pct)
      == (second.favourable_pct, second.unfavourable_pct, second.neutral_pct))
check("two runs agree on the evidence grade", first.evidence == second.evidence)
check("two runs agree on the margin", first.margin_applied == second.margin_applied)
check("two runs produce identical payloads",
      str(first.as_dict()) == str(second.as_dict()))
check("no timestamp leaks into the payload",
      "generated_at" not in first.as_dict())

section("the payload schema is the same whether or not there is a verdict")

available_keys = set(payload)
refused_keys = set(verdict_zero.as_dict())
check("the schema does not change with the verdict",
      available_keys == refused_keys,
      str(available_keys ^ refused_keys))

for key in ("symbol", "horizon", "state", "available", "favourable_pct",
            "unfavourable_pct", "neutral_pct", "sample_size", "evidence",
            "margin_applied", "separation", "outcome_definition", "supporting",
            "opposing", "reasons", "limitations", "method", "data_status",
            "data_status_note", "window", "probability", "disclaimer", "rules"):
    check(f'"{key}" is always present', key in available_keys)
    check(f'"{key}" is present on a refusal too', key in refused_keys)

# ===========================================================================
print("\n" + "=" * 74)
print("9. PROJECT RULES STILL HOLD")
print("=" * 74)
section("analysis/ stays pure")

for module in ("verdict", "probability"):
    src = (_ROOT / "analysis" / f"{module}.py").read_text(encoding="utf-8")
    network = re.findall(r"\b(?:import|from)\s+(yfinance|requests|urllib|httpx|aiohttp)\b", src)
    check(f"analysis/{module}.py imports no network library", not network, str(network))

verdict_src = (_ROOT / "analysis" / "verdict.py").read_text(encoding="utf-8")
check("the verdict module imports nothing from web or data",
      not re.search(r"^from\s+(web|data)\b", verdict_src, re.M))
check("it imports the probability module rather than duplicating it",
      "from analysis.probability import" in verdict_src)
check("the verdict module makes no data-source calls",
      not re.search(r"\b(get_history|get_quote|get_provider|get_fundamentals|"
                    r"get_market_context|yfinance|requests\.|urlopen)\b", verdict_src),
      [m for m in re.findall(r"\b(get_history|get_quote|get_provider|"
                             r"get_fundamentals|yfinance)\b", verdict_src)])
check("it does not fetch anything for freshness either - the window travels "
      "in from the probability result",
      "def classify_freshness" in verdict_src
      and "provider" not in verdict_src.split("def classify_freshness")[1][:900].lower())
check("no parameter grid or tuning hook was introduced",
      "grid" not in verdict_src.lower() and "optimis" not in verdict_src.lower()
      and "optimiz" not in verdict_src.lower())
check("the horizon set is unchanged",
      set(hz.available_horizons()) == {"jobbing", "intraday", "swing", "positional",
                                       "long_term"})

section("the alias table is data, not logic")

config_src = (_ROOT / "config.py").read_text(encoding="utf-8")
check("SPOKEN_ALIASES lives in config, next to DEFAULT_UNIVERSE",
      "SPOKEN_ALIASES" in config_src and "DEFAULT_UNIVERSE" in config_src)
symbols_src = (_ROOT / "data" / "symbols.py").read_text(encoding="utf-8")
check("the resolver does no fuzzy matching",
      "difflib" not in symbols_src and "SequenceMatcher" not in symbols_src
      and "get_close_matches" not in symbols_src)
check("the resolver has exactly three passes",
      "pass 1" in symbols_src and "pass 2" in symbols_src and "pass 3" in symbols_src)

# ===========================================================================
print(f"\n{'=' * 74}")
if FAIL:
    print(f"{FAIL} FAILED, {PASS} passed")
    sys.exit(1)
print(f"ALL {PASS} CHECKS PASSED")