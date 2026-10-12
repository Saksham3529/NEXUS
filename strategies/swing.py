"""
SWING STRATEGY
==============
Multi-day trend, entering on pullbacks rather than breakouts.

INTENDED DATA
-------------
Daily bars, at least a year.

THE LOGIC
---------
The trend has to be there first: SMA50 above SMA200. The entry is then a
PULLBACK - price dips toward the 50-day average while RSI recovers from
oversold - rather than buying an extended move. Exit when the trend structure
breaks.

Why pullbacks rather than breakouts: a breakout entry pays a higher price for
the same position and has to be right immediately. A pullback entry into an
existing trend gives a defined invalidation point (the 50-day average) and a
better entry price, at the cost of sometimes missing the first leg. That
trade-off is a judgement, and it is the reason this is a strategy to test
rather than a rule to believe.

HONEST LIMITS
-------------
Fundamentals are deliberately NOT part of this signal. They change too slowly
to time a swing entry, and mixing them in would make it impossible to tell
whether the backtest result came from the price logic or from a fundamental
filter that happened to suit the sample period. Fundamentals appear as
*context* at the horizon layer instead.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine import indicators
from engine.strategy import Strategy, register

# SMA200 plus the EMA and RSI windows.
WARMUP = 60

_FAST = 50
_SLOW = 200
_RSI = 14
_RSI_OVERSOLD = 40     # recovering, not deeply oversold - see note below
_PULLBACK_TOLERANCE = 0.03   # within 3% of the 50-day average counts as a pullback


@register
class SwingPullback(Strategy):
    """Enter a daily uptrend on a pullback toward the 50-day average."""

    name = "swing_pullback"
    description = (
        "Daily uptrend (SMA50 above SMA200), entered when price pulls back toward "
        "the 50-day average with RSI recovering. Requires daily bars."
    )
    warmup = WARMUP

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        close = out["close"]

        out["sma_fast"] = indicators.sma(close, _FAST)
        out["sma_slow"] = indicators.sma(close, _SLOW)
        out["rsi"] = indicators.rsi(close, _RSI)
        # RSI one bar ago, so "recovering" means rising rather than merely low.
        # Without this the strategy buys every bar of a decline that happens to
        # sit below 40, which is most of them.
        out["rsi_prev"] = out["rsi"].shift(1)
        return out

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        if df is None or df.empty:
            return pd.Series(dtype=float)

        close = df["close"]
        uptrend = df["sma_fast"] > df["sma_slow"]
        above_slow = close > df["sma_slow"]

        # Price within a small band ABOVE the 50-day average. Not below it -
        # a close under the fast average is a trend break, not a pullback.
        distance = (close - df["sma_fast"]) / df["sma_fast"]
        near_fast = (distance >= -_PULLBACK_TOLERANCE) & (distance <= _PULLBACK_TOLERANCE * 2)

        recovering = (df["rsi"] >= _RSI_OVERSOLD) & (df["rsi"] > df["rsi_prev"])

        return (uptrend & above_slow & near_fast & recovering).astype(float)