"""
VOLUME ANALYSIS
===============
Volume is the cheapest available check on whether a price move is real.

WHY IT MATTERS HERE
-------------------
A price move on thin volume is a move fewer people agreed to. That is worth
knowing before drawing any conclusion from the move - and it is the main input
to the liquidity half of the risk module, which is the half that keeps a small
account from being hurt.

WHAT IS REPORTED
----------------
Relative volume (today against its own recent average) rather than raw share
counts, because raw volume is not comparable between a Reliance and a small-cap.
Everything is expressed as a ratio to the symbol's own history.

ON-BALANCE VOLUME
-----------------
OBV's slope is the signal. Its level is meaningless and is not comparable across
symbols, so only direction is reported. OBV rising while price falls is
divergence and is called out explicitly.
"""

from __future__ import annotations

import pandas as pd

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    NEUTRAL,
    DataQuality,
    Evidence,
    Finding,
    safe_float,
    usable_bars,
)
from engine import indicators

_AVERAGE_WINDOW = 20
_DIVERGENCE_WINDOW = 20
_MINIMUM_BARS = 25


def relative_volume(volume: pd.Series, window: int = _AVERAGE_WINDOW) -> float | None:
    """
    Latest volume divided by its own trailing average.

    The trailing average deliberately EXCLUDES today. Including it would damp
    the reading - a day three times normal would pull the average up enough to
    report "1.8x normal", understating exactly the surge worth noticing.
    """
    if volume is None or len(volume) < window + 1:
        return None
    average = float(volume.iloc[-window - 1:-1].mean())
    if average <= 0:
        return None
    return safe_float(volume.iloc[-1] / average)


def volume_state(ratio: float | None) -> str:
    if ratio is None:
        return INSUFFICIENT_DATA
    if ratio >= 2.0:
        return "very heavy"
    if ratio >= 1.5:
        return "heavy"
    if ratio >= 1.2:
        return "above average"
    if ratio >= 0.8:
        return "normal"
    if ratio >= 0.5:
        return "below average"
    return "very light"


def obv_direction(close: pd.Series, volume: pd.Series, window: int = _DIVERGENCE_WINDOW) -> str | None:
    """
    Direction of OBV over the last `window` bars.

    Returns BULLISH, BEARISH or NEUTRAL, or None when there is not enough data.
    """
    if close is None or len(close) < window + 5:
        return None
    try:
        obv = indicators.obv(close, volume)
    except ValueError:
        return None
    change = float(obv.iloc[-1]) - float(obv.iloc[-window])
    scale = float(volume.iloc[-window:].abs().sum()) or 1.0
    if abs(change) / scale < 0.02:
        return NEUTRAL
    return BULLISH if change > 0 else BEARISH


def detect_divergence(close: pd.Series, obv: pd.Series, window: int = _DIVERGENCE_WINDOW) -> str | None:
    """
    Price and OBV moving in opposite directions.

    Bearish divergence: price at a new high, OBV not.
    Bullish divergence: price at a new low, OBV not.

    Weak evidence, and reported as such. It is a warning that participation is
    fading, not a forecast of the turn.
    """
    if len(close) < window + 5 or len(obv) < window + 5:
        return None
    price_change = float(close.iloc[-1]) - float(close.iloc[-window])
    obv_change = float(obv.iloc[-1]) - float(obv.iloc[-window])
    if price_change > 0 and obv_change < 0:
        return "bearish divergence - price up, participation down"
    if price_change < 0 and obv_change > 0:
        return "bullish divergence - price down, participation up"
    return None


def liquidity_grade(ratio: float | None, median_volume: float | None) -> str:
    """
    Rough tradability label, used by the risk module.

    Median volume rather than the latest bar: a single quiet afternoon should
    not reclassify a stock as illiquid.
    """
    if median_volume is None or ratio is None:
        return INSUFFICIENT_DATA
    if median_volume < 50_000 or ratio < 0.5:
        return "thin"
    if median_volume < 250_000 or ratio < 0.8:
        return "moderate"
    return "good"


def analyze(df: pd.DataFrame, interval: str = "1d", source: str | None = None) -> Evidence:
    """Volume reading for one symbol."""
    result = Evidence(module="volume")

    if df is None or "volume" not in getattr(df, "columns", []) or len(df) < _MINIMUM_BARS:
        available = 0 if df is None else len(df)
        result.quality = DataQuality(bars=available, usable_bars=0,
                                     required_bars=_MINIMUM_BARS, interval=interval, source=source)
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            f"Volume reading needs at least {_MINIMUM_BARS} bars of OHLCV, has {available}."
        )
        return result

    volume = df["volume"].fillna(0.0)
    close = df["close"].dropna()

    ratio = relative_volume(volume)
    median_volume = safe_float(volume.median())
    obv_dir = obv_direction(close, volume)
    obv_series = None
    try:
        obv_series = indicators.obv(close, volume)
    except ValueError:
        pass
    divergence = detect_divergence(close, obv_series) if obv_series is not None else None

    result.quality = DataQuality(
        bars=len(df), usable_bars=usable_bars(df, _DIVERGENCE_WINDOW),
        required_bars=_MINIMUM_BARS, interval=interval, source=source,
    )
    result.data = {
        "last_volume": safe_float(volume.iloc[-1]),
        "average_volume_20": safe_float(volume.iloc[-_AVERAGE_WINDOW:].mean()),
        "median_volume": median_volume,
        "relative_volume": ratio,
        "obv_direction": obv_dir,
        "liquidity": liquidity_grade(ratio, median_volume),
        "divergence": divergence,
    }

    result.add(Finding(
        label="Relative volume", state=volume_state(ratio),
        detail=f"{ratio:.2f}x its 20-bar average" if ratio is not None else "",
        weight=0.35, supports=None, confidence=0.7,
        caveat="High volume confirms a move is being traded. It does not say which way.",
    ))
    result.add(Finding(
        label="OBV trend", state=obv_dir or INSUFFICIENT_DATA,
        weight=0.3, supports=obv_dir if obv_dir in (BULLISH, BEARISH) else None,
        confidence=0.55,
        caveat="OBV level is not comparable between symbols; only its direction is.",
    ))
    if divergence:
        result.add(Finding(
            label="Divergence", state=divergence, weight=0.25,
            supports=None, confidence=0.45,
            caveat="A warning about participation, not a prediction.",
        ))

    liquidity = result.data["liquidity"]
    if liquidity == "thin":
        result.warnings.append(
            "Thin liquidity: a position may be hard to enter or exit near the quoted price."
        )
    if ratio is not None and ratio >= 2.0:
        result.warnings.append(
            "Unusually heavy volume - worth confirming this is news and not a data artefact."
        )

    result.verdict = _overall(result, ratio, obv_dir, divergence)
    result.summary = _summarise(result, ratio, liquidity)
    return result


def _overall(result: Evidence, ratio, obv_dir, divergence) -> str:
    """
    Volume is context, so it rarely has a verdict of its own.

    It only takes a direction when it has something specific to say - heavy
    volume agreeing with an OBV trend, or a clear divergence.
    """
    if divergence and "bearish" in divergence:
        return BEARISH
    if ratio is not None and ratio >= 1.5 and obv_dir == BULLISH:
        return BULLISH
    if ratio is not None and ratio >= 1.5 and obv_dir == BEARISH:
        return BEARISH
    if ratio is None and obv_dir is None:
        return INSUFFICIENT_DATA
    return NEUTRAL


def _summarise(result: Evidence, ratio, liquidity) -> str:
    if ratio is None:
        return "Volume reading unavailable."
    return (f"Volume {volume_state(ratio)} at {ratio:.2f}x average. "
            f"Liquidity assessed as {liquidity}.")