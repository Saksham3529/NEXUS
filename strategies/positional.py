"""
POSITIONAL STRATEGY
===================
Weeks to months, in a confirmed uptrend, near the lows of a normal pullback.

INTENDED DATA
-------------
Daily bars, two years or more. A positional claim made on six months of data is
not a positional claim.

THE LOGIC
---------
Long in an established uptrend (price above both moving averages, fast above
slow) when the stock is between 8% and 22% below its one-year high. That band is
deliberately not "as close to the high as possible": a stock at its highs is
extended, and buying extended is how a positional position starts 30% underwater.

Exit when the trend structure breaks - price closes under the 50-day average
while the 50-day is under the 200-day.

WHY NO FUNDAMENTALS IN THE SIGNAL
--------------------------------
A strategy's signal must be computable from the frame it is handed, bar by bar,
or the backtest is meaningless. Fundamentals arrive once for a symbol, not once
per historical bar, so folding them into `generate_signals` would mean either
using future information - which the engine correctly forbids - or smuggling
today's fundamentals into a two-year-old decision.

Fundamentals therefore belong to the horizon as CONTEXT, reported alongside this
signal, never inside it. This split is a feature of the backtest engine and
should be preserved.
"""

from __future__ import annotations

import pandas as pd

from engine import indicators
from engine.strategy import Strategy, register

WARMUP = 60

_FAST = 50
_SLOW = 200
_HIGH_WINDOW = 252          # ~1 year of trading days
_DRAWDOWN_MIN = 0.08        # at least 8% off the high
_DRAWDOWN_MAX = 0.22        # but not more than 22% - that is broken, not extended


@register
class PositionalTrend(Strategy):
    """Long-term uptrend, entered on a moderate pullback from the one-year high."""

    name = "positional_trend"
    description = (
        "Multi-week uptrend entered 8-22% below the one-year high, exited when "
        "trend structure breaks. Requires daily bars."
    )
    warmup = WARMUP

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        close = out["close"]

        out["sma_fast"] = indicators.sma(close, _FAST)
        out["sma_slow"] = indicators.sma(close, _SLOW)
        # shift(1) so the high at bar t does not include bar t's own close.
        # Using an unshifted rolling high makes "below the high" trivially true
        # on any bar that set a new high, which is precisely when we do NOT want
        # to buy.
        out["high_1y"] = close.rolling(_HIGH_WINDOW, min_periods=_HIGH_WINDOW).max().shift(1)
        out["drawdown"] = (close - out["high_1y"]) / out["high_1y"]
        return out

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        if df is None or df.empty:
            return pd.Series(dtype=float)

        close = df["close"]
        uptrend = (df["sma_fast"] > df["sma_slow"]) & (close > df["sma_slow"])
        pullback = (df["drawdown"] <= -_DRAWDOWN_MIN) & (df["drawdown"] >= -_DRAWDOWN_MAX)

        return (uptrend & pullback).astype(float)