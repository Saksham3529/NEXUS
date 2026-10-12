"""
TREND ANALYSIS
==============
Trend direction, strength and structure.

WHAT "TREND" MEANS HERE
-----------------------
Three separate questions, deliberately kept apart because they fail
independently and mean different things:

  DIRECTION  where price is going now
  STRENGTH   how convincingly (MA spacing, slope, consistency)
  STRUCTURE  higher highs and higher lows, or lower highs and lower lows

A stock can be rising with weak structure (a bounce inside a downtrend) and
another can be flat with strong structure (coiling under resistance). Calling
both "sideways" loses the useful part.

METHOD, AND WHY IT IS NOT A BLACK BOX
-------------------------------------
Trend is derived from moving-average relationship plus measured slope, not from
a fitted model. On a 4 GB machine a regression or an HMM is not affordable and
would not be trustworthy with a few hundred bars anyway. The thresholds below
are coarse and stated as coarse; the module reports a direction with a stated
confidence rather than a precise probability, because it cannot support one.
"""

from __future__ import annotations

import pandas as pd

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    MIXED,
    NEUTRAL,
    SIDEWAYS,
    STRONG,
    WEAK,
    DataQuality,
    Evidence,
    Finding,
    safe_float,
    usable_bars,
)
from engine import indicators

_FAST = 20
_MID = 50
_SLOW = 200
_STRUCTURE_WINDOW = 20

# Core requirement: SMA50 is the slowest average the direction call actually
# needs. The 200-day average is an optional extra, and counting usable bars
# against it would make a 251-bar series report fewer usable bars than its own
# minimum - declaring the module insufficient while it reports a full verdict.
_CORE_WARMUP = 50

# Slope thresholds, as percent change over the lookback. Wide on purpose: the
# difference between "trending" and "not trending" is a judgement, not a
# measurement.
_SLOPE_STRONG = 1.5
_SLOPE_MODERATE = 0.5

# Below this percent change over the mid window, nothing is trending. Without
# this guard a perfectly flat series satisfies every "not rising" condition and
# gets reported as a downtrend.
_FLAT_SLOPE_PCT = 0.3

# How close to an average still counts as "at" it rather than "below" it.
# Rounding in the averages themselves means exact equality is rare.
_MA_PROXIMITY_PCT = 0.1

_MINIMUM_BARS = 30


def detect_structure(df: pd.DataFrame, window: int = _STRUCTURE_WINDOW) -> dict:
    """
    Higher-highs/higher-lows analysis on recent swing points.

    Uses a simple fractal: a swing high is a bar whose high is the highest in
    the few bars either side. Not a smoothed ZigZag - those repaint, and a
    structure that changes shape when you look at it is not structure.

    Returns a dict; empty keys mean the series did not contain enough swings to
    say, which is different from saying "no structure".
    """
    if df is None or len(df) < window * 2:
        return {"pattern": INSUFFICIENT_DATA, "swing_highs": 0, "swing_lows": 0}

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    half = 2

    swing_highs: list[int] = []
    swing_lows: list[int] = []
    for i in range(half, len(df) - half):
        window_high = highs[i - half: i + half + 1]
        window_low = lows[i - half: i + half + 1]
        if highs[i] == window_high.max():
            swing_highs.append(i)
        if lows[i] == window_low.min():
            swing_lows.append(i)

    # Keep only the most recent few of each.
    swing_highs = swing_highs[-3:]
    swing_lows = swing_lows[-3:]

    if len(swing_highs) < 2 or len(swing_lows) < 2:
        return {"pattern": INSUFFICIENT_DATA, "swing_highs": len(swing_highs),
                "swing_lows": len(swing_lows)}

    higher_high = highs[swing_highs[-1]] > highs[swing_highs[-2]]
    higher_low = lows[swing_lows[-1]] > lows[swing_lows[-2]]
    lower_high = highs[swing_highs[-1]] < highs[swing_highs[-2]]
    lower_low = lows[swing_lows[-1]] < lows[swing_lows[-2]]

    if higher_high and higher_low:
        pattern = "higher highs, higher lows"
    elif lower_high and lower_low:
        pattern = "lower highs, lower lows"
    else:
        pattern = MIXED

    return {
        "pattern": pattern,
        "swing_highs": len(swing_highs),
        "swing_lows": len(swing_lows),
        "last_swing_high": safe_float(highs[swing_highs[-1]]),
        "last_swing_low": safe_float(lows[swing_lows[-1]]),
    }


def slope_pct(series: pd.Series, window: int) -> float | None:
    """Percent change across `window` bars."""
    if series is None or len(series) < window + 1:
        return None
    first = safe_float(series.iloc[-window - 1])
    last = safe_float(series.iloc[-1])
    if first is None or last is None or first == 0:
        return None
    return (last - first) / abs(first) * 100.0


def grade_strength(fast_slope, mid_slope, separation_pct) -> str:
    """
    Coarse strength label from slope and MA separation.

    None of these three is a strong signal alone; requiring more than one keeps
    a single noisy reading from producing "strong".
    """
    if fast_slope is None or mid_slope is None:
        return INSUFFICIENT_DATA
    scores = 0
    for slope in (fast_slope, mid_slope):
        if slope is not None and abs(slope) >= _SLOPE_STRONG:
            scores += 1
        elif slope is not None and abs(slope) >= _SLOPE_MODERATE:
            scores += 0.5
    if separation_pct is not None:
        if abs(separation_pct) >= 5.0:
            scores += 1
        elif abs(separation_pct) >= 2.0:
            scores += 0.5

    if scores >= 2.0:
        return STRONG
    if scores >= 1.0:
        return "moderate"
    if scores > 0:
        return WEAK
    return SIDEWAYS


def analyze(df: pd.DataFrame, interval: str = "1d", source: str | None = None) -> Evidence:
    """
    Full trend reading: direction, strength and structure.
    """
    result = Evidence(module="trend")

    if df is None or "close" not in getattr(df, "columns", []) or len(df) < _MINIMUM_BARS:
        available = 0 if df is None else len(df)
        result.quality = DataQuality(bars=available, usable_bars=0,
                                     required_bars=_MINIMUM_BARS, interval=interval, source=source)
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            f"Trend reading needs at least {_MINIMUM_BARS} bars, has {available}."
        )
        return result

    close = df["close"].dropna()
    price = safe_float(close.iloc[-1])

    fast = indicators.sma(close, _FAST)
    mid = indicators.sma(close, _MID)
    slow = indicators.sma(close, _SLOW)

    fast_v = safe_float(fast.dropna().iloc[-1]) if fast.notna().any() else None
    mid_v = safe_float(mid.dropna().iloc[-1]) if mid.notna().any() else None
    slow_v = safe_float(slow.dropna().iloc[-1]) if slow.notna().any() else None

    fast_slope = slope_pct(close, _FAST)
    mid_slope = slope_pct(close, _MID)

    separation = None
    if fast_v and mid_v and mid_v:
        separation = (fast_v - mid_v) / mid_v * 100.0

    structure = detect_structure(df)

    result.quality = DataQuality(
        bars=len(df), usable_bars=usable_bars(df, _CORE_WARMUP), required_bars=_MINIMUM_BARS,
        interval=interval, source=source,
    )
    if slow_v is None:
        result.quality.notes.append(
            "No 200-day average yet - the long-term leg of the trend is unknown."
        )

    result.data = {
        "price": price,
        "sma_20": fast_v, "sma_50": mid_v, "sma_200": slow_v,
        "fast_slope_pct": fast_slope, "mid_slope_pct": mid_slope,
        "ma_separation_pct": separation,
        "strength": grade_strength(fast_slope, mid_slope, separation),
        "structure": structure,
    }

    direction = _direction(price, fast_v, mid_v, slow_v, fast_slope, mid_slope)
    strength = result.data["strength"]
    result.data["direction"] = direction

    result.add(Finding(
        label="Trend direction", state=direction,
        detail=_direction_detail(price, fast_v, mid_v, slow_v),
        weight=0.5, supports=direction if direction in (BULLISH, BEARISH) else None,
        confidence=_direction_confidence(fast_slope, mid_slope, separation),
        caveat="Trend is measured from past price. It says nothing about what happens next.",
    ))
    result.add(Finding(
        label="Trend strength", state=strength,
        weight=0.3, supports=None, confidence=0.6,
        caveat="Thresholds are deliberately coarse.",
    ))
    result.add(Finding(
        label="Structure", state=structure.get("pattern", INSUFFICIENT_DATA),
        detail=(f"{structure.get('swing_highs', 0)} swing highs, "
                f"{structure.get('swing_lows', 0)} swing lows detected"),
        weight=0.35, supports=_structure_bias(structure.get("pattern")),
        confidence=0.5 if structure.get("pattern") != INSUFFICIENT_DATA else 0.0,
    ))

    result.verdict = direction if direction != INSUFFICIENT_DATA else SIDEWAYS
    result.summary = (
        f"Trend {result.verdict}, {strength}. "
        f"Structure: {structure.get('pattern', INSUFFICIENT_DATA)}."
    )
    return result


def _direction(price, fast, mid, slow, fast_slope, mid_slope) -> str:
    """
    Direction from MA position and slope agreement.

    Requires slope and MA position to AGREE. Price above a rising MA, or below
    a falling one, is the trend. Price above a falling MA is a bounce inside a
    decline - a different thing, and reported as such.

    THE FLATNESS GUARD MATTERS MORE THAN IT LOOKS
    -----------------------------------------------
    Judging purely on `price > ma` classifies a perfectly flat series as
    BEARISH: price equals the average, so every "above" test fails, and a flat
    slope is not "rising", so every rising test fails too - leaving all the
    bearish conditions satisfied by nothing at all. A flat market has to be
    reported flat before any directional comparison is meaningful.
    """
    if price is None or fast is None or mid is None:
        return INSUFFICIENT_DATA

    # Neither average is actually moving. Nothing to call here.
    if abs(mid_slope or 0.0) < _FLAT_SLOPE_PCT:
        return SIDEWAYS

    above_fast = price > fast * (1 + _MA_PROXIMITY_PCT / 100.0)
    above_mid = price > mid * (1 + _MA_PROXIMITY_PCT / 100.0)
    above_slow = price > slow * (1 + _MA_PROXIMITY_PCT / 100.0) if slow is not None else above_mid

    rising_fast = (fast_slope or 0) > _FLAT_SLOPE_PCT
    rising_mid = (mid_slope or 0) > _FLAT_SLOPE_PCT

    if above_fast and above_mid and above_slow and rising_fast and rising_mid:
        return BULLISH
    if not above_fast and not above_mid and not above_slow and not rising_fast and not rising_mid:
        return BEARISH

    # Mixed MA position is sideways unless the slopes agree clearly.
    if above_fast != above_mid:
        return MIXED
    if rising_fast and rising_mid:
        return BULLISH
    if not rising_fast and not rising_mid:
        return BEARISH
    return SIDEWAYS


def _direction_confidence(fast_slope, mid_slope, separation) -> float:
    """Rises when slope and MA separation agree. Never claims to be certain."""
    if fast_slope is None or mid_slope is None:
        return 0.3
    agree = (fast_slope > 0) == (mid_slope > 0)
    if not agree:
        return 0.35
    score = 0.5
    if abs(fast_slope) >= _SLOPE_MODERATE:
        score += 0.15
    if separation is not None and abs(separation) >= 2.0:
        score += 0.15
    return min(0.9, score)


def _direction_detail(price, fast, mid, slow) -> str:
    parts = []
    for label, value in (("SMA20", fast), ("SMA50", mid), ("SMA200", slow)):
        if value is None:
            parts.append(f"{label} n/a")
        elif price is not None:
            parts.append(f"{'above' if price > value else 'below'} {label}")
    return ", ".join(parts) if parts else ""


def _structure_bias(pattern) -> str | None:
    if pattern == "higher highs, higher lows":
        return BULLISH
    if pattern == "lower highs, lower lows":
        return BEARISH
    return None