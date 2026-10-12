"""
PROBABILITY + EVIDENCE
=======================
A historical conditional frequency, and an honest account of how much it is
worth.

WHAT THIS IS, WORDED PRECISELY
------------------------------
    "When NEXUS's own rule for this horizon fired, here is how often the market
    went up, down or sideways over the next N bars, measured over the history
    available."

That is a description of the past. It is not a forecast, it is not a probability
of the future, and the same inputs on a different day will give a different
answer. The words "chance", "odds" and "likely" appear nowhere in the output,
because all three invite reading it as a prediction.

WHY THE EVENT IS THE STRATEGY'S OWN SIGNAL
------------------------------------------
The conditioning event is the horizon's registered strategy firing - the same
`strategies/` code the backtest engine already runs, through the same
`prepare()` and `generate_signals()`. Nothing here re-implements an indicator, so
there is no second copy of a rule that could drift from the first. The trade
setup's entry condition and this engine's event condition are the same condition.

The engine reads the price outcome that FOLLOWS each signal, which is a different
question from the one the backtest asks (would holding have paid?). It is the
same evidence, asked a way a reader can follow.

TWO POPULATIONS, BOTH SHOWN
---------------------------
    CONDITIONAL - bars where the rule fired. This is the interesting one, and it
                  is usually the small one.
    BASELINE    - every bar in the window, signal or not. This is what usually
                  happens, with a large sample.

Reporting only the conditional figure would overstate everything: a rule that
fires 26 times is being asked to speak for the whole history. Showing both, with
their sample sizes, lets a reader see the difference between "this happened" and
"this happens".

THE NEUTRAL BAND IS MEASURED, NOT ASSUMED
-----------------------------------------
A move smaller than a quarter of the stock's own ATR is called sideways. Using
ATR rather than a fixed percentage means the band scales with the instrument
instead of treating a 0.4% wiggle in a quiet stock and in a volatile one as the
same event. The band used is reported alongside the result, because a percentage
without its definition of "sideways" is not interpretable.

INSUFFICIENT DATA IS A REAL ANSWER
----------------------------------
The most likely result on a large-cap Indian equity at some horizons is
INSUFFICIENT DATA, and that is the feature working rather than failing. A rule
that fired 6 times in five years cannot support a percentage; reporting one
anyway is the exact failure this project exists to avoid. The thresholds are
stated as constants so the refusal is inspectable.

NOTHING IS INVENTED
-------------------
Prices, dates, sample counts and percentages all come from the frame handed in.
If the forward window does not fit, the engine refuses rather than shortening it.
If a level or a probability cannot be derived from data present, it is absent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from analysis.base import BEARISH, BULLISH, INSUFFICIENT_DATA, MIXED, NEUTRAL, SIDEWAYS
from engine import indicators

#: The counterpart to INSUFFICIENT_DATA, stated here so the two cannot drift.
#: `analysis.base` has no positive constant because no other module needs one.
AVAILABLE = "available"

# ---------------------------------------------------------------------------
# Parameters. Every one is a stated choice, not a measurement.
# ---------------------------------------------------------------------------

#: Bars to look forward for each horizon, so "the next move" means the same
#: thing on every screen. Roughly one holding period, derived from the horizon's
#: own description and recorded here so it can be argued with.
FORWARD_BARS = {
    "jobbing": 12,      # ~1 hour at 5m
    "intraday": 8,      # ~2 hours at 15m, about one session
    "swing": 5,         # ~1 week on daily bars
    "positional": 21,   # ~1 month on daily bars
    "long_term": 4,     # ~1 month on weekly bars
}

#: A move smaller than this fraction of ATR counts as sideways, not as a
#: direction. A quarter of the average true range is well inside the noise.
NEUTRAL_BAND_ATR = 0.25

#: Minimum conditional observations before a conditional percentage is given at
#: all. Below this the count is dominated by individual outcomes.
MIN_CONDITIONAL_SAMPLES = 30

#: Minimum observations for the unconditional baseline. Far lower, because it
#: counts every bar.
MIN_BASELINE_SAMPLES = 60

#: Observations needed before the outcome range is quoted at all.
MIN_RANGE_SAMPLES = 40

#: Sample sizes at which evidence is graded. Stated, not tuned to taste.
HIGH_SAMPLE = 100
MEDIUM_SAMPLE = 40

#: If the observed rate sits within this distance of an even split, the result
#: is a coin flip and the evidence is downgraded however large the sample. A
#: large sample that says nothing is not strong evidence of nothing.
COIN_FLIP_BAND = 0.07

#: How stale the newest bar may be before the data is treated as unusable, in
#: calendar days. Generous enough for a long weekend, tight enough to catch a
#: source that has silently stopped updating.
MAX_DATA_AGE_DAYS = 12

DISCLAIMER = (
    "A historical frequency measured on NEXUS's own rule over past data. It is "
    "not a forecast, not a probability of what happens next, and not advice. "
    "Past frequencies do not persist, and the same inputs on another day give a "
    "different answer. Use it to understand the evidence behind a reading, not "
    "to decide what to do."
)


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
@dataclass
class Population:
    """One measured set of forward outcomes.

    `reportable` is the honesty control. When the sample is too small to support
    a percentage, the COUNTS are still kept - they are what was actually
    observed, and hiding them would lose real information - but every percentage
    returns None.

    This separation exists because of a real defect it fixed. The engine marked
    a 12-observation conditional as `insufficient data` while still publishing
    `favourable_pct: 100.0` beside it. Two contradictory numbers on one screen:
    a percentage the engine had just declared it could not support, sitting next
    to the refusal. A reader who looked at the big green 100% would be looking
    at twelve observations, not at evidence.
    """

    name: str
    description: str
    favourable: int = 0
    unfavourable: int = 0
    neutral: int = 0
    reportable: bool = True

    @property
    def total(self) -> int:
        return self.favourable + self.unfavourable + self.neutral

    @property
    def favourable_pct(self) -> Optional[float]:
        if not self.reportable or not self.total:
            return None
        return round(self.favourable / self.total * 100.0, 1)

    @property
    def unfavourable_pct(self) -> Optional[float]:
        if not self.reportable or not self.total:
            return None
        return round(self.unfavourable / self.total * 100.0, 1)

    @property
    def neutral_pct(self) -> Optional[float]:
        if not self.reportable or not self.total:
            return None
        return round(self.neutral / self.total * 100.0, 1)

    @property
    def directional_pct(self) -> Optional[float]:
        """Share of outcomes that actually resolved a direction."""
        decided = self.favourable + self.unfavourable
        if not self.reportable or not decided:
            return None
        return round(self.favourable / decided * 100.0, 1)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "reportable": self.reportable,
            "sample_size": self.total,
            "favourable_pct": self.favourable_pct,
            "unfavourable_pct": self.unfavourable_pct,
            "neutral_pct": self.neutral_pct,
            "directional_pct": self.directional_pct,
            "counts": {"favourable": self.favourable, "unfavourable": self.unfavourable,
                       "neutral": self.neutral},
        }


@dataclass
class Probability:
    """The result, always explainable and always traceable."""

    symbol: str
    horizon: str
    interval: str
    state: str = INSUFFICIENT_DATA
    conditional: Population = field(default_factory=lambda: Population("", ""))
    baseline: Population = field(default_factory=lambda: Population("", ""))
    evidence: str = "LOW"
    evidence_rules: list[str] = field(default_factory=list)
    forward_bars: int = 0
    neutral_band_pct: Optional[float] = None
    window_start: Optional[str] = None
    window_end: Optional[str] = None
    window_bars: int = 0
    signal_bars: int = 0
    outcome_range_pct: Optional[dict] = None
    supporting: list[str] = field(default_factory=list)
    opposing: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    method: str = ""
    disclaimer: str = DISCLAIMER

    @property
    def available(self) -> bool:
        return self.state != INSUFFICIENT_DATA

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol, "horizon": self.horizon,
            "interval": self.interval, "state": self.state, "available": self.available,
            "conditional": self.conditional.as_dict(),
            "baseline": self.baseline.as_dict(),
            "evidence": self.evidence,
            "evidence_rules": list(self.evidence_rules),
            "forward_bars": self.forward_bars,
            "neutral_band_pct": self.neutral_band_pct,
            "window": {"start": self.window_start, "end": self.window_end,
                       "bars": self.window_bars, "signal_bars": self.signal_bars},
            "outcome_range_pct": self.outcome_range_pct,
            "supporting": list(self.supporting),
            "opposing": list(self.opposing),
            "reasons": list(self.reasons),
            "method": self.method,
            "disclaimer": self.disclaimer,
            "thresholds": {
                "min_conditional_samples": MIN_CONDITIONAL_SAMPLES,
                "min_baseline_samples": MIN_BASELINE_SAMPLES,
                "min_range_samples": MIN_RANGE_SAMPLES,
                "high_sample": HIGH_SAMPLE,
                "medium_sample": MEDIUM_SAMPLE,
                "coin_flip_band": COIN_FLIP_BAND,
                "neutral_band_atr": NEUTRAL_BAND_ATR,
            },
        }


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------
def _forward_returns(close: pd.Series, bars: int) -> np.ndarray:
    """
    Return over the next `bars` bars, aligned to the bar the signal fired on.

    The last `bars` entries are NaN because there is no future for them, and
    they are excluded rather than clamped or carried forward. Measuring forward
    from the final bar of the frame is not possible with the data on hand, and
    inventing an outcome for it would be the whole failure this module avoids.

    A non-positive close produces NaN for the same reason, and this is not a
    theoretical case: a zero or negative print raises `ZeroDivisionError` from the
    division below, which takes the whole endpoint down. A return measured from a
    price of zero is undefined rather than infinite, so it is left unmeasured and
    drops out of the counts, exactly like a missing bar.
    """
    values = close.to_numpy(dtype=float)
    if len(values) <= bars:
        return np.full(len(values), np.nan)

    # A denominator of zero or below is undefined, not a huge number, so those
    # bars are made NaN before the division rather than after it.
    with np.errstate(divide="ignore", invalid="ignore"):
        base = np.where(values > 0, values, np.nan)

    future = np.full(len(values), np.nan, dtype=float)
    future[:-bars] = values[bars:] / base[:-bars] - 1.0
    return future


def _classify(returns: np.ndarray, band: float) -> tuple[int, int, int]:
    """Split measured outcomes three ways against a measured noise band."""
    valid = returns[~np.isnan(returns)]
    if len(valid) == 0:
        return 0, 0, 0
    favourable = int((valid > band).sum())
    unfavourable = int((valid < -band).sum())
    neutral = int(len(valid) - favourable - unfavourable)
    return favourable, unfavourable, neutral


def _stale_days(index: pd.DatetimeIndex) -> Optional[float]:
    """How old the newest bar is, in calendar days."""
    try:
        last = index[-1]
        if hasattr(last, "tzinfo") and last.tzinfo is None:
            last = last.tz_localize("UTC")
        return max(0.0, (pd.Timestamp.now(tz=last.tz) - last).total_seconds() / 86400.0)
    except Exception:
        return None


def _quartiles(returns: np.ndarray) -> Optional[dict]:
    """Empirical quartiles of the measured outcomes, in percent."""
    valid = returns[~np.isnan(returns)]
    if len(valid) < MIN_RANGE_SAMPLES:
        return None
    p10, p25, p50, p75, p90 = (float(np.percentile(valid, q)) * 100.0
                               for q in (10, 25, 50, 75, 90))
    return {"p10": round(p10, 2), "p25": round(p25, 2), "median": round(p50, 2),
            "p75": round(p75, 2), "p90": round(p90, 2),
            "samples": int(len(valid))}


# ---------------------------------------------------------------------------
# Evidence grading. Explicit rules, applied in order, all of them reported.
# ---------------------------------------------------------------------------
def grade(pop: Population, min_samples: int) -> tuple[str, list[str]]:
    """
    Grade a population as LOW, MEDIUM or HIGH by stated rules.

    The rules are returned with the grade so a reader can disagree with the
    rule rather than only with the letter. Grading on sample size alone would
    be wrong: two hundred observations that say nothing are not strong evidence
    of nothing, so a near-even split downgrades the grade regardless of n.
    """
    rules: list[str] = []
    n = pop.total

    if n >= HIGH_SAMPLE:
        grade_ = "HIGH"
        rules.append(f"{n} observations is at or above {HIGH_SAMPLE}, the HIGH threshold.")
    elif n >= MEDIUM_SAMPLE:
        grade_ = "MEDIUM"
        rules.append(f"{n} observations is at or above {MEDIUM_SAMPLE} but below "
                     f"{HIGH_SAMPLE}, the MEDIUM threshold.")
    else:
        grade_ = "LOW"
        rules.append(f"{n} observations is below {MEDIUM_SAMPLE}, so the grade is LOW "
                     "whatever the split looks like.")

    if n < min_samples:
        rules.append(f"Below the {min_samples} observations this population needs "
                     "before it is reported at all.")
        return grade_, rules

    decided = pop.favourable + pop.unfavourable
    if decided:
        share = pop.favourable / decided
        if abs(share - 0.5) <= COIN_FLIP_BAND:
            grade_ = "LOW"
            rules.append(
                f"Downgraded to LOW: {share * 100:.1f}% of decided outcomes went one "
                f"way, which is within {COIN_FLIP_BAND * 100:.0f} points of an even "
                "split. A large sample that says nothing is not strong evidence."
            )
        else:
            rules.append(f"{share * 100:.1f}% of decided outcomes went one way, "
                         f"more than {COIN_FLIP_BAND * 100:.0f} points from even.")

    return grade_, rules


# ---------------------------------------------------------------------------
# Factors, read from the report already produced
# ---------------------------------------------------------------------------
def module_data(report, module: str) -> dict:
    """The `data` dict of one module's Evidence, or an empty dict if absent.

    Public because `analysis.assessment` reads the same report to attribute a
    factor to the module that produced it. Duplicating this lookup would be the
    exact class of second implementation this codebase avoids - and a wrong one
    here is silent, returning an empty factor list that looks like "the modules
    found nothing" rather than "the lookup was wrong".

    Accepts either an `Evidence` object or an already-serialised dict, because
    the web layer hands over the former and the tests the latter. A dict entry
    carrying a nested `data` is read as serialised Evidence; a dict without one
    is taken as the data itself.
    """
    entry = (report or {}).get(module)
    if entry is None:
        return {}
    if isinstance(entry, dict):
        inner = entry.get("data")
        return inner if isinstance(inner, dict) else entry
    inner = getattr(entry, "data", None)
    return inner if isinstance(inner, dict) else {}


def module_verdict(report, module: str) -> str:
    """A module's verdict, whichever form the entry arrives in."""
    entry = (report or {}).get(module)
    if entry is None:
        return ""
    value = getattr(entry, "verdict", None)
    if isinstance(value, str) and value:
        return value
    if isinstance(entry, dict):
        return entry.get("verdict", "") or ""
    return ""


def module_sufficient(report, module: str) -> bool:
    """True when the module actually produced a reading for this symbol."""
    entry = (report or {}).get(module)
    if entry is None:
        return False
    verdict = module_verdict(report, module)
    return bool(verdict) and verdict != INSUFFICIENT_DATA


def collect_factors(report: dict) -> tuple[list[str], list[str]]:
    """
    Supporting and opposing factors, taken from the analysis already run.

    Nothing is generated here. Every line restates a number the analysis modules
    have already computed, pointed in the direction it points. A factor the
    modules did not establish is simply not listed - absence is not evidence of
    absence, and the caller says so when the list comes back empty.

    The module names and keys read here were taken from the live report, not
    assumed: the modules are `technical`, `trend`, `volume`, `support_resistance`,
    `candlestick`, `market_context` and `risk`, and `direction` lives in a
    module's `data` dict rather than at Evidence level. There is no `momentum`
    module, so momentum is read from `technical`'s RSI, which is what the
    Analysis screen shows the user for it anyway.
    """
    supporting: list[str] = []
    opposing: list[str] = []

    # ---- trend: the direction the modules actually read --------------------
    tdata = module_data(report, "trend")
    direction = tdata.get("direction")
    strength = tdata.get("strength")
    structure = tdata.get("structure")
    # `structure` is a dict of swing geometry, not a phrase. Printing it raw
    # would dump four decimal prices into a sentence meant to be read at a
    # glance, so only the named pattern is lifted out of it.
    pattern = structure.get("pattern") if isinstance(structure, dict) else structure
    detail = " ".join(str(part) for part in (pattern, strength)
                      if part and str(part) != "None")
    if direction == BULLISH:
        supporting.append(f"Trend reads {direction}"
                          + (f" ({detail})." if detail else "."))
    elif direction == BEARISH:
        opposing.append(f"Trend reads {direction}"
                        + (f" ({detail})." if detail else "."))
    elif direction in (MIXED, NEUTRAL, SIDEWAYS):
        opposing.append(f"Trend is unresolved ({direction}); there is no direction "
                        "to lean on.")

    # ---- momentum, as the Analysis screen reports it -----------------------
    tech = module_data(report, "technical")
    rsi = tech.get("rsi_14")
    if isinstance(rsi, (int, float)) and not isinstance(rsi, bool):
        if rsi >= 60:
            supporting.append(f"RSI(14) is {rsi:.1f}, above the midpoint.")
        elif rsi <= 40:
            opposing.append(f"RSI(14) is {rsi:.1f}, below the midpoint.")
        else:
            opposing.append(f"RSI(14) is {rsi:.1f}, mid-range and confirming nothing.")

    # ---- participation -----------------------------------------------------
    vdata = module_data(report, "volume")
    relative = vdata.get("relative_volume")
    if isinstance(relative, (int, float)) and not isinstance(relative, bool):
        if relative < 0.7:
            opposing.append(f"Volume is light at {relative:.2f}x its recent average, "
                            "so the move is not being confirmed by participation.")
        elif relative > 1.5:
            supporting.append(f"Volume is elevated at {relative:.2f}x its recent average.")
        else:
            supporting.append(f"Volume is near its average at {relative:.2f}x, so "
                            "participation is normal.")

    # ---- where price sits relative to the levels the modules found ---------
    ldata = module_data(report, "support_resistance")
    if ldata.get("at_support") is True and isinstance(
            ldata.get("distance_to_support_pct"), (int, float)):
        supporting.append(f"Price is sitting on its own support level "
                          f"({ldata['distance_to_support_pct']:.2f}% from it).")
    elif ldata.get("at_resistance") is True and isinstance(
            ldata.get("distance_to_resistance_pct"), (int, float)):
        opposing.append(f"Price is sitting on its own resistance level "
                        f"({ldata['distance_to_resistance_pct']:.2f}% from it).")

    # ---- the broader market, only when the modules relate this stock to it --
    cdata = module_data(report, "market_context")
    alignment = cdata.get("alignment_with_stock")
    market = cdata.get("direction")
    if alignment == "aligned" and market:
        (supporting if market == BULLISH else opposing).append(
            f"The broader market is {market} and this stock is aligned with it.")
    elif alignment == "against" and market:
        opposing.append(f"This stock is trading against a {market} market.")

    # ---- volatility, which changes what a frequency is worth ---------------
    rdata = module_data(report, "risk")
    if str(rdata.get("volatility_regime", "")).lower() in ("high", "very high"):
        opposing.append(f"Volatility is {rdata.get('volatility_regime')}, so outcomes "
                        "are wider and a frequency says less about any one bar.")
    gaps = rdata.get("gap_behaviour") or {}
    if isinstance(gaps, dict) and gaps.get("available"):
        worst = gaps.get("max_down_gap_pct")
        if isinstance(worst, (int, float)) and not isinstance(worst, bool):
            opposing.append(f"A worst overnight gap of {worst:.2f}% means a single "
                            "session can break any regularity in this data.")

    return supporting, opposing


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def assess_probability(
    df: pd.DataFrame,
    signals: pd.Series,
    symbol: str,
    horizon_key: str,
    interval: str,
    report: dict | None = None,
) -> Probability:
    """
    Measure the historical frequency for one symbol at one horizon.

    Args:
        df:        OHLCV history, ascending.
        signals:   per-bar signal from the horizon's strategy. Non-zero marks an
                   event. This is the SAME series the backtest engine trades on,
                   so the event condition and the entry condition cannot diverge.
        symbol:    for labelling.
        horizon_key: key into FORWARD_BARS.
        interval:  bar size, for labelling.
        report:    the analysis report, read only for supporting/opposing factors.

    Returns:
        A Probability. `available` is False with the reason in `reasons` whenever
        the evidence cannot carry a number.
    """
    result = Probability(symbol=symbol, horizon=horizon_key, interval=interval)

    bars = FORWARD_BARS.get(horizon_key)
    if not bars:
        result.reasons.append(
            f"No forward window is defined for horizon {horizon_key!r}. Known: "
            f"{', '.join(FORWARD_BARS)}.")
        return result
    result.forward_bars = bars

    if df is None or df.empty:
        result.reasons.append("No price history was supplied.")
        return result

    required = {"close", "open", "high", "low", "volume"}
    missing = required - set(df.columns)
    if missing:
        result.reasons.append(f"The price frame is missing columns: {sorted(missing)}.")
        return result

    if len(df) <= bars + 10:
        result.reasons.append(
            f"{len(df)} bars are available and {bars + 1} are needed just to have one "
            "measurable outcome, so no frequency can be computed."
        )
        return result

    # ---- data quality, checked before anything is derived -------------------
    close = df["close"].astype(float)
    if close.isna().any():
        result.reasons.append(
            f"{int(close.isna().sum())} of {len(close)} bars have no close price. "
            "An incomplete series cannot be measured."
        )
        return result

    age = _stale_days(df.index)
    # The window is recorded BEFORE the staleness test, so that a refusal for
    # being too old still knows when its newest bar was stamped. Without this the
    # freshness label has nothing to work from and falls back to "data
    # unavailable" - which is a different and misleading thing to say about data
    # that exists and is simply too old.
    result.window_start = str(df.index[0])
    result.window_end = str(df.index[-1])
    result.window_bars = int(len(df))

    if age is not None and age > MAX_DATA_AGE_DAYS:
        result.reasons.append(
            f"The newest bar is {age:.1f} days old, beyond the {MAX_DATA_AGE_DAYS}-day "
            "limit. The source has probably stopped updating, and measuring stale data "
            "would be measuring nothing."
        )
        return result

    # ---- the neutral band, from the instrument's own volatility -------------
    atr_series = indicators.atr(df["high"].astype(float),
                                df["low"].astype(float),
                                close, period=14)
    last_atr = atr_series.iloc[-1] if len(atr_series) else float("nan")
    last_close = float(close.iloc[-1])
    # ATR as a share of price needs a price to divide by. A zero or negative
    # close is not a price at all, and dividing by it raises ZeroDivisionError
    # which takes the entire endpoint down - so the band is declared undefined and
    # the run refuses, rather than crashing on bad input.
    if (last_atr and last_atr == last_atr and float(last_atr) > 0
            and last_close > 0 and math.isfinite(last_close)):
        band = NEUTRAL_BAND_ATR * float(last_atr) / last_close
    else:
        result.reasons.append(
            f"The last close is {last_close!r}, which is not a usable price, so ATR "
            "cannot be expressed as a share of it and the sideways band is "
            "undefined. No outcome could be classified.")
        return result
    result.neutral_band_pct = round(band * 100.0, 3)

    # ---- measure both populations from the same frame ----------------------
    forward = _forward_returns(close, bars)

    aligned = pd.Series(signals, index=df.index).reindex(df.index).fillna(0.0)
    event = (aligned != 0).to_numpy()
    result.signal_bars = int(event.sum())

    f, u, n = _classify(forward[event], band)
    result.conditional = Population(
        name="When this rule fired",
        description=f"bars where the {horizon_key} rule signalled, measured over the "
                    f"next {bars} bars",
        favourable=f, unfavourable=u, neutral=n)

    f, u, n = _classify(forward, band)
    result.baseline = Population(
        name="All bars",
        description=f"every bar in the window, measured over the next {bars} bars",
        favourable=f, unfavourable=u, neutral=n)

    result.outcome_range_pct = _quartiles(forward[event] if event.any() else forward)

    result.method = (
        f"Forward {bars}-bar return measured on {int((~np.isnan(forward)).sum())} bars. "
        f"Outcome classified against a {result.neutral_band_pct}% sideways band, which is "
        f"{NEUTRAL_BAND_ATR} x ATR(14) as a share of price. Conditional uses the "
        f"{horizon_key} strategy's own signal series; baseline uses every bar."
    )

    result.supporting, result.opposing = collect_factors(report or {})

    # ---- decide whether the evidence can carry a number --------------------
    if result.conditional.total < MIN_CONDITIONAL_SAMPLES:
        result.state = INSUFFICIENT_DATA
        # The counts stay; the percentages go. Publishing "100% favourable" from
        # twelve observations directly beside a refusal to report a percentage is
        # the one way this feature could mislead, so it cannot happen.
        result.conditional.reportable = False
        result.reasons.append(
            f"The {horizon_key} rule fired on {result.conditional.total} measurable "
            f"bar(s) in this window, and {MIN_CONDITIONAL_SAMPLES} are needed before a "
            "percentage is reported. A count that small is a handful of individual "
            "outcomes, not a frequency. The counts are shown instead of a percentage."
        )
        result.evidence, result.evidence_rules = grade(
            result.conditional, MIN_CONDITIONAL_SAMPLES)
        return result

    if result.baseline.total < MIN_BASELINE_SAMPLES:
        result.state = INSUFFICIENT_DATA
        result.conditional.reportable = False
        result.baseline.reportable = False
        result.reasons.append(
            f"Only {result.baseline.total} measurable bars in the window; "
            f"{MIN_BASELINE_SAMPLES} are needed for the baseline."
        )
        result.evidence, result.evidence_rules = grade(
            result.conditional, MIN_CONDITIONAL_SAMPLES)
        return result

    result.state = AVAILABLE
    result.evidence, result.evidence_rules = grade(result.conditional,
                                                   MIN_CONDITIONAL_SAMPLES)
    base_grade, base_rules = grade(result.baseline, MIN_BASELINE_SAMPLES)

    result.reasons.append(
        f"Conditional sample: {result.conditional.total} bars where the rule fired "
        f"(evidence {result.evidence})."
    )
    result.reasons.append(
        f"Baseline sample: {result.baseline.total} bars in total "
        f"(evidence {base_grade})."
    )
    if result.evidence != base_grade:
        result.reasons.append(
            f"The two differ because the rule fires on a subset of bars. Where the "
            f"conditional evidence is {result.evidence} and the baseline is "
            f"{base_grade}, the smaller sample is the reason."
        )
    result.evidence_rules.extend(f"[baseline] {rule}" for rule in base_rules)

    if not result.supporting and not result.opposing:
        result.reasons.append(
            "No supporting or opposing factors were available from the analysis, so "
            "none are listed. None is not the same as none."
        )

    return result


__all__ = [
    "COIN_FLIP_BAND",
    "DISCLAIMER",
    "FORWARD_BARS",
    "HIGH_SAMPLE",
    "MAX_DATA_AGE_DAYS",
    "MEDIUM_SAMPLE",
    "MIN_BASELINE_SAMPLES",
    "MIN_CONDITIONAL_SAMPLES",
    "MIN_RANGE_SAMPLES",
    "NEUTRAL_BAND_ATR",
    "Population",
    "Probability",
    "assess_probability",
    "collect_factors",
    "grade",
    "module_data",
    "module_sufficient",
    "module_verdict",
]