"""
MARKET CONTEXT
==============
The state of the broader market, and whether a stock's signal is being made
into a tailwind or a headwind by it.

WHY THIS IS A SEPARATE MODULE
------------------------------
A stock signal read in isolation is misleading more often than not. A breakout
in a collapsing market is a short setup far more often than a long one, and no
amount of analysis of that one stock will tell you so. This module exists to put
the other readings in context, and it is deliberately kept apart so it can be
skipped when there is no data - rather than a missing index quietly producing
a confident-sounding context from nothing.

HONESTY ABOUT WHAT IS AVAILABLE
-------------------------------
Free data sources give index prices, not breadth, not volatility indices, not
advance/decline counts. So this module reports:

  * what it has:  index level, change, and a coarse trend per index
  * what it does not have and will not invent: breadth, VIX, sector rotation

`MarketContext.notes` from the provider is surfaced verbatim, so a partial
context is visible as partial rather than quietly rendered as complete.

A SIGNAL READ WITHOUT CONTEXT IS STILL REPORTED
-----------------------------------------------
When no index data is available, the verdict is INSUFFICIENT_DATA and the
caller is told to treat the stock signal as unconfirmed-by-context. That is
different from a bearish context, and the two must not be conflated in the UI.
"""

from __future__ import annotations

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    MIXED,
    NEUTRAL,
    SIDEWAYS,
    DataQuality,
    Evidence,
    Finding,
)
from data.models import MarketContext

_MIN_INDICES = 1


def overall_direction(context: MarketContext) -> str:
    """
    Combine index trends into one word.

    Both benchmarks must agree before claiming a direction. NIFTY up and SENSEX
    down is a genuinely unresolved market, and calling that "bullish" because
    one index rose would be picking the convenient half of the evidence.
    """
    if context is None or not context.indices:
        return INSUFFICIENT_DATA

    trends = [s.trend for s in context.indices.values() if s.trend and s.trend != INSUFFICIENT_DATA]
    if not trends:
        return INSUFFICIENT_DATA

    bullish = sum(1 for t in trends if t == BULLISH)
    bearish = sum(1 for t in trends if t == BEARISH)

    if bullish and not bearish:
        return BULLISH
    if bearish and not bullish:
        return BEARISH
    if bullish and bearish:
        return MIXED
    return SIDEWAYS


def align_with_market(stock_trend: str | None, market_trend: str) -> str:
    """
    Is the stock's trend helped or hindered by the market?

    Returns "aligned", "against", "neutral" or INSUFFICIENT_DATA.

    Worth being clear about what this is NOT: alignment is not permission. A
    stock trending up in a rising market is the easier case, not a better one -
    the market has already priced most of it, which is one reason such setups
    underperform. This reports direction of support, not expected return.
    """
    if not stock_trend:
        return INSUFFICIENT_DATA
    if market_trend == INSUFFICIENT_DATA:
        return INSUFFICIENT_DATA
    if stock_trend not in (BULLISH, BEARISH):
        # The stock's own trend is unresolved. The context IS available, so
        # this is not a data gap - it is a genuinely mixed stock against a
        # known market, which is "neutral", not "insufficient data".
        return "neutral"
    if market_trend in (MIXED, SIDEWAYS):
        return "neutral"
    return "aligned" if stock_trend == market_trend else "against"


def analyze(
    context: MarketContext | None,
    stock_trend: str | None = None,
) -> Evidence:
    """
    Market context reading, optionally combined with a stock trend.

    Args:
        context:     a MarketContext from any provider. None is acceptable and
                     yields INSUFFICIENT_DATA rather than an error.
        stock_trend: the stock's own direction, if already computed.
    """
    result = Evidence(module="market_context")

    if context is None or not context.indices:
        result.verdict = INSUFFICIENT_DATA
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            "No market index data available. Treat any stock signal as unconfirmed by "
            "broader context - this is NOT the same as a neutral market."
        )
        result.data = {"indices": {}}
        result.quality = DataQuality(bars=0, usable_bars=0, required_bars=_MIN_INDICES,
                                     interval="1d", source=context.source if context else None)
        return result

    readable = [s for s in context.indices.values() if s.trend and s.trend != INSUFFICIENT_DATA]
    direction = overall_direction(context)

    result.quality = DataQuality(
        bars=len(context.indices),
        usable_bars=len(readable),
        required_bars=_MIN_INDICES,
        interval="1d",
        source=context.source,
        notes=list(context.notes),
    )
    result.data = {
        "direction": direction,
        "as_of": context.as_of,
        "indices": {
            alias: {
                "name": snapshot.name,
                "last": snapshot.last,
                "change_pct": snapshot.change_pct,
                "trend": snapshot.trend,
                "as_of": snapshot.as_of,
            }
            for alias, snapshot in context.indices.items()
        },
        "breadth": None,
        "breadth_note": "Advance/decline and sector breadth are not available from free sources.",
    }

    for alias, snapshot in context.indices.items():
        change = f"{snapshot.change_pct:+.2f}%" if snapshot.change_pct is not None else "n/a"
        result.add(Finding(
            label=snapshot.name,
            state=snapshot.trend or INSUFFICIENT_DATA,
            detail=f"{snapshot.last:,.2f} ({change})" if snapshot.last else "",
            weight=0.4,
            supports=snapshot.trend if snapshot.trend in (BULLISH, BEARISH) else None,
            confidence=0.6,
            caveat="A benchmark trend, not a forecast.",
        ))

    alignment = align_with_market(stock_trend, direction)
    result.data["alignment_with_stock"] = alignment
    if stock_trend:
        result.add(Finding(
            label="Stock vs market", state=alignment,
            weight=0.35, supports=None, confidence=0.55,
            caveat="Alignment describes support, not expected return. An aligned stock is "
                   "often one whose good news is already priced in.",
        ))

    # Provider notes are shown, never swallowed.
    result.warnings.extend(context.notes)

    # Say what is missing. Breadth, advance/decline and sector rotation are not
    # available from free sources, and a context that silently omits them looks
    # more complete than it is.
    result.warnings.append(
        "Breadth, advance/decline counts and sector rotation are not available from this "
        "source. Index trend alone is a narrow view of market health."
    )

    if direction == MIXED:
        result.warnings.append(
            "Indices disagree. This is a genuinely unresolved market - stock-specific setups "
            "carry more risk than usual because there is no broad tailwind to lean on."
        )
    if direction in (BULLISH, BEARISH) and alignment == "against":
        result.warnings.append(
            f"The stock trend is {stock_trend} while the market is {direction}. "
            "Counter-trend moves need a clear reason and tighter risk limits."
        )

    result.verdict = direction
    result.summary = (
        f"Market {direction}."
        if direction != INSUFFICIENT_DATA
        else INSUFFICIENT_DATA
    )
    if alignment and alignment != INSUFFICIENT_DATA:
        result.summary += f" Stock is {alignment} the market."
    return result