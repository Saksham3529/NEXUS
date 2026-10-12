"""
SUPPORT AND RESISTANCE
======================
Where price has reacted before, and how close it is to reacting again.

HOW THE LEVELS ARE FOUND
------------------------
Two independent methods, reported separately rather than merged into one
fabricated number:

  1. PIVOT POINTS - derived from the previous period's high, low and close.
     Arithmetic, not judgement. Useful intraday, where they are the conventional
     reference.

  2. SWING LEVELS - recent local highs and lows where price turned. These
     describe where the market actually behaved.

METHOD 2 IS THE USEFUL ONE, AND IT IS AN APPROXIMATION
-----------------------------------------------------
These are not facts about the market. A level is "somewhere price turned a few
times recently", and it will move as the window moves. Each level therefore
carries a `touches` count and a recency rank so the UI can weight it, and
nothing here claims a level will hold. Prices also cluster - if five swing highs
land within 0.3% of each other, that is one level, not five, and they are
clustered accordingly.

TOO MANY LEVELS IS ALSO A FAILURE
----------------------------------
If everything is support, nothing is. More than a handful is reported as
`crowded`, which is a warning that the market is in a range with no clean edge -
often the correct conclusion.
"""

from __future__ import annotations

import pandas as pd

from analysis.base import (
    INSUFFICIENT_DATA,
    DataQuality,
    Evidence,
    Finding,
    safe_float,
    usable_bars,
)

_CLUSTER_TOLERANCE_PCT = 0.6   # levels within this are treated as one
_MAX_LEVELS = 6
_LOOKBACK = 120
_MINIMUM_BARS = 30


def classic_pivots(prev_high: float, prev_low: float, prev_close: float) -> dict:
    """
    Classic floor-trader pivots from one prior period.

    These are arithmetic identities, not analysis. Reported because traders
    watch them and intraday support/resistance is often referenced to them.
    """
    if prev_high is None or prev_low is None or prev_close is None or prev_high <= prev_low:
        return {}
    pivot = (prev_high + prev_low + prev_close) / 3.0
    span = prev_high - prev_low
    return {
        "pivot": pivot,
        "r1": 2 * pivot - prev_low,
        "r2": pivot + span,
        "r3": prev_high + 2 * (pivot - prev_low),
        "s1": 2 * pivot - prev_high,
        "s2": pivot - span,
        "s3": prev_low - 2 * (prev_high - pivot),
    }


def find_swing_levels(df: pd.DataFrame, lookback: int = _LOOKBACK,
                      half_width: int = 3) -> list[dict]:
    """
    Local turning points, clustered by proximity.

    A swing high is a bar whose high exceeds the high of the `half_width` bars
    either side. Simple, non-repainting, and it will find some noise - hence
    the clustering and the touches weighting.

    A frame shorter than the lookback is NOT rejected. `lookback` is a
    preference for how much history to consider, not a requirement: a stock
    three months old still has usable structure, and returning nothing for it
    would be reporting "no levels" when the truth is "fewer bars than usual".
    """
    if df is None or len(df) < half_width * 2 + 2:
        return []

    span = min(lookback, len(df) - half_width)
    window = df.iloc[-span:] if span < len(df) else df
    highs = window["high"].to_numpy(dtype=float)
    lows = window["low"].to_numpy(dtype=float)
    n = len(window)

    highs_idx = [i for i in range(half_width, n - half_width)
                 if highs[i] >= highs[i - half_width: i + half_width + 1].max()]
    lows_idx = [i for i in range(half_width, n - half_width)
                if lows[i] <= lows[i - half_width: i + half_width + 1].min()]

    total = max(1, n - 1)
    raw: list[dict] = []

    for i in highs_idx:
        raw.append({"price": float(highs[i]), "kind": "resistance",
                    "recency": (total - i) / total, "index": i})
    for i in lows_idx:
        raw.append({"price": float(lows[i]), "kind": "support",
                    "recency": (total - i) / total, "index": i})

    if not raw:
        return []

    raw.sort(key=lambda r: r["price"])
    clusters: list[dict] = []
    for level in raw:
        if clusters and abs(level["price"] - clusters[-1]["price"]) / clusters[-1]["price"] * 100.0 <= _CLUSTER_TOLERANCE_PCT:
            cluster = clusters[-1]
            cluster["price"] = (cluster["price"] * cluster["touches"] + level["price"]) / (cluster["touches"] + 1)
            cluster["touches"] += 1
            cluster["recency"] = max(cluster["recency"], level["recency"])
        else:
            clusters.append({**level, "touches": 1})

    return clusters


def split_levels(levels: list[dict], price: float) -> tuple[list[dict], list[dict]]:
    """Split into support (below price) and resistance (above)."""
    supports = [l for l in levels if l["price"] < price]
    resistances = [l for l in levels if l["price"] > price]
    supports.sort(key=lambda l: l["price"], reverse=True)      # nearest first
    resistances.sort(key=lambda l: l["price"])
    return supports[:_MAX_LEVELS], resistances[:_MAX_LEVELS]


def _strength(level: dict) -> float:
    """How much a level is trusted: repeated touches plus recency."""
    return min(1.0, (level["touches"] / 3.0) * 0.6 + level["recency"] * 0.4)


def analyze(df: pd.DataFrame, interval: str = "1d", source: str | None = None) -> Evidence:
    """
    Support and resistance levels for one symbol.
    """
    result = Evidence(module="support_resistance")

    if df is None or not {"high", "low", "close"} <= set(getattr(df, "columns", [])) \
            or len(df) < _MINIMUM_BARS:
        available = 0 if df is None else len(df)
        result.quality = DataQuality(bars=available, usable_bars=0,
                                     required_bars=_MINIMUM_BARS, interval=interval, source=source)
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            f"Level detection needs at least {_MINIMUM_BARS} bars, has {available}."
        )
        return result

    price = safe_float(df["close"].iloc[-1])
    levels = find_swing_levels(df)
    supports, resistances = split_levels(levels, price) if price else ([], [])

    pivots = {}
    if len(df) >= 2:
        prev = df.iloc[-2]
        pivots = classic_pivots(
            safe_float(prev["high"]), safe_float(prev["low"]), safe_float(prev["close"])
        )

    nearest_support = supports[0]["price"] if supports else None
    nearest_resistance = resistances[0]["price"] if resistances else None

    at_support = _near(nearest_support, price)
    at_resistance = _near(nearest_resistance, price)

    result.quality = DataQuality(
        bars=len(df), usable_bars=usable_bars(df, 3), required_bars=_MINIMUM_BARS,
        interval=interval, source=source,
    )
    result.data = {
        "price": price,
        "support": [_describe(l, price) for l in supports],
        "resistance": [_describe(l, price) for l in resistances],
        "nearest_support": nearest_support,
        "nearest_resistance": nearest_resistance,
        "distance_to_support_pct": _distance(price, nearest_support),
        "distance_to_resistance_pct": _distance(price, nearest_resistance),
        "at_support": at_support,
        "at_resistance": at_resistance,
        "pivots": {k: safe_float(v) for k, v in pivots.items()},
        "level_count": len(levels),
    }

    if supports:
        result.add(Finding(
            label="Nearest support", state=f"{nearest_support:,.2f}",
            detail=f"{result.data['distance_to_support_pct']:.2f}% below" if price and nearest_support else "",
            weight=0.35, supports=None, confidence=_strength(supports[0]),
            caveat="An approximation from recent reactions, not a proven floor.",
        ))
    if resistances:
        result.add(Finding(
            label="Nearest resistance", state=f"{nearest_resistance:,.2f}",
            detail=f"{result.data['distance_to_resistance_pct']:.2f}% above" if price and nearest_resistance else "",
            weight=0.35, supports=None, confidence=_strength(resistances[0]),
            caveat="An approximation from recent reactions, not a proven ceiling.",
        ))

    crowded = len(levels) > _MAX_LEVELS * 2
    if crowded:
        result.warnings.append(
            f"{len(levels)} levels clustered on both sides. Price is in a range with no clean "
            "structure - edge cases in a market like this are usually worse than they look."
        )
    if not supports and not resistances:
        result.warnings.append("No meaningful levels found - insufficient price history for structure.")
    elif not supports:
        result.warnings.append(
            "No support below the current price in the recent window - price is at the lows "
            "of its range, so there is nothing identified to catch a further fall."
        )
    elif not resistances:
        result.warnings.append(
            "No resistance above the current price in the recent window - price is at the "
            "highs of its range."
        )

    result.verdict = _verdict(at_support, at_resistance, price, nearest_support,
                          nearest_resistance, len(levels))
    result.summary = _summarise(result, price, nearest_support, nearest_resistance)
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _describe(level: dict, price: float | None) -> dict:
    return {
        "price": round(level["price"], 2),
        "touches": level["touches"],
        "recency": round(level["recency"], 3),
        "strength": round(_strength(level), 3),
        "distance_pct": _distance(price, level["price"]),
    }


def _distance(price: float | None, level: float | None) -> float | None:
    if price is None or level is None or price == 0:
        return None
    return abs(level - price) / price * 100.0


def _near(level: float | None, price: float | None) -> bool:
    """
    Is price sitting on the level?

    Within 0.75%. Tight enough to mean "at" it, wide enough to survive the
    cluster tolerance used to build levels.
    """
    if level is None or price is None or price == 0:
        return False
    return abs(level - price) / price * 100.0 <= 0.75


def _verdict(at_support, at_resistance, price, nearest_support, nearest_resistance,
             level_count: int = 0) -> str:
    """
    Where price sits relative to the levels found.

    The two "nothing on that side" cases are reported distinctly from
    INSUFFICIENT DATA, and the distinction matters. A stock making fresh lows
    genuinely has no support beneath it in the recent window - that is real,
    useful information about a stock with nothing to catch a fall. Calling it
    "insufficient data" would tell the user we failed to look, when in fact we
    looked and found the price is at the bottom of its range.
    """
    if level_count == 0:
        return INSUFFICIENT_DATA
    if price is None:
        return INSUFFICIENT_DATA
    if at_support and at_resistance:
        return "at support and resistance - compressed range"
    if at_support:
        return "at support"
    if at_resistance:
        return "at resistance"
    if nearest_support is None and nearest_resistance is None:
        return "no levels found either side"
    if nearest_support is None:
        return "at the range low - no support below"
    if nearest_resistance is None:
        return "at the range high - no resistance above"
    return "between levels"


def _summarise(result: Evidence, price, nearest_support, nearest_resistance) -> str:
    if price is None:
        return "Level detection unavailable - no usable price."
    bits = [f"Price {price:,.2f} - {result.verdict}."]
    if nearest_support is not None:
        bits.append(f"Support {nearest_support:,.2f}.")
    if nearest_resistance is not None:
        bits.append(f"Resistance {nearest_resistance:,.2f}.")
    return " ".join(bits)