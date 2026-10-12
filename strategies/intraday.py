"""
INTRADAY STRATEGY
=================
Directional bias within the session, measured against VWAP and the opening range.

INTENDED DATA
-------------
15-minute bars. As with jobbing, free sources cap history at about 60 days, so
a backtest covers weeks.

THE LOGIC
---------
Long when price holds above both VWAP and a rising short EMA, and the opening
range has not been broken to the downside. Exit when price falls back below
VWAP.

Why the opening range is in here: it is the one intraday reference that
survives being drawn on a chart, and it keeps the strategy out of the middle of
a session where there is no structure to lean on. Its honest weakness is that
roughly half of all opening-range breaks fail, which is why it is used as a
filter against entering rather than as the trigger itself.

WHAT THIS STRATEGY CANNOT SEE
-----------------------------
It has no knowledge of the session's open price relative to the previous close,
so it cannot distinguish a strong gap-up continuation from an intraday bounce.
No live quote, no order book, no slippage model beyond the engine's flat rate.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine import indicators
from engine.strategy import Strategy, register

# Needs VWAP (per session), an EMA and the opening range of a prior session.
WARMUP = 25

_EMA_WINDOW = 9
_TREND_WINDOW = 5


@register
class IntradayTrend(Strategy):
    """Above VWAP with a rising EMA, in a session not broken to the downside."""

    name = "intraday_trend"
    description = (
        "Intraday direction: price above VWAP with a rising EMA and no downside "
        "break of the opening range. Requires 15-minute bars."
    )
    warmup = WARMUP

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        close = out["close"]

        out["ema"] = indicators.ema(close, _EMA_WINDOW)
        out["vwap"] = indicators.vwap(
            out["high"], out["low"], close, out["volume"], session_reset=True
        )
        # Slope of the EMA, used to require a RISING average rather than merely
        # a positive one. A flat EMA above price is not an uptrend.
        out["ema_slope"] = out["ema"].diff(_TREND_WINDOW)

        # Opening range of the previous complete session, carried forward across
        # the whole current session. Forward-filling within a session only -
        # never across days - so a two-day-old range can never be mistaken for
        # today's.
        out["or_high"] = self._session_opening_range(out, "high")
        out["or_low"] = self._session_opening_range(out, "low")
        return out

    @staticmethod
    def _session_opening_range(df: pd.DataFrame, column: str, bars: int = 4) -> pd.Series:
        """
        First-hour high (or low) of each session, forward-filled within that day.

        Deliberately NOT carried across sessions. A stale opening range from
        yesterday would be a real level the market no longer respects, and a
        filter built on it would be filtering on fiction.
        """
        if not isinstance(df.index, pd.DatetimeIndex):
            return pd.Series(np.nan, index=df.index)

        dates = pd.Series(df.index.date, index=df.index)
        first_bars = df.groupby(dates).head(bars)
        per_day = first_bars.groupby(dates)[column].max()
        mapped = dates.map(per_day)
        # Where no range exists for the day (a partial first session), NaN.
        return mapped.astype(float)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        if df is None or df.empty:
            return pd.Series(dtype=float)

        above_vwap = df["close"] > df["vwap"]
        rising_ema = df["ema_slope"] > 0
        not_broken_down = df["close"] >= df["or_low"]

        return (above_vwap & rising_ema & not_broken_down).astype(float)