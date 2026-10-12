"""
JOBBING STRATEGY
================
Intraday momentum within and across a single session.

INTENDED DATA
-------------
5-minute bars. Free sources give roughly 60 days of these, so a backtest here
covers weeks, not years - and `BacktestResult.verdict()` will flag the small
sample for exactly that reason. That flag is correct and should not be
suppressed.

THE LOGIC, AND ITS LIMITS
-------------------------
Long when three things agree: recent bars are rising, price is above VWAP, and
volume is above its own recent average. Exit when momentum turns.

Why all three rather than one:
  * momentum alone fires on every small bounce,
  * VWAP alone says a stock is "cheap today" whether or not it is going anywhere,
  * volume alone is directionless.

Requiring agreement is what makes it selective. It will still produce losing
trades, and on a 60-day sample it is impossible to distinguish skill from luck -
which is why the verdict text says so rather than reporting a win rate as though
it meant something.

HONEST LIMITS, STATED UP FRONT
------------------------------
No order book, no tick data, no bid/ask spread. A strategy backtested on bars
cannot know whether it could actually have been filled at the signal price. On
5-minute bars with Indian transaction costs, that assumption is doing real work.
"""

from __future__ import annotations

import pandas as pd

from engine import indicators
from engine.strategy import Strategy, register

# Long enough for VWAP and a short momentum average to be meaningful.
WARMUP = 30

_MOMENTUM_WINDOW = 5      # bars in the lookback for direction
_VOLUME_WINDOW = 20       # bars for the volume average
_MIN_VOLUME_RATIO = 1.1   # volume must exceed its average by this much


@register
class JobbingMomentum(Strategy):
    """Short-term momentum, confirmed by VWAP and volume."""

    name = "jobbing_momentum"
    description = (
        "Intraday momentum above VWAP with volume expansion. Requires 5-minute bars."
    )
    warmup = WARMUP

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """Attach the indicators this strategy needs. Never mutates the input."""
        out = df.copy()
        close = out["close"]

        out["mom"] = close.diff(_MOMENTUM_WINDOW)
        out["vwap"] = indicators.vwap(
            out["high"], out["low"], close, out["volume"], session_reset=True
        )
        out["vol_ma"] = out["volume"].rolling(_VOLUME_WINDOW, min_periods=_VOLUME_WINDOW).mean()
        return out

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        """
        +1 long, 0 flat.

        Only the current bar and earlier are read, which is what makes it safe
        for the engine to fill on the next bar's open.
        """
        if df is None or df.empty:
            return pd.Series(dtype=float)

        rising = df["mom"] > 0
        above_vwap = df["close"] > df["vwap"]
        volume_ok = df["volume"] > df["vol_ma"] * _MIN_VOLUME_RATIO

        long_signal = rising & above_vwap & volume_ok

        # Exit when momentum turns: long_signal goes False and the engine
        # closes the position. Profit-taking is deliberately left alone - an
        # exit rule invented here that has never been backtested is worse than
        # the simple version.
        return long_signal.astype(float)