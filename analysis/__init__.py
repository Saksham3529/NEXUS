"""
ANALYSIS ENGINE
===============
Independent modules that read market data and produce evidence.

DEPENDENCY DIRECTION - THIS IS THE WHOLE DESIGN
------------------------------------------------
    data/  ->  analysis/  ->  (Phase 3 strategies, Phase 4 web)

`analysis` imports `data` and `engine`. It does NOT import any other analysis
module for its core logic, and it must never import a concrete data provider.
That is what allows Phase 3 to run a different subset per horizon:

    Intraday / Jobbing   technical + volume + candlestick + levels + risk + context
    Swing / Positional   technical + trend + volume + levels + risk + context
    Long-term            fundamentals + trend + risk + context

A module asked for a question it cannot answer returns INSUFFICIENT_DATA with a
reason. It never degrades quietly and it never invents a number.

The modules, and what each is for:

    base.py              shared vocabulary: Evidence, Finding, DataQuality,
                         and the INSUFFICIENT_DATA contract
    technical.py         indicator readings and their plain-language meaning
    trend.py             direction, strength and market structure
    candles.py           candlestick patterns, graded against context
    volume.py            relative volume, OBV trend, liquidity
    support_resistance.py  levels price has reacted at before
    risk.py              volatility, drawdown, gaps, liquidity, data limits
    market_context.py    whether the market is a tailwind or a headwind
    fundamentals.py      growth, margins, returns, leverage, valuation
    report.py            assembles the above into structured output

WHAT IS DELIBERATELY NOT HERE YET
----------------------------------
Trade setups (entry, stop, targets), backtest integration and horizon
selection. Those are Phases 3 and 7. Nothing in this package assumes a
particular strategy, so adding them will not require touching these modules.
"""

from analysis.base import (
    INSUFFICIENT_DATA,
    DataQuality,
    Evidence,
    Finding,
)

__all__ = [
    "INSUFFICIENT_DATA",
    "DataQuality",
    "Evidence",
    "Finding",
    "candles",
    "fundamentals",
    "market_context",
    "report",
    "risk",
    "support_resistance",
    "technical",
    "trend",
    "volume",
]

# Submodules are imported lazily by consumers (`from analysis import technical`)
# rather than here. Importing all of them eagerly would pull pandas and the
# data layer into any process that only wanted INSUFFICIENT_DATA.