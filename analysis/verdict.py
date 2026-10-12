"""
NEXUS VERDICT
=============

A single word - FAVOURABLE, NEUTRAL, UNFAVOURABLE or INSUFFICIENT EVIDENCE -
derived from the probability engine's measured numbers.

WHAT A VERDICT IS, AND WHAT IT IS NOT
--------------------------------------
It is a reading of the evidence already computed by `analysis.probability`. It
introduces no new measurement, no new data fetch, and no new indicator.

It is NOT a recommendation, and it is deliberately not a word like BUY or SELL.
Those name an action; this names a direction the historical evidence leaned. The
word FAVOURABLE means "in the measured comparable cases, the favourable outcome
occurred more often than the adverse one, by enough of a margin to be worth
saying at this sample size" - which is a much narrower claim than "this will go
up", and the UI shows the percentages beside it so the reader can see how wide
that gap actually was.

THE MARGINS ARE DECISION THRESHOLDS, NOT PROBABILITIES
-----------------------------------------------------
`MARGIN_BY_EVIDENCE` holds how far the favourable share must beat the unfavourable
share before a directional verdict is given, and it tightens or loosens with the
evidence grade:

    LOW    needs 20 points   a thin sample should not produce a confident word
    MEDIUM needs 10 points
    HIGH   needs  5 points   a large sample can carry a small honest gap

20 points is a difference in how often something happened. It is not a claim
about the future, and no number here is ever presented as a chance or an odds.

WHY LOW EVIDENCE STILL GETS A VERDICT
-------------------------------------
The evidence grade and the verdict are separate axes, on purpose. Suppressing the
verdict below MEDIUM would mean a large-but-uninformative sample and a
small-but-decisive one both produce no answer, and the reader loses the
information that the small sample actually pointed somewhere. Instead the
margin widens, the grade is displayed next to the verdict, and the card says in
plain words that the sample is thin.

INSUFFICIENT EVIDENCE IS A VERDICT
----------------------------------
Not an error and not an empty state. When the probability engine declined - too
few comparable observations, no qualifying signals, a hole in the history, data
older than the staleness limit - the verdict is INSUFFICIENT EVIDENCE and its
reasons are the probability engine's reasons, passed through unchanged. The
verdict layer never manufactures a substitute.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from analysis.base import INSUFFICIENT_DATA
from analysis.probability import (
    COIN_FLIP_BAND,
    MAX_DATA_AGE_DAYS,
    MIN_CONDITIONAL_SAMPLES,
    MIN_RANGE_SAMPLES,
    NEUTRAL_BAND_ATR,
    FORWARD_BARS,
    Probability,
)

# ---------------------------------------------------------------------------
# The four states. `analysis.base` has no positive constants because no other
# module needed one; these are declared here so the UI and the spoken response
# both bind to the same strings instead of each writing their own.
# ---------------------------------------------------------------------------
FAVOURABLE = "favourable"
NEUTRAL = "neutral"
UNFAVOURABLE = "unfavourable"
INSUFFICIENT_EVIDENCE = "insufficient evidence"

STATES = (FAVOURABLE, NEUTRAL, UNFAVOURABLE, INSUFFICIENT_EVIDENCE)

#: How far ahead the favourable share must be of the unfavourable share, by
#: evidence grade. Stated here, published in the payload, and asserted against
#: the grading rules in `tests/test_verdict.py`.
MARGIN_BY_EVIDENCE = {"HIGH": 5.0, "MEDIUM": 10.0, "LOW": 20.0}

#: Grade assumed if the probability engine somehow produced no grade. LOW is the
#: honest default: it demands the widest margin.
DEFAULT_EVIDENCE = "LOW"

#: Outcome wording. This is the "explicit outcome definition" the result carries,
#: so a reader is never left guessing what counted as favourable.
OUTCOME_DEFINITION = {
    "forward_bars": FORWARD_BARS,
    "favourable": (
        "the price was higher than it was at the moment the rule fired, by more "
        "than the sideways band, {forward_bars} bars later"
    ),
    "unfavourable": (
        "the price was lower than it was at the moment the rule fired, by more "
        "than the sideways band, {forward_bars} bars later"
    ),
    "neutral": (
        "the price moved by less than the sideways band, which is "
        f"{NEUTRAL_BAND_ATR} x ATR(14) as a share of price, so the direction was "
        "not meaningful"
    ),
    "measured_on": (
        "every bar in the window where this horizon's own strategy fired, scored "
        "on the move that followed it"
    ),
}


@dataclass
class Verdict:
    """
    One word, the numbers behind it, and the limits on it.

    Every field here is either copied from the measured result or computed from
    it by a rule stated in this module. Nothing is typed in by hand.
    """

    symbol: str
    horizon: str
    state: str = INSUFFICIENT_EVIDENCE
    favourable_pct: Optional[float] = None
    unfavourable_pct: Optional[float] = None
    neutral_pct: Optional[float] = None
    sample_size: int = 0
    evidence: str = DEFAULT_EVIDENCE
    margin_applied: float = 0.0
    separation: Optional[float] = None
    outcome_definition: dict = field(default_factory=dict)
    supporting: list[str] = field(default_factory=list)
    opposing: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    method: str = ""
    data_status: str = ""
    data_status_note: str = ""
    window: dict = field(default_factory=dict)
    probability: dict = field(default_factory=dict)
    disclaimer: str = ""

    @property
    def available(self) -> bool:
        return self.state != INSUFFICIENT_EVIDENCE

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "horizon": self.horizon,
            "state": self.state,
            "available": self.available,
            "favourable_pct": self.favourable_pct,
            "unfavourable_pct": self.unfavourable_pct,
            "neutral_pct": self.neutral_pct,
            "sample_size": self.sample_size,
            "evidence": self.evidence,
            "margin_applied": self.margin_applied,
            "separation": self.separation,
            "outcome_definition": self.outcome_definition,
            "supporting": list(self.supporting),
            "opposing": list(self.opposing),
            "reasons": list(self.reasons),
            "limitations": list(self.limitations),
            "method": self.method,
            "data_status": self.data_status,
            "data_status_note": self.data_status_note,
            "window": dict(self.window),
            "probability": dict(self.probability),
            "disclaimer": self.disclaimer,
            "rules": {
                "margins": dict(MARGIN_BY_EVIDENCE),
                "states": list(STATES),
                "note": (
                    "Margins are decision thresholds in percentage points. They "
                    "decide when a directional word is justified, and are never "
                    "a measure of what will happen."
                ),
            },
        }


DISCLAIMER = (
    "A verdict reads the measured historical evidence for this stock at this "
    "horizon. It is not a recommendation, not a prediction, and not advice. It "
    "names a direction the comparable past cases leaned, nothing more. No "
    "guaranteed outcome is possible or implied, and the same inputs on another "
    "day can give a different word."
)


# ---------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------
# PART 5: cached and delayed data must never be presented as live. These are the
# only four labels the verdict layer will emit, and none of them is "live" by
# default - the free provider cannot supply a genuine live tick for Indian
# equities, so claiming it would be false.
DATA_STATUS_LIVE = "live"
DATA_STATUS_DELAYED = "delayed"
DATA_STATUS_CACHED = "cached"
DATA_STATUS_MARKET_CLOSED = "market closed"
DATA_STATUS_UNAVAILABLE = "data unavailable"

DATA_STATUSES = (DATA_STATUS_LIVE, DATA_STATUS_DELAYED, DATA_STATUS_CACHED,
                 DATA_STATUS_MARKET_CLOSED, DATA_STATUS_UNAVAILABLE)

_INTRADAY = ("1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h")


def classify_freshness(
    newest_bar,
    interval: str,
    *,
    served_from_cache: bool = False,
    market_state: Optional[str] = None,
    now=None,
) -> tuple[str, str]:
    """
    Describe how current the data behind a verdict actually is.

    Returns `(status, note)`.

    The rules, in the order they are applied:

      1. No bar at all -> data unavailable.
      2. Served past its cache TTL -> cached. Always wins, because a stale
         read is a fact about this response regardless of when the bar is dated.
      3. A daily-or-longer interval -> at best DELAYED. A once-a-day bar is
         not a live price even when it is stamped today, and calling it live
         would be the single most misleading thing this layer could do.
      4. An intraday interval whose newest bar falls in today's session while
         the market is open -> live.
      5. Anything else -> market closed.

    `market_state` is the provider's own OPEN/CLOSED/PRE/POST when available.
    Without it, step 4 still requires the bar to be from today, which is a
    weaker but still honest condition.
    """
    import pandas as pd

    if newest_bar is None:
        return DATA_STATUS_UNAVAILABLE, (
            "No usable bar was returned, so nothing here is current or stale - "
            "there is no data to describe.")

    try:
        stamp = pd.Timestamp(newest_bar)
    except Exception:  # noqa: BLE001
        return DATA_STATUS_UNAVAILABLE, "The bar timestamp could not be read."

    reference = pd.Timestamp.now(tz=stamp.tz) if stamp.tz is not None else pd.Timestamp.now()

    if served_from_cache:
        return DATA_STATUS_CACHED, (
            f"This came from NEXUS's cache. The newest bar is {stamp:%Y-%m-%d %H:%M}. "
            "It is a stored figure, not a price fetched for this screen.")

    intraday = str(interval) in _INTRADAY
    same_day = stamp.date() == reference.date()
    closed = str(market_state or "").upper() in ("CLOSED", "PRE", "POST")

    # A bar older than the engine's staleness limit is reported as UNAVAILABLE,
    # and the note says exactly why. Calling 400-day-old data "delayed" would
    # understate it by a factor of a hundred, and calling it "live" would be a
    # lie. "Unavailable" is the honest word for data NEXUS will not measure on,
    # and the note names the age so nothing is hidden behind the label.
    age_days = (reference.date() - stamp.date()).days
    if age_days > MAX_DATA_AGE_DAYS:
        return DATA_STATUS_UNAVAILABLE, (
            f"The newest bar is {stamp:%Y-%m-%d}, which is {age_days} days old and "
            f"past NEXUS's {MAX_DATA_AGE_DAYS}-day limit. NEXUS did not measure on it. "
            "This is stale data, not a stock that has stopped existing.")

    if not intraday:
        return DATA_STATUS_DELAYED, (
            f"Daily-or-longer bars. The newest bar is {stamp:%Y-%m-%d} and is not a "
            "live price; it settles at the end of the session. "
            + (f"Market state reported as {market_state}."
               if market_state else "Market state was not reported."))

    if same_day and not closed:
        return DATA_STATUS_LIVE, (
            f"Intraday bars, newest at {stamp:%H:%M}, market reported open.")

    return DATA_STATUS_MARKET_CLOSED, (
        f"The newest intraday bar is {stamp:%Y-%m-%d %H:%M}."
        + (f" Market state reported as {market_state}." if market_state
           else " Market state was not reported, so it is assumed not to be trading."))


def classify_quote_freshness(quote) -> tuple[str, str]:
    """
    Describe how current a single snapshot price actually is.

    Returns `(status, note)`, using the same `DATA_STATUS_*` vocabulary as
    `classify_freshness` so one word means one thing everywhere in NEXUS.

    WHY A SEPARATE FUNCTION
    -----------------------
    `classify_freshness` reasons about a BAR: an interval, a series, an age. A
    quote is a different shape - one price with an `is_stale` flag and a market
    state - and forcing it through the bar logic would mean inventing a fake
    interval for it. So the rules are written once, here, for what a quote
    actually carries.

    THE ORDER MATTERS AND IS NOT ARBITRARY
    --------------------------------------
      1. No price at all              -> unavailable.
      2. Served from cache past its TTL-> CACHED. Wins outright, because a stale
         read is a fact about this response no matter what the clock says.
      3. Provider reports CLOSED/PRE/POST -> MARKET CLOSED. Even a price stamped
         two seconds ago is not live once the session ended.
      4. Otherwise                     -> LIVE.

    Note what is NOT in that list. There is no "assume closed" branch: if the
    provider does not report a market state, NEXUS says the price is live and
    says in the note that it could not confirm the session was open. Claiming a
    market was shut on no evidence would be as wrong as claiming the price was
    real-time when it was not.
    """
    price = getattr(quote, "price", None)
    if price is None:
        return DATA_STATUS_UNAVAILABLE, (
            "No price was returned for this instrument, so there is nothing to "
            "date. Nothing is being claimed about its recency.")

    try:
        price = float(price)
    except (TypeError, ValueError):
        return DATA_STATUS_UNAVAILABLE, (
            "The price could not be read as a number, so it is not used.")

    if price != price or price in (float("inf"), float("-inf")) or price <= 0:
        return DATA_STATUS_UNAVAILABLE, (
            f"The price returned was {price!r}, which is not a usable number. "
            "NEXUS will not value anything against it.")

    stamp = str(getattr(quote, "as_of", "") or "")
    when = f", stamped {stamp}" if stamp else ""

    if getattr(quote, "is_stale", False):
        return DATA_STATUS_CACHED, (
            f"This price{when} was served from NEXUS's cache because the provider "
            f"did not answer in time. It is a real price from the last successful "
            f"fetch. It is NOT live, and a paper order priced on it would be "
            f"simulated against an out-of-date quote.")

    market_state = str(getattr(quote, "market_state", "") or "").upper()
    if market_state in ("CLOSED", "PRE", "POST"):
        what = {"CLOSED": "closed", "PRE": "in pre-open", "POST": "in post-close"}[market_state]
        return DATA_STATUS_MARKET_CLOSED, (
            f"The market is {what}{when}. The price is the last traded one and will "
            f"not move until the next session. It is a real price, not a live one.")

    return DATA_STATUS_LIVE, (
        f"Intraday price{when}"
        + (f", market reported {market_state}." if market_state
           else ". The provider did not report a market state, so NEXUS cannot "
                "confirm the session was open.")
        + " This is the freshest price available, not a guarantee it is exact.")


# ---------------------------------------------------------------------------
# Limitations, stated from what the result actually says
# ---------------------------------------------------------------------------
def _limitations(prob: Probability) -> list[str]:
    """
    Everything a reader should know about how far to lean on this, drawn from
    the measured result rather than from a static checklist.
    """
    limits: list[str] = []

    if prob.evidence == "LOW":
        limits.append(
            f"Evidence is LOW. {prob.conditional.total} comparable bars is a thin "
            "sample, so a single unusual session moves the percentages visibly.")
    if prob.conditional.total and prob.conditional.total < 2 * MIN_CONDITIONAL_SAMPLES:
        limits.append(
            f"The sample is under {2 * MIN_CONDITIONAL_SAMPLES} observations, which "
            "is fewer than the threshold at which evidence would be graded MEDIUM.")

    if prob.conditional.total and prob.baseline.total:
        decided_c = prob.conditional.favourable + prob.conditional.unfavourable
        decided_b = prob.baseline.favourable + prob.baseline.unfavourable
        if decided_c and decided_b:
            share_c = prob.conditional.favourable / decided_c
            share_b = prob.baseline.favourable / decided_b
            if abs(share_c - share_b) <= COIN_FLIP_BAND:
                limits.append(
                    f"This rule's historical outcomes were within "
                    f"{COIN_FLIP_BAND * 100:.0f} points of what usually happens "
                    f"({share_c * 100:.1f}% against {share_b * 100:.1f}%), so the "
                    "rule itself is adding little.")
            else:
                limits.append(
                    f"The rule's outcomes differ from the baseline by "
                    f"{abs(share_c - share_b) * 100:.1f} points "
                    f"({share_c * 100:.1f}% against {share_b * 100:.1f}%).")

    if not prob.outcome_range_pct:
        limits.append(
            f"No outcome range is shown: fewer than {MIN_RANGE_SAMPLES} measured "
            "outcomes, which is too few to quote a spread.")

    if prob.window_bars and prob.conditional.total:
        share = prob.conditional.total / prob.window_bars * 100.0
        if share < 10:
            limits.append(
                f"The rule fired on only {share:.1f}% of the window's bars, so the "
                "measured cases are a narrow slice of all conditions.")

    return limits


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def derive_verdict(prob: Probability) -> Verdict:
    """
    Read the measured probability result and produce one word, with its numbers.

    `prob` is whatever `analysis.probability.assess_probability` returned. This
    function measures nothing and fetches nothing; it is a pure reading of that
    result, which is what keeps the verdict from becoming a second analysis
    engine that could disagree with the first.
    """
    verdict = Verdict(
        symbol=prob.symbol,
        horizon=prob.horizon,
        evidence=prob.evidence,
        supporting=list(prob.supporting),
        opposing=list(prob.opposing),
        method=prob.method,
        window={
            "start": prob.window_start,
            "end": prob.window_end,
            "bars": prob.window_bars,
            "signal_bars": prob.signal_bars,
        },
        probability=prob.as_dict(),
        # The verdict's OWN disclaimer, not the probability engine's. The verdict
        # is the more actionable-looking claim on the screen - one word in large
        # type - so it carries the stronger wording, which explicitly denies being
        # a recommendation and states that no guaranteed outcome is possible. The
        # probability disclaimer is still shown, inside the embedded payload.
        disclaimer=DISCLAIMER,
    )
    verdict.outcome_definition = _outcome_definition(prob)

    # ---- the refusal path --------------------------------------------------
    if not prob.available:
        verdict.state = INSUFFICIENT_EVIDENCE
        # The measured count IS published on a refusal. Leaving it at 0 said
        # "nothing was measured" while the very next field listed twelve
        # measured outcomes in its counts, which contradicts the message shown
        # underneath them. The count is what justifies the refusal, so hiding it
        # removed the reader's ability to argue with the threshold.
        verdict.sample_size = prob.conditional.total
        verdict.reasons = list(prob.reasons)
        verdict.limitations = _limitations(prob) or [
            "No percentage was produced, so there is nothing to weigh."]
        verdict.data_status, verdict.data_status_note = classify_freshness(
            _newest(prob), prob.interval)
        return verdict

    # ---- the measured path -------------------------------------------------
    verdict.favourable_pct = prob.conditional.favourable_pct
    verdict.unfavourable_pct = prob.conditional.unfavourable_pct
    verdict.neutral_pct = prob.conditional.neutral_pct
    verdict.sample_size = prob.conditional.total
    verdict.separation = (
        prob.conditional.favourable_pct - prob.conditional.unfavourable_pct
    )

    margin = MARGIN_BY_EVIDENCE.get(verdict.evidence, MARGIN_BY_EVIDENCE[DEFAULT_EVIDENCE])
    verdict.margin_applied = margin

    if verdict.separation >= margin:
        verdict.state = FAVOURABLE
    elif verdict.separation <= -margin:
        verdict.state = UNFAVOURABLE
    else:
        verdict.state = NEUTRAL

    # ---- why, in the reader's own numbers ----------------------------------
    verdict.reasons = [
        f"Of {verdict.sample_size} measured bars where the rule fired, "
        f"{prob.conditional.favourable} went up by more than the sideways band and "
        f"{prob.conditional.unfavourable} went down by more than it, leaving "
        f"{prob.conditional.neutral} sideways.",
        f"That is a gap of {verdict.separation:+.1f} points between the favourable "
        f"and adverse shares, and {margin:.0f} points is what {verdict.evidence} "
        f"evidence requires for a directional reading.",
        f"The verdict is {verdict.state.upper()} because "
        + (
            f"the favourable share leads by more than that margin."
            if verdict.state == FAVOURABLE else
            f"the adverse share leads by more than that margin."
            if verdict.state == UNFAVOURABLE else
            "neither side leads by enough to call a direction."
        ),
    ]
    verdict.reasons.extend(prob.reasons)
    verdict.reasons.extend(prob.evidence_rules)

    verdict.limitations = _limitations(prob)

    verdict.data_status, verdict.data_status_note = classify_freshness(
        _newest(prob), prob.interval)

    return verdict


def _newest(prob: Probability):
    """The timestamp of the newest bar the measurement ran over."""
    if not prob.window_end:
        return None
    import pandas as pd

    try:
        return pd.Timestamp(prob.window_end)
    except Exception:  # noqa: BLE001
        return None


def _outcome_definition(prob: Probability) -> dict:
    """
    Spell out, in words, exactly what counted as each outcome for THIS horizon.

    The forward window differs per horizon, so the definition is built per result
    rather than being one static paragraph that would be wrong four times out of
    five.
    """
    bars = prob.forward_bars
    if not bars:
        return {"available": False,
                "reason": "No forward window was defined for this horizon."}
    return {
        "available": True,
        "forward_bars": bars,
        "favourable": OUTCOME_DEFINITION["favourable"].format(forward_bars=bars),
        "unfavourable": OUTCOME_DEFINITION["unfavourable"].format(forward_bars=bars),
        "neutral": OUTCOME_DEFINITION["neutral"],
        "measured_on": OUTCOME_DEFINITION["measured_on"],
        "sideways_band_pct": prob.neutral_band_pct,
        "sideways_band_rule": f"{NEUTRAL_BAND_ATR} x ATR(14), as a share of price",
        "min_samples_for_a_percentage": MIN_CONDITIONAL_SAMPLES,
        "min_samples_for_a_range": MIN_RANGE_SAMPLES,
        "note": (
            "This is a definition chosen for this measurement, not a fact about "
            "the market. A different definition would give different numbers."
        ),
    }


__all__ = [
    "DATA_STATUSES",
    "DATA_STATUS_CACHED",
    "DATA_STATUS_DELAYED",
    "DATA_STATUS_LIVE",
    "DATA_STATUS_MARKET_CLOSED",
    "DATA_STATUS_UNAVAILABLE",
    "DEFAULT_EVIDENCE",
    "DISCLAIMER",
    "FAVOURABLE",
    "INSUFFICIENT_EVIDENCE",
    "MARGIN_BY_EVIDENCE",
    "NEUTRAL",
    "OUTCOME_DEFINITION",
    "STATES",
    "UNFAVOURABLE",
    "Verdict",
    "classify_freshness",
    "derive_verdict",
]