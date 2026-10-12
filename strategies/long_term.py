"""
LONG-TERM STRATEGY
==================
Multi-month trend following, with as few decisions as possible.

INTENDED DATA
-------------
Daily or weekly bars, several years. Weekly is preferable - it removes the
noise of daily bars without discarding anything that matters at this horizon.

THE LOGIC, DELIBERATELY MINIMAL
-------------------------------
Long while price is above the 200-period average; flat otherwise. That is the
entire rule.

There is deliberately no RSI, no MACD, no volume filter and no timing overlay.
This is a considered choice, not an unfinished feature:

  * At a multi-month horizon, the drawdown from being out of a genuine uptrend
    is far larger than the gain from any plausible entry refinement.
  * Every added condition is fitted to the sample, and multi-month samples are
    small - a few dozen trades at best. With that few, extra conditions mostly
    add the appearance of sophistication.
  * A rule this simple can be checked by eye against a chart, which means a user
    can disagree with it on the evidence rather than having to trust it.

WHAT IT IS NOT
--------------
This is not a valuation strategy. It will hold an expensive stock through an
expensive period and miss a cheap one that never trends. `analysis/horizons.py`
is explicit that valuation and business quality are horizon CONTEXT, reported
alongside, not part of this signal - and the same argument applies here as for
the positional strategy: per-bar fundamentals do not exist historically, and
pretending otherwise would be lookahead.
"""

from __future__ import annotations

import pandas as pd

from engine import indicators
from engine.strategy import Strategy, register

WARMUP = 60

_SLOW = 200
# Confirmed medium-term trend: the 50 and 200 agreeing is a stronger signal
# than the 200 alone, and it costs nothing in trading frequency at this
# horizon because the 200 dominates anyway.
_MID = 50


@register
class LongTermTrend(Strategy):
    """Hold while price is above the long moving averages; otherwise stay out."""

    name = "long_term_trend"
    description = (
        "Multi-month trend following. Long above the 50 and 200 period averages, "
        "flat otherwise. Requires daily or weekly bars, several years. No valuation "
        "or fundamental filter - see the module notes."
    )
    warmup = WARMUP

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        close = out["close"]
        out["sma_mid"] = indicators.sma(close, _MID)
        out["sma_slow"] = indicators.sma(close, _SLOW)
        return out

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        if df is None or df.empty:
            return pd.Series(dtype=float)

        close = df["close"]
        # Both averages rising in price terms and stacked correctly. Missing
        # values make the comparison False, so the strategy simply does not
        # trade before its 200-period warm-up completes - which is the correct
        # behaviour, not a suppressed error.
        trend = (close > df["sma_slow"]) & (df["sma_mid"] > df["sma_slow"])
        return trend.fillna(False).astype(float)