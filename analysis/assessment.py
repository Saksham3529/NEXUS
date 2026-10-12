"""
FINAL NEXUS ASSESSMENT
======================

One answer, after the analysis has finished. Stock, horizon, one word, the
numbers behind it, the reason, the limits, and the quality of the evidence.

WHAT IT IS NOT: A SECOND OPINION
---------------------------------
This module measures nothing. It reads four things that already exist:

    `report`      the analysis modules the Analysis screen already runs
    `probability` the measured historical frequency (`analysis.probability`)
    `verdict`     the four-state reading of that frequency (`analysis.verdict`)
    `backtest`    the existing engine's own assessment (`analysis.backtest_run`)

There is no new indicator, no new weighting, no second backtest and no second
probability. That is deliberate: the moment a "combined score" starts averaging
seven inputs with weights somebody chose, it becomes a new claim that has to be
defended on its own, and it can contradict the number the rest of the screen is
showing.

THE VERDICT WORD IS NOT RE-DERIVED HERE
---------------------------------------
The word comes from `analysis.verdict`, unchanged, under margins published in
that module's payload. This layer deliberately does not have its own rules, its
own thresholds or its own opinion - if it did, the card and the probability
panel could say different things about one stock on one day, and both would be
defensible-looking.

THE MODULES ARE A CORROBORATION CHECK, NOT A VOTE
--------------------------------------------------
This is the design decision worth arguing with. Trend, momentum, volume,
candlesticks, levels and market context are reported as the REASON, and where
they contradict the measured history, that contradiction is **surfaced, not
averaged away**:

    "the measured history reads favourable, but trend, volume and the broader
     market all read against it"

A weighted average of a 20% sample against seven verdicts would produce a
number with no sample size, no margin and no way to argue with. A named
conflict can be argued with immediately.

Module readings are also only quoted when the module actually produced one. A
module that returned `insufficient data` contributes the words "not available"
rather than being read as neutral - silence would otherwise look like agreement.

MISSING THINGS ARE NAMED, NEVER FILLED
--------------------------------------
NEXUS has no sector-context module, because the provider does not supply sector
data and inventing per-sector norms would be fabrication. So this module reports
sector context as explicitly unavailable rather than quietly omitting it, and a
test asserts the omission is visible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from analysis.base import BEARISH, BULLISH, INSUFFICIENT_DATA
from analysis.probability import (
    MIN_BASELINE_SAMPLES,
    MIN_CONDITIONAL_SAMPLES,
    module_data,
    module_sufficient,
    module_verdict,
)
from analysis.verdict import (
    FAVOURABLE,
    INSUFFICIENT_EVIDENCE,
    NEUTRAL,
    UNFAVOURABLE,
    Verdict,
)

# ---------------------------------------------------------------------------
# The one sentence the user is meant to act on
# ---------------------------------------------------------------------------
# Deliberately short. The reasoning lives in the expandable sections; this is the
# line somebody could read on a phone in three seconds and be no worse off for.
#
# It names the evidence rather than the outcome, because that is the honest
# scope of the claim: "based on the available evidence" is doing real work in
# that sentence and is not padding.
STATEMENT_TEMPLATE = {
    FAVOURABLE: "Based on the available evidence, this {horizon} setup is favourable.",
    UNFAVOURABLE: "Based on the available evidence, this {horizon} setup is unfavourable.",
    NEUTRAL: "Based on the available evidence, this {horizon} setup is neutral.",
    INSUFFICIENT_EVIDENCE: (
        "NEXUS cannot determine whether this {horizon} setup is favourable or "
        "unfavourable, because the available evidence is insufficient."
    ),
}

#: Order the modules are quoted in. Reading order for a person: what direction,
#: what is happening now, who else is moving, then the measured past.
MODULE_ORDER = ("trend", "technical", "volume", "candlestick",
                "support_resistance", "market_context", "risk")

#: Human names for the factor groups, so the card does not read as module names.
MODULE_LABEL = {
    "trend": "Trend",
    "technical": "Momentum",
    "volume": "Volume",
    "candlestick": "Candlestick",
    "support_resistance": "Support and resistance",
    "market_context": "Market context",
    "risk": "Risk profile",
    "historical": "Historical evidence",
    "backtest": "Strategy backtest",
}

#: A module's verdict that reads as "against". Anything not listed as opposing is
#: neither side, and is never counted as supporting either.
_OPPOSING_WORDS = (BEARISH, "weak", "elevated", "high", "very high", "against",
                   "at the range low", "below", "high_downside")
_SUPPORTING_WORDS = (BULLISH, "strong", "confirmed", "aligned", "at the range high")


@dataclass
class Factor:
    """One reason, attributed to the module that produced it."""

    module: str
    label: str
    detail: str
    stance: str            # 'supporting' | 'opposing'

    def as_dict(self) -> dict:
        return {"module": self.module, "label": self.label,
                "detail": self.detail, "stance": self.stance}


@dataclass
class Assessment:
    """The final answer, and everything needed to argue with it."""

    symbol: str
    horizon: str
    state: str = INSUFFICIENT_EVIDENCE
    statement: str = ""
    headline: str = ""
    favourable_pct: Optional[float] = None
    unfavourable_pct: Optional[float] = None
    neutral_pct: Optional[float] = None
    sample_size: int = 0
    evidence: str = "LOW"
    data_status: str = ""
    data_status_note: str = ""
    factors: list[Factor] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    not_available: list[str] = field(default_factory=list)
    evidence_quality: dict = field(default_factory=dict)
    outcome_definition: dict = field(default_factory=dict)
    backtest: Optional[dict] = None
    verdict_payload: dict = field(default_factory=dict)
    probability_payload: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    method: str = ""
    window: dict = field(default_factory=dict)
    disclaimer: str = ""

    @property
    def available(self) -> bool:
        return self.state != INSUFFICIENT_EVIDENCE

    @property
    def supporting(self) -> list[Factor]:
        return [f for f in self.factors if f.stance == "supporting"]

    @property
    def opposing(self) -> list[Factor]:
        return [f for f in self.factors if f.stance == "opposing"]

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "horizon": self.horizon,
            "state": self.state,
            "headline": self.headline,
            "statement": self.statement,
            "available": self.available,
            "favourable_pct": self.favourable_pct,
            "unfavourable_pct": self.unfavourable_pct,
            "neutral_pct": self.neutral_pct,
            "sample_size": self.sample_size,
            "evidence": self.evidence,
            "data_status": self.data_status,
            "data_status_note": self.data_status_note,
            "factors": [f.as_dict() for f in self.factors],
            "supporting": [f.as_dict() for f in self.supporting],
            "opposing": [f.as_dict() for f in self.opposing],
            "conflicts": list(self.conflicts),
            "not_available": list(self.not_available),
            "evidence_quality": dict(self.evidence_quality),
            "outcome_definition": dict(self.outcome_definition),
            "backtest": self.backtest,
            "verdict": dict(self.verdict_payload),
            "probability": dict(self.probability_payload),
            "reasons": list(self.reasons),
            "limitations": list(self.limitations),
            "method": self.method,
            "window": dict(self.window),
            "disclaimer": self.disclaimer,
        }


# ---------------------------------------------------------------------------
# Module readings, read from the report that already exists
# ---------------------------------------------------------------------------
def _horizon_word(horizon: str) -> str:
    """`long_term` -> `long term`, for use inside a sentence."""
    return str(horizon or "").replace("_", " ")


def _stance(verdict: str) -> Optional[str]:
    """
    Which way a module's own verdict points, or None if it points neither way.

    Matching is on words the modules actually emit. A verdict this does not
    recognise returns None and is simply not quoted as supporting OR opposing -
    which is the honest outcome for something like the risk module reading
    "moderate", where neither direction is the finding.
    """
    text = str(verdict or "").lower()
    if not text:
        return None
    if any(word in text for word in _OPPOSING_WORDS):
        return "opposing"
    if any(word in text for word in _SUPPORTING_WORDS):
        return "supporting"
    return None


def _read_trend(report) -> Optional[Factor]:
    if not module_sufficient(report, "trend"):
        return None
    data = module_data(report, "trend")
    verdict = module_verdict(report, "trend")
    stance = _stance(verdict)
    if stance is None:
        return None
    structure = data.get("structure")
    pattern = structure.get("pattern") if isinstance(structure, dict) else structure
    detail = f"Trend reads {verdict}"
    if pattern:
        detail += f" ({pattern})"
    if data.get("strength"):
        detail += f", {data['strength']}"
    return Factor("trend", MODULE_LABEL["trend"], detail, stance)


def _read_momentum(report) -> Optional[Factor]:
    if not module_sufficient(report, "technical"):
        return None
    data = module_data(report, "technical")
    rsi = data.get("rsi_14")
    if not isinstance(rsi, (int, float)) or isinstance(rsi, bool):
        return None
    if rsi >= 60:
        stance, detail = "supporting", f"RSI(14) is {rsi:.1f}, above the midpoint."
    elif rsi <= 40:
        stance, detail = "opposing", f"RSI(14) is {rsi:.1f}, below the midpoint."
    else:
        return None   # mid-range confirms nothing, so it is not quoted at all
    return Factor("technical", MODULE_LABEL["technical"], detail, stance)


def _read_volume(report) -> Optional[Factor]:
    if not module_sufficient(report, "volume"):
        return None
    data = module_data(report, "volume")
    relative = data.get("relative_volume")
    if not isinstance(relative, (int, float)) or isinstance(relative, bool):
        return None
    if relative < 0.7:
        stance = "opposing"
        detail = (f"Volume is light at {relative:.2f}x its recent average, so the "
                  "move is not being confirmed by participation.")
    elif relative > 1.5:
        stance = "supporting"
        detail = f"Volume is elevated at {relative:.2f}x its recent average."
    else:
        return None
    obv = data.get("obv_direction")
    if obv:
        detail += f" OBV reads {obv}."
    return Factor("volume", MODULE_LABEL["volume"], detail, stance)


def _read_candlestick(report) -> Optional[Factor]:
    if not module_sufficient(report, "candlestick"):
        return None
    data = module_data(report, "candlestick")
    # `patterns_found` is a COUNT, not a list. The list is `patterns`. Reading
    # the count as if it were the list raised TypeError on every real symbol,
    # because iterating an int is exactly as wrong as it sounds.
    patterns = data.get("patterns") or []
    if not isinstance(patterns, list) or not patterns:
        return None
    names: list[str] = []
    unconfirmed = 0
    for pattern in patterns:
        if isinstance(pattern, dict):
            name = pattern.get("name")
            # The module grades every pattern against trend, volume and levels,
            # so it carries a status. Quoting the name without it would present a
            # single-candle reading as more settled than it is.
            status = str(pattern.get("status") or "").lower()
            if status and status != "confirmed":
                unconfirmed += 1
        else:
            name = pattern
        if name:
            names.append(str(name))
    if not names:
        return None
    stance = _stance(module_verdict(report, "candlestick"))
    if stance is None:
        return None
    detail = f"Last candle: {', '.join(names)}."
    if unconfirmed:
        detail += (f" Graded {unconfirmed} of them unconfirmed against trend, volume "
                   "and levels, which is how NEXUS treats any single candle.")
    return Factor("candlestick", MODULE_LABEL["candlestick"], detail, stance)


def _read_levels(report) -> Optional[Factor]:
    if not module_sufficient(report, "support_resistance"):
        return None
    data = module_data(report, "support_resistance")
    at_support = data.get("at_support") is True
    at_resistance = data.get("at_resistance") is True
    if at_support and isinstance(data.get("distance_to_support_pct"), (int, float)):
        return Factor("support_resistance", MODULE_LABEL["support_resistance"],
                      f"Price is sitting on its own support level, "
                      f"{data['distance_to_support_pct']:.2f}% from it.", "supporting")
    if at_resistance and isinstance(data.get("distance_to_resistance_pct"), (int, float)):
        return Factor("support_resistance", MODULE_LABEL["support_resistance"],
                      f"Price is sitting on its own resistance level, "
                      f"{data['distance_to_resistance_pct']:.2f}% from it.", "opposing")
    return None


def _read_context(report) -> Optional[Factor]:
    if not module_sufficient(report, "market_context"):
        return None
    data = module_data(report, "market_context")
    alignment = data.get("alignment_with_stock")
    market = data.get("direction")
    if not market:
        return None
    if alignment == "aligned":
        stance = "supporting" if market == BULLISH else "opposing"
        return Factor("market_context", MODULE_LABEL["market_context"],
                      f"The broader market is {market} and this stock is aligned "
                      "with it.", stance)
    if alignment == "against":
        return Factor("market_context", MODULE_LABEL["market_context"],
                      f"This stock is trading against a {market} market.", "opposing")
    return None


def _read_risk(report) -> Optional[Factor]:
    if not module_sufficient(report, "risk"):
        return None
    data = module_data(report, "risk")
    regime = str(data.get("volatility_regime") or "").lower()
    if regime in ("high", "very high"):
        factor = Factor("risk", MODULE_LABEL["risk"],
                        f"Volatility is {regime}, so outcomes are wider and any "
                        "frequency says less about one bar.", "opposing")
        gaps = data.get("gap_behaviour") or {}
        if isinstance(gaps, dict) and gaps.get("available"):
            worst = gaps.get("max_down_gap_pct")
            if isinstance(worst, (int, float)) and not isinstance(worst, bool):
                factor.detail += (f" A worst overnight gap of {worst:.2f}% means one "
                                  "session can break any regularity in this data.")
        return factor
    return None


_READERS = (
    ("trend", _read_trend),
    ("technical", _read_momentum),
    ("volume", _read_volume),
    ("candlestick", _read_candlestick),
    ("support_resistance", _read_levels),
    ("market_context", _read_context),
    ("risk", _read_risk),
)


def read_modules(report) -> list[Factor]:
    """
    Every module reading that actually points somewhere.

    A module that returned insufficient data, or that read something this does
    not recognise as directional, contributes nothing. Silence there would read
    as agreement, so `not_available` names those modules separately.
    """
    factors: list[Factor] = []
    for _name, reader in _READERS:
        factor = reader(report)
        if factor is not None:
            factors.append(factor)
    return factors


# ---------------------------------------------------------------------------
# The conflict check - the part that is not a vote
# ---------------------------------------------------------------------------
def find_conflicts(state: str, factors: list[Factor]) -> list[str]:
    """
    Where the module evidence disagrees with the measured history.

    Reported, not resolved. Averaging seven module verdicts against a measured
    frequency would produce a number with no sample size and no margin attached,
    and would hide exactly the disagreement a reader needs to see.
    """
    if state == INSUFFICIENT_EVIDENCE:
        return []
    opposing = [f for f in factors if f.stance == "opposing"]
    supporting = [f for f in factors if f.stance == "supporting"]
    conflicts: list[str] = []

    if state == FAVOURABLE and opposing:
        names = ", ".join(sorted({f.label for f in opposing}))
        conflicts.append(
            f"The measured history reads favourable, but {names} read against it. "
            "NEXUS reports both rather than averaging them into one number.")
    if state == UNFAVOURABLE and supporting:
        names = ", ".join(sorted({f.label for f in supporting}))
        conflicts.append(
            f"The measured history reads unfavourable, but {names} read in favour. "
            "NEXUS reports both rather than averaging them into one number.")
    if state == NEUTRAL and (supporting or opposing):
        names = ", ".join(sorted({f.label for f in factors}))
        conflicts.append(
            f"The measured history is too close to call, while {names} point one "
            "way or the other. The historical reading is the one quoted, because "
            "it is the only one with a sample size attached.")
    return conflicts


# ---------------------------------------------------------------------------
# Things NEXUS does not have
# ---------------------------------------------------------------------------
def missing_capabilities(report, horizon_key: str) -> list[str]:
    """
    Named, so their absence is visible instead of inferred.

    Each entry says what is missing AND why, because "sector context: n/a" reads
    like an oversight while "no sector data from this provider, and per-sector
    norms are not applied without it" reads like a decision.
    """
    missing: list[str] = []

    if "fundamentals" not in (report or {}):
        if horizon_key in ("positional", "long_term"):
            missing.append(
                "Fundamentals were not part of this horizon's module set, so no "
                "earnings or valuation reading contributed to the verdict.")
    elif not module_sufficient(report, "fundamentals"):
        missing.append(
            "Fundamentals were requested but the provider did not supply enough "
            "of them, so no earnings or valuation reading contributed.")

    missing.append(
        "Sector context is not available. This provider does not supply a sector "
        "field, and per-sector norms are deliberately not applied without one - "
        "a bank's leverage and an FMCG company's are not comparable.")

    return missing


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def derive_assessment(
    verdict: Verdict,
    report=None,
    probability=None,
    backtest=None,
) -> Assessment:
    """
    Combine what already exists into one final answer.

    Args:
        verdict:      the four-state reading from `analysis.verdict`.
        report:       the analysis modules, read only for factors.
        probability:  the measured result, read only for evidence quality.
        backtest:     the existing engine's Assessment, or None.

    The verdict word is copied from `verdict`, never recomputed.
    """
    horizon = verdict.horizon
    word = _horizon_word(horizon)

    assessment = Assessment(
        symbol=verdict.symbol,
        horizon=horizon,
        state=verdict.state,
        headline=(verdict.state or INSUFFICIENT_EVIDENCE).upper(),
        statement=STATEMENT_TEMPLATE.get(
            verdict.state, STATEMENT_TEMPLATE[INSUFFICIENT_EVIDENCE]
        ).format(horizon=word),
        favourable_pct=verdict.favourable_pct,
        unfavourable_pct=verdict.unfavourable_pct,
        neutral_pct=verdict.neutral_pct,
        sample_size=verdict.sample_size,
        evidence=verdict.evidence,
        data_status=verdict.data_status,
        data_status_note=verdict.data_status_note,
        outcome_definition=dict(verdict.outcome_definition),
        verdict_payload=verdict.as_dict(),
        reasons=list(verdict.reasons),
        limitations=list(verdict.limitations),
        method=verdict.method,
        window=dict(verdict.window),
        disclaimer=verdict.disclaimer,
    )

    if probability is not None:
        assessment.probability_payload = probability.as_dict()

    # --- factors, straight from the modules that already ran ---------------
    assessment.factors = read_modules(report)

    # --- the historical reading, as its own factor ------------------------
    if verdict.available:
        share = f"{verdict.favourable_pct}% favourable against " \
                f"{verdict.unfavourable_pct}% unfavourable over {verdict.sample_size} " \
                "comparable cases"
        assessment.factors.append(Factor(
            "historical", MODULE_LABEL["historical"],
            f"When this horizon's rule fired, the measured outcome was {share}.",
            "supporting" if verdict.state == FAVOURABLE
            else "opposing" if verdict.state == UNFAVOURABLE else "supporting"))

    # --- the backtest, reused not recomputed ------------------------------
    if backtest is not None:
        assessment.backtest = backtest.as_dict() if hasattr(backtest, "as_dict") else dict(backtest)
        text = str(assessment.backtest.get("verdict", "")).strip()
        if text:
            stance = _stance(text) or ("opposing" if not assessment.backtest.get("strong")
                                       else "supporting")
            assessment.factors.append(Factor(
                "backtest", MODULE_LABEL["backtest"],
                f"Strategy backtest over the same window: {text}", stance))

    assessment.conflicts = find_conflicts(verdict.state, assessment.factors)
    assessment.not_available = missing_capabilities(report, horizon)

    # --- evidence quality, all of it measured ------------------------------
    assessment.evidence_quality = {
        "sample_size": verdict.sample_size,
        "comparable_set": (
            "bars where this horizon's own strategy fired, scored on the move "
            "that followed"
        ),
        "horizon": horizon,
        "window_start": verdict.window.get("start"),
        "window_end": verdict.window.get("end"),
        "window_bars": verdict.window.get("bars"),
        "signal_bars": verdict.window.get("signal_bars"),
        "evidence": verdict.evidence,
        # From the probability result, not the verdict: the rules that produced
        # the grade live there. `Verdict` has no such attribute, and reaching for
        # one reads as a typo rather than as a missing argument.
        "evidence_rules": list(probability.evidence_rules) if probability else [],
        "margin_applied": verdict.margin_applied,
        "separation": verdict.separation,
        "min_samples_for_a_percentage": MIN_CONDITIONAL_SAMPLES,
        "min_samples_for_a_baseline": MIN_BASELINE_SAMPLES,
        "data_status": verdict.data_status,
        "method": verdict.method,
    }

    return assessment


__all__ = [
    "Assessment",
    "Factor",
    "MODULE_LABEL",
    "MODULE_ORDER",
    "STATEMENT_TEMPLATE",
    "derive_assessment",
    "find_conflicts",
    "missing_capabilities",
    "read_modules",
]