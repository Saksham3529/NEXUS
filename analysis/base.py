"""
ANALYSIS BASE
=============
Shared vocabulary for every analysis module.

THE PROBLEM THIS SOLVES
-----------------------
Most "analysis" code fails in the same way: it has a happy path that produces a
confident number, and no defined behaviour for the cases where there is not
enough data to produce one. The result is that a module asked for 40 bars of
intraday data silently returns a reading computed from 8, and the user has no
way to know.

Three conventions are enforced here instead:

1. INSUFFICIENT DATA IS A FIRST-CLASS ANSWER
   Every module reports how much data it actually had and whether that was
   enough. A module that cannot answer says so and says why, rather than
   degrading quietly.

2. WARM-UP IS NOT DATA
   An indicator over its first N bars returns NaN by design, because a value
   computed from a partial window is not the indicator. `DataQuality` counts
   usable rows AFTER warm-up, so "RSI is available" and "RSI had enough bars to
   exist" are separate questions.

3. NO MODULE MAY INVENT A NUMBER
   Anything absent is `None`. There is no default, no fallback, no "assume 0".
   Where a module needs a value to continue it will say it needs one.

EVERY MODULE IS INDEPENDENT
---------------------------
Modules take data in and return a result object. None imports another for its
core logic. That is what lets Phase 3 choose a different set of modules per
horizon - Jobbing needs candles and volume; a long-term investor needs
fundamentals and trend. Composing them here would defeat the point.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Verdict vocabulary
# ---------------------------------------------------------------------------
# One string for "we cannot answer". Modules return this rather than a guess,
# and the UI renders it verbatim. Deliberately not an exception: insufficient
# data is a normal, expected result for a thinly traded symbol or a short
# history, not an error.
INSUFFICIENT_DATA = "insufficient data"

# Shared direction / strength vocabularies, so a trend module and a momentum
# module cannot invent incompatible words for the same idea.
BULLISH = "bullish"
BEARISH = "bearish"
SIDEWAYS = "sideways"
NEUTRAL = "neutral"
MIXED = "mixed"

STRONG = "strong"
MODERATE = "moderate"
WEAK = "weak"

CONFIRMED = "confirmed"
CONTRADICTED = "contradicted"
UNCONFIRMED = "unconfirmed"


def verdict(available: bool, insufficient_reason: str = "") -> str:
    """Return the module's verdict, or INSUFFICIENT_DATA with the reason."""
    return "available" if available else INSUFFICIENT_DATA


# ---------------------------------------------------------------------------
# DataQuality
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DataQuality:
    """
    How much usable data a module actually had, and whether it was enough.

    This travels with every result. It is what lets the UI write "RSI 27.9
    (from 250 bars)" instead of implying the reading is as reliable as one
    computed from 600.

    Attributes:
        bars:          rows handed to the module.
        usable_bars:   rows remaining after the longest warm-up.
        required_bars: the module's own minimum.
        interval:      bar size, e.g. "1d", "15m".
        source:        provider name, when known.
        notes:         anything a user should know about the data itself.
    """

    bars: int = 0
    usable_bars: int = 0
    required_bars: int = 0
    interval: str = "unknown"
    source: Optional[str] = None
    notes: list[str] = field(default_factory=list)

    @property
    def sufficient(self) -> bool:
        return self.usable_bars >= self.required_bars and self.required_bars > 0

    @property
    def coverage_pct(self) -> float:
        """Usable bars as a share of what was needed, capped at 100."""
        if not self.required_bars:
            return 0.0
        return min(100.0, self.usable_bars / self.required_bars * 100.0)

    def explain(self) -> str:
        """One line a user can read. Empty when there is nothing to say."""
        if self.sufficient and not self.notes:
            return ""
        if not self.sufficient:
            base = (f"needs {self.required_bars} usable bars, has {self.usable_bars}"
                    f" ({self.interval})")
            return "; ".join([base, *self.notes])
        return "; ".join(self.notes)

    def as_dict(self) -> dict:
        return {
            "bars": self.bars,
            "usable_bars": self.usable_bars,
            "required_bars": self.required_bars,
            "sufficient": self.sufficient,
            "coverage_pct": round(self.coverage_pct, 1),
            "interval": self.interval,
            "source": self.source,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# Finding - a single piece of evidence
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Finding:
    """
    One observation, with its own confidence and its own optional caveat.

    Every module reports findings rather than a single blended score. That
    matters because the value is in the disagreement: "RSI oversold but MACD
    still falling and volume is dry" is a genuinely mixed picture, and
    collapsing it to one number destroys the information the user needs.

    Attributes:
        label:      what was measured, e.g. "RSI".
        state:      the reading, e.g. "oversold".
        detail:     optional human-readable context.
        weight:     relative importance, 0-1. Informational only - nothing
                    should sum these into a "score".
        supports:   BULLISH / BEARISH / NEUTRAL, or None if not directional.
        confidence: 0-1, how much the underlying data supports the reading.
        caveat:     what could make this reading wrong.
    """

    label: str
    state: str
    detail: str = ""
    weight: float = 0.5
    supports: Optional[str] = None
    confidence: float = 0.5
    caveat: str = ""

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "state": self.state,
            "detail": self.detail,
            "weight": round(self.weight, 3),
            "supports": self.supports,
            "confidence": round(self.confidence, 3),
            "caveat": self.caveat,
        }


# ---------------------------------------------------------------------------
# Evidence - the shared result envelope
# ---------------------------------------------------------------------------
@dataclass
class Evidence:
    """
    What every analysis module returns.

    Attributes:
        module:    module name, for display and for debugging.
        verdict:   INSUFFICIENT_DATA, or a short state such as "bullish".
        summary:   one sentence, plain language, safe to show.
        findings:  the individual observations behind the verdict.
        data:      module-specific numbers. Always a dict, never an object, so
                   it serialises straight to JSON for the web layer.
        quality:   how much data was available.
        warnings:  conditions the user should know about. Not advice - context.
    """

    module: str
    verdict: str = INSUFFICIENT_DATA
    summary: str = ""
    findings: list[Finding] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    quality: DataQuality = field(default_factory=DataQuality)
    warnings: list[str] = field(default_factory=list)

    @property
    def sufficient(self) -> bool:
        return self.verdict != INSUFFICIENT_DATA

    def add(self, finding: Finding) -> Finding:
        self.findings.append(finding)
        return finding

    def supporting(self, direction: str) -> list[Finding]:
        """Findings pointing one way - the basis for an evidence summary."""
        return [f for f in self.findings if f.supports == direction]

    def conflicting(self, direction: str) -> list[Finding]:
        return [f for f in self.findings if f.supports and f.supports != direction]

    def as_dict(self) -> dict:
        """
        JSON-ready form.

        Keys are named for what they are: `available` is the boolean, `state`
        is the reading. An earlier version put the boolean under `verdict` and
        the string under `state`, which reads as though `verdict` held the
        verdict and guarantees a consumer somewhere will treat the string as a
        flag.
        """
        return {
            "module": self.module,
            "available": self.sufficient,
            "state": self.verdict,
            "summary": self.summary,
            "findings": [f.as_dict() for f in self.findings],
            "data": self.data,
            "quality": self.quality.as_dict(),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Frame helpers
# ---------------------------------------------------------------------------
REQUIRED_OHLCV = ("open", "high", "low", "close", "volume")


def require_columns(df, columns=REQUIRED_OHLCV) -> list[str]:
    """Return the missing column names. Empty list means the frame is usable."""
    if df is None:
        return list(columns)
    return [c for c in columns if c not in getattr(df, "columns", [])]


def usable_bars(df, longest_warmup: int) -> int:
    """
    Rows available for indicator values, after the longest warm-up.

    This is the number that decides whether a reading may be reported at all.
    A 200-day SMA computed on the 60th bar is not a 200-day SMA.
    """
    if df is None or len(df) == 0:
        return 0
    return max(0, len(df) - int(longest_warmup))


def last_valid(series):
    """
    Most recent non-NaN value, or None.

    Used instead of `.iloc[-1]` so an indicator still in warm-up reads as absent
    rather than as NaN leaking into the UI as the text "nan".
    """
    if series is None or len(series) == 0:
        return None
    cleaned = series.dropna()
    if cleaned.empty:
        return None
    return float(cleaned.iloc[-1])


def safe_float(value) -> Optional[float]:
    """Coerce to a finite float, or None. Never returns NaN or infinity."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number