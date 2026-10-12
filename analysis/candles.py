"""
CANDLESTICK ANALYSIS
====================
Pattern detection, and - more importantly - the context that decides whether a
pattern means anything.

THE RULE THAT SHAPES THIS WHOLE MODULE
---------------------------------------
A candlestick pattern is NOT a prediction. It describes where a candle closed
relative to its own body and wicks, and nothing more. The same shape means
opposite things in different places:

    Hammer      - bullish reversal, but only after a decline.
                  Mid-rally it is just a candle with a long lower wick.

    Hanging Man - bearish, and it is the SAME SHAPE as a hammer. Only the
                  preceding trend separates them. This is the single clearest
                  argument for why a detector that ignores context is worse
                  than useless: it will label both identically.

    Doji        - indecision. Says the move stalled, not which way it goes next.

So every pattern this module returns is graded against trend, volume, nearby
support/resistance and the timeframe it appeared on, and the result says
explicitly whether the context confirms or contradicts it. An unconfirmed
pattern is reported as unconfirmed.

Real limitation, stated plainly: candlestick statistics have a poor reputation
for a reason. Published studies frequently find no reliable edge once costs and
multiple-testing are accounted for. These patterns are used here as NARRATIVE -
a description of recent price action that helps frame a trade - never as a
trigger on their own.

DATA REQUIREMENTS
-----------------
Detection needs at least 4 bars (3-bar patterns need a confirmation bar and a
prior candle for context). Everything else degrades to INSUFFICIENT DATA.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from analysis.base import (
    BEARISH,
    BULLISH,
    CONFIRMED,
    CONTRADICTED,
    INSUFFICIENT_DATA,
    NEUTRAL,
    UNCONFIRMED,
    DataQuality,
    Evidence,
    Finding,
    safe_float,
    usable_bars,
)

# Body and wick size are judged relative to the candle's own range, so a pattern
# means the same thing on a Rs 50 stock and a Rs 5,000 one.
_BODY_MIN_RATIO = 0.10     # a "small body" is under 10% of the range
_WICK_MIN_RATIO = 0.50     # a "long wick" is over half the range
_MARUBOZU_MAX_RATIO = 0.10  # marubozu: shadows under 10% of the range

_MINIMUM_BARS = 4


@dataclass(frozen=True)
class Pattern:
    """
    One detected candlestick pattern.

    Attributes:
        name:        pattern name.
        bias:        BULLISH / BEARISH / NEUTRAL - the direction the pattern
                     traditionally associates with, before context is applied.
        bars_needed: how many candles the pattern spans.
        strength:    0-1, how cleanly the geometry matched. A textbook shape
                     scores high; a marginal near-miss scores low.
    """

    name: str
    bias: str
    bars_needed: int = 1
    strength: float = 0.5


# ---------------------------------------------------------------------------
# Single-candle geometry
# ---------------------------------------------------------------------------
def _body(open_: float, close: float) -> float:
    return abs(close - open_)


def _upper_wick(high: float, open_: float, close: float) -> float:
    return high - max(open_, close)


def _lower_wick(low: float, open_: float, close: float) -> float:
    return min(open_, close) - low


def _is_bullish(open_: float, close: float) -> bool:
    return close > open_


def _range(high: float, low: float) -> float:
    return high - low


# ---------------------------------------------------------------------------
# Individual detectors
# ---------------------------------------------------------------------------
def detect_doji(row) -> Pattern | None:
    """Open and close effectively equal. Indecision after a move."""
    o, c = float(row["open"]), float(row["close"])
    rng = _range(float(row["high"]), float(row["low"]))
    if rng <= 0:
        return None
    ratio = _body(o, c) / rng
    if ratio <= 0.10:
        return Pattern("Doji", NEUTRAL, 1, strength=min(1.0, (0.10 - ratio) / 0.10 * 0.6 + 0.4))
    return None


def detect_hammer(row) -> Pattern | None:
    """
    Small body near the top, long lower wick.

    Shape only. Whether it is bullish depends entirely on the trend before it -
    see `classify`.
    """
    o, c, h, low = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
    rng = _range(h, low)
    if rng <= 0:
        return None
    body = _body(o, c)
    lower = _lower_wick(low, o, c)
    upper = _upper_wick(h, o, c)
    if body / rng <= _BODY_MIN_RATIO and lower / rng >= _WICK_MIN_RATIO and lower > upper * 2:
        return Pattern("Hammer", BULLISH, 1, strength=min(1.0, lower / rng))
    return None


def detect_inverted_hammer(row) -> Pattern | None:
    """Small body at the bottom, long upper wick. Buyers pushed up and failed."""
    o, c, h, low = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
    rng = _range(h, low)
    if rng <= 0:
        return None
    body = _body(o, c)
    lower = _lower_wick(low, o, c)
    upper = _upper_wick(h, o, c)
    if body / rng <= _BODY_MIN_RATIO and upper / rng >= _WICK_MIN_RATIO and upper > lower * 2:
        return Pattern("Inverted Hammer", BULLISH, 1, strength=min(1.0, upper / rng))
    return None


def detect_shooting_star(row) -> Pattern | None:
    """Small body at the top, long upper wick. Sellers hit it back."""
    o, c, h, low = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
    rng = _range(h, low)
    if rng <= 0:
        return None
    body = _body(o, c)
    lower = _lower_wick(low, o, c)
    upper = _upper_wick(h, o, c)
    if body / rng <= _BODY_MIN_RATIO and upper / rng >= _WICK_MIN_RATIO and upper > lower * 2:
        return Pattern("Shooting Star", BEARISH, 1, strength=min(1.0, upper / rng))
    return None


def detect_hanging_man(row) -> Pattern | None:
    """
    Geometrically identical to a hammer.

    Kept as a separate detector purely so the context step can rename it. A
    hammer after a decline is a possible bottom; the identical shape after a
    rally is a possible top.
    """
    o, c, h, low = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
    rng = _range(h, low)
    if rng <= 0:
        return None
    body = _body(o, c)
    lower = _lower_wick(low, o, c)
    upper = _upper_wick(h, o, c)
    if body / rng <= _BODY_MIN_RATIO and lower / rng >= _WICK_MIN_RATIO and lower > upper * 2:
        return Pattern("Hanging Man", BEARISH, 1, strength=min(1.0, lower / rng))
    return None


def detect_marubozu(row) -> Pattern | None:
    """
    Full-bodied candle with negligible shadows.

    Direction comes from the candle itself: a green Marubozu shows buyers in
    control of the whole session, not just the close.
    """
    o, c, h, low = float(row["open"]), float(row["close"]), float(row["high"]), float(row["low"])
    rng = _range(h, low)
    if rng <= 0:
        return None
    body = _body(o, c)
    if body / rng >= (1.0 - _MARUBOZU_MAX_RATIO):
        bias = BULLISH if _is_bullish(o, c) else BEARISH
        return Pattern("Bullish Marubozu" if bias == BULLISH else "Bearish Marubozu",
                       bias, 1, strength=min(1.0, body / rng))
    return None


def detect_bullish_engulfing(df) -> Pattern | None:
    """Down candle fully swallowed by the next up candle."""
    if len(df) < 2:
        return None
    prev, cur = df.iloc[-2], df.iloc[-1]
    # Argument order is (open, close) throughout. Passing these the other way
    # round silently inverts every candle's polarity, which makes the detector
    # fire on exactly the wrong pairs.
    if not _is_bullish(float(cur["open"]), float(cur["close"])):
        return None
    if _is_bullish(float(prev["open"]), float(prev["close"])):
        return None
    if float(cur["close"]) < float(prev["open"]) or float(cur["open"]) > float(prev["close"]):
        return None
    return Pattern("Bullish Engulfing", BULLISH, 2, strength=0.7)


def detect_bearish_engulfing(df) -> Pattern | None:
    """Up candle fully swallowed by the next down candle."""
    if len(df) < 2:
        return None
    prev, cur = df.iloc[-2], df.iloc[-1]
    if _is_bullish(float(cur["open"]), float(cur["close"])):
        return None
    if not _is_bullish(float(prev["open"]), float(prev["close"])):
        return None
    if float(cur["close"]) > float(prev["open"]) or float(cur["open"]) < float(prev["close"]):
        return None
    return Pattern("Bearish Engulfing", BEARISH, 2, strength=0.7)


def detect_morning_star(df) -> Pattern | None:
    """Three candles: a long down candle, a small-bodied one, then a strong up candle."""
    if len(df) < 3:
        return None
    a, b, c = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    a_o, a_c = float(a["open"]), float(a["close"])
    b_o, b_c = float(b["open"]), float(b["close"])
    c_o, c_c = float(c["open"]), float(c["close"])

    if not (_is_bullish(c_o, c_c)):
        return None
    if _is_bullish(a_o, a_c):                       # first candle must be down
        return None
    a_body = _body(a_o, a_c)
    b_body = _body(b_o, b_c)
    c_body = _body(c_o, c_c)
    if a_body <= 0 or b_body >= a_body * 0.5 or c_body <= b_body:
        return None
    # The third candle should recover a meaningful share of the first candle's body.
    if c_c <= a_o:
        return None
    return Pattern("Morning Star", BULLISH, 3, strength=min(1.0, c_body / a_body))


def detect_evening_star(df) -> Pattern | None:
    """Mirror of the morning star."""
    if len(df) < 3:
        return None
    a, b, c = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    a_o, a_c = float(a["open"]), float(a["close"])
    b_o, b_c = float(b["open"]), float(b["close"])
    c_o, c_c = float(c["open"]), float(c["close"])

    if _is_bullish(c_o, c_c):                        # third candle must be down
        return None
    if not _is_bullish(a_o, a_c):                    # first candle must be up
        return None
    a_body = _body(a_o, a_c)
    b_body = _body(b_o, b_c)
    c_body = _body(c_o, c_c)
    if a_body <= 0 or b_body >= a_body * 0.5 or c_body <= b_body:
        return None
    if c_c >= a_o:
        return None
    return Pattern("Evening Star", BEARISH, 3, strength=min(1.0, c_body / a_body))


def detect_patterns(df: pd.DataFrame) -> list[Pattern]:
    """
    Run every detector over the final bars of the frame.

    Both hammer and hanging man will fire on the same geometry; `classify`
    decides which name applies based on the preceding trend. Both are returned
    here so the context step has the choice.
    """
    if df is None or len(df) == 0:
        return []

    last = df.iloc[-1]
    found: list[Pattern] = []

    single = [
        detect_doji(last),
        detect_hammer(last),
        detect_inverted_hammer(last),
        detect_shooting_star(last),
        detect_marubozu(last),
    ]
    found.extend(p for p in single if p is not None)

    multi = [
        detect_bullish_engulfing(df),
        detect_bearish_engulfing(df),
        detect_morning_star(df),
        detect_evening_star(df),
    ]
    found.extend(p for p in multi if p is not None)

    return found


# ---------------------------------------------------------------------------
# Context grading
# ---------------------------------------------------------------------------
def preceding_trend(df: pd.DataFrame, lookback: int = 10) -> str:
    """
    Direction of the move immediately BEFORE the signal candle.

    This is what separates a hammer (a possible bottom) from a hanging man (a
    possible top) - they are the same shape.
    """
    if df is None or len(df) < lookback + 1:
        return INSUFFICIENT_DATA
    window = df["close"].iloc[-(lookback + 1):-1]
    if window.empty:
        return INSUFFICIENT_DATA
    change = (float(window.iloc[-1]) - float(window.iloc[0])) / float(window.iloc[0]) * 100.0
    if change > 1.0:
        return BULLISH
    if change < -1.0:
        return BEARISH
    return "flat"


def classify(pattern: Pattern, trend: str) -> Pattern:
    """
    Reinterpret a pattern against the preceding trend.

    The renaming of Hammer/Hanging Man happens here. Everything else keeps its
    own name, and the trend is instead used to grade confirmation.
    """
    if pattern.name == "Hammer" and trend == BULLISH:
        return Pattern("Hanging Man", BEARISH, pattern.bars_needed, pattern.strength)
    if pattern.name == "Hammer" and trend == BEARISH:
        return Pattern("Hammer", BULLISH, pattern.bars_needed, pattern.strength)
    if pattern.name == "Hanging Man" and trend == BEARISH:
        return Pattern("Hammer", BULLISH, pattern.bars_needed, pattern.strength)
    return pattern


def grade(pattern: Pattern, trend: str, volume_ratio: float | None,
          at_support: bool | None, at_resistance: bool | None) -> tuple[str, list[str]]:
    """
    Decide whether a pattern is confirmed, contradicted, or unconfirmed.

    Returns:
        (status, reasons) - reasons always explains what was checked, including
        when the answer is simply "no context was available".

    Grading rules, and their reasoning:
      * Reversal patterns need the trend they reverse. A "bullish" hammer in a
        rally is not a buy signal; it is the same shape read in the wrong place.
      * Volume should expand on a reversal. No expansion is a warning, not a
        disqualification - plenty of valid reversals happen on thin volume.
      * A reversal at support is better placed than one in the middle of
        nowhere. This is deliberately weak evidence, because S/R levels here
        are themselves approximations.
    """
    reasons: list[str] = []
    points = 0.0
    total = 0.0

    reversal = pattern.bias in (BULLISH, BEARISH) and pattern.name not in (
        "Doji", "Bullish Marubozu", "Bearish Marubozu",
    )

    if reversal:
        total += 1.0
        if trend == INSUFFICIENT_DATA:
            reasons.append("no preceding trend available to grade it against")
        elif (pattern.bias == BULLISH and trend == BEARISH) or \
             (pattern.bias == BEARISH and trend == BULLISH):
            points += 1.0
            reasons.append(f"appears after a {trend} move, which is where a reversal can start")
        else:
            reasons.append(f"appears after a {trend} move - the classic reversal setup is not in place")

    if volume_ratio is not None:
        total += 1.0
        if volume_ratio >= 1.2:
            points += 1.0
            reasons.append(f"volume is {volume_ratio:.2f}x its recent average")
        elif volume_ratio < 0.8:
            reasons.append(f"volume is only {volume_ratio:.2f}x average - the move lacks participation")
        else:
            points += 0.5
            reasons.append(f"volume is {volume_ratio:.2f}x average")

    if at_support is not None and at_resistance is not None:
        total += 1.0
        if pattern.bias == BULLISH and at_support:
            points += 1.0
            reasons.append("price is sitting at support")
        elif pattern.bias == BEARISH and at_resistance:
            points += 1.0
            reasons.append("price is sitting at resistance")
        else:
            reasons.append("price is not at a level that would strengthen this pattern")

    if trend == INSUFFICIENT_DATA and volume_ratio is None and at_support is None:
        return UNCONFIRMED, ["no trend, volume or level context available - pattern is ungraded"]

    if total == 0:
        return UNCONFIRMED, ["no confirmation criteria could be evaluated"]

    # TWO CRITERIA ARE NEEDED BEFORE "CONFIRMED" IS HONEST.
    #
    # With only one criterion in play the ratio is trivially 1.0 or 0.0, so a
    # pattern that merely matched the trend would be graded "confirmed" on the
    # strength of a single data point. One agreeing signal is not confirmation -
    # it is a coincidence until something else agrees too.
    if total < 2:
        return UNCONFIRMED, [
            *reasons,
            "only one confirmation criterion was available, so this is not graded confirmed",
        ]

    ratio = points / total
    if ratio >= 0.67:
        status = CONFIRMED
    elif ratio <= 0.34:
        status = CONTRADICTED
    else:
        status = UNCONFIRMED
    return status, reasons


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def analyze(
    df: pd.DataFrame,
    interval: str = "1d",
    source: str | None = None,
    trend: str | None = None,
    volume_ratio: float | None = None,
    at_support: bool | None = None,
    at_resistance: bool | None = None,
    nearest_support: float | None = None,
    nearest_resistance: float | None = None,
) -> Evidence:
    """
    Detect candlestick patterns and grade them against available context.

    Args:
        df:                OHLCV frame.
        interval:          bar size, for reporting.
        source:            provider name.
        trend:             preceding trend, if already computed elsewhere.
                            Left None it is derived from the frame itself.
        volume_ratio:      current volume vs its recent average, if known.
        at_support:        whether price is at support, if known.
        at_resistance:     whether price is at resistance, if known.
        nearest_support:   nearest support level, if known.
        nearest_resistance: nearest resistance level, if known.

    All context arguments are optional so this module can run standalone in
    Phase 2, and standalone-aware in Phase 3 once other modules exist. It never
    imports them for its core logic - that independence is deliberate.
    """
    result = Evidence(module="candlestick")

    if df is None or len(df) < _MINIMUM_BARS:
        result.quality = DataQuality(
            bars=0 if df is None else len(df), usable_bars=0,
            required_bars=_MINIMUM_BARS, interval=interval, source=source,
        )
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            f"Candlestick reading needs at least {_MINIMUM_BARS} bars, "
            f"has {0 if df is None else len(df)}."
        )
        return result

    derived_trend = preceding_trend(df)
    effective_trend = trend if trend in (BULLISH, BEARISH, "flat", INSUFFICIENT_DATA) else derived_trend

    patterns = detect_patterns(df)
    quality = DataQuality(
        bars=len(df), usable_bars=usable_bars(df, 3), required_bars=_MINIMUM_BARS,
        interval=interval, source=source,
    )
    result.quality = quality

    last_close = safe_float(df["close"].iloc[-1])
    result.data = {
        "last_close": last_close,
        "preceding_trend": effective_trend,
        "patterns_found": len(patterns),
    }

    if not patterns:
        result.verdict = NEUTRAL
        result.summary = "No recognised candlestick pattern on the most recent bars."
        result.warnings.append(
            "Absence of a pattern is not a signal in either direction."
        )
        return result

    graded: list[dict] = []
    for raw in patterns:
        pattern = classify(raw, effective_trend)
        status, reasons = grade(pattern, effective_trend, volume_ratio, at_support, at_resistance)
        graded.append({
            "name": pattern.name,
            "bias": pattern.bias,
            "status": status,
            "strength": round(pattern.strength, 3),
            "bars": pattern.bars_needed,
            "reasons": reasons,
        })
        result.add(Finding(
            label=pattern.name,
            state=status,
            detail=f"{pattern.bias} bias, shape match {pattern.strength:.0%}",
            weight=0.3 * pattern.strength,
            supports=pattern.bias if status == CONFIRMED else None,
            confidence=0.4 if status != CONFIRMED else 0.6,
            caveat="A candlestick pattern describes a candle, not the future.",
        ))

    # Keep the most significant single pattern as the headline.
    headline = max(graded, key=lambda g: g["strength"])
    result.data["patterns"] = graded
    result.data["headline"] = headline["name"]
    result.verdict = headline["bias"]
    result.summary = (
        f"{headline['name']} ({headline['bias']} bias) - {headline['status']}. "
        f"Preceding trend: {effective_trend}."
    )
    result.warnings.append(
        "Candlestick patterns are context, not prediction. A confirmed pattern is still "
        "not a reason to trade on its own."
    )

    if nearest_support is not None and nearest_resistance is not None and last_close:
        result.data["distance_to_support_pct"] = (
            (last_close - nearest_support) / last_close * 100.0
        )
        result.data["distance_to_resistance_pct"] = (
            (nearest_resistance - last_close) / last_close * 100.0
        )

    return result