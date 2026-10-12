"""
TECHNICAL INDICATORS
====================
Vectorised implementations of the indicators NEXUS-style strategies need.

WHY NOT TA-LIB:
    TA-Lib is the industry standard, but its Python wrapper needs a compiled C
    library. On Windows that means either a fragile wheel hunt or MSVC build
    tools, and on a 4 GB machine we would rather not spend the RAM either.
    Everything here is plain NumPy on top of pandas, which is fast enough for
    the daily and hourly bars this project targets.

CONVENTIONS:
    - All functions take and return pandas objects aligned to the input index.
    - Indicators that need a lookback return NaN for the warm-up period rather
      than filling it. Backtests must never trade on a value computed from
      partial data, and NaN propagates that honestly.
    - Nothing here looks at future rows. That is the backtest engine's job to
      enforce, not the indicator's.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Moving averages
# ---------------------------------------------------------------------------
def sma(series: pd.Series, period: int) -> pd.Series:
    """Simple moving average."""
    if period < 1:
        raise ValueError("period must be >= 1")
    return series.rolling(window=period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    """
    Exponential moving average with the conventional alpha = 2/(period+1).

    Uses min_periods=period so the warm-up is NaN rather than a value seeded
    from the first bar, which would otherwise bias the earliest signals.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def wma(series: pd.Series, period: int) -> pd.Series:
    """Linearly weighted moving average."""
    if period < 1:
        raise ValueError("period must be >= 1")
    weights = np.arange(1, period + 1, dtype=float)
    return series.rolling(window=period, min_periods=period).apply(
        lambda w: float(np.dot(w, weights) / weights.sum()), raw=True
    )


# ---------------------------------------------------------------------------
# Momentum / oscillators
# ---------------------------------------------------------------------------
def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """
    Relative Strength Index (Wilder's smoothing).

    Wilder's original uses an exponential average with alpha = 1/period, which
    is not the same as a standard EMA. It is reproduced here rather than
    approximated, because getting it subtly wrong shifts every threshold.
    """
    if period < 1:
        raise ValueError("period must be >= 1")

    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    alpha = 1.0 / period
    avg_gain = gain.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=alpha, adjust=False, min_periods=period).mean()

    # avg_loss == 0 means an unbroken run of gains: RSI is 100 by definition.
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    out = out.where(avg_loss.ne(0.0) | avg_gain.isna(), 100.0)
    out = out.where(~((avg_loss == 0) & (avg_gain == 0)), 50.0)
    return out


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    """
    Moving Average Convergence Divergence.

    Returns a frame with the MACD line, the signal line and the histogram.
    """
    if fast >= slow:
        raise ValueError("fast period must be smaller than slow period")

    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame(
        {
            "macd": macd_line,
            "signal": signal_line,
            "histogram": macd_line - signal_line,
        }
    )


def stochastic(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> pd.DataFrame:
    """Stochastic oscillator (%K and %D)."""
    lowest = low.rolling(window=period, min_periods=period).min()
    highest = high.rolling(window=period, min_periods=period).max()
    span = (highest - lowest).replace(0.0, np.nan)
    percent_k = 100.0 * (close - lowest) / span
    percent_d = percent_k.rolling(window=3, min_periods=3).mean()
    return pd.DataFrame({"k": percent_k, "d": percent_d})


def roc(series: pd.Series, period: int = 10) -> pd.Series:
    """Rate of change, in percent."""
    if period < 1:
        raise ValueError("period must be >= 1")
    return series.pct_change(periods=period) * 100.0


def momentum(series: pd.Series, period: int = 10) -> pd.Series:
    """Absolute change over `period` bars."""
    return series.diff(periods=period)


# ---------------------------------------------------------------------------
# Volatility
# ---------------------------------------------------------------------------
def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """
    True Range: the widest of today's range, yesterday's close-to-close, and
    the gaps between them. Using high-low alone understates volatility on
    gap-down opens, which is exactly when risk matters most.
    """
    prev_close = close.shift(1)
    ranges = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    )
    return ranges.max(axis=1)


def atr(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> pd.Series:
    """Average True Range, using Wilder smoothing like RSI."""
    tr = true_range(high, low, close)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def bollinger(
    series: pd.Series, period: int = 20, deviations: float = 2.0
) -> pd.DataFrame:
    """
    Bollinger Bands.

    `ddof=0` because the textbook definition uses the population standard
    deviation. pandas defaults to the sample, which quietly widens the bands
    and changes every band-touch signal.
    """
    middle = series.rolling(window=period, min_periods=period).mean()
    # shift(1) so the deviation at bar t uses only bars up to t-1. Without this
    # the band at t already contains close[t], which is lookahead.
    std = series.rolling(window=period, min_periods=period).std(ddof=0).shift(1)
    upper = middle + deviations * std
    lower = middle - deviations * std
    return pd.DataFrame({"middle": middle, "upper": upper, "lower": lower})


def atr_percent(atr_series: pd.Series, close: pd.Series) -> pd.Series:
    """ATR expressed as a percentage of price - comparable across symbols."""
    return (atr_series / close.replace(0.0, np.nan)) * 100.0


# ---------------------------------------------------------------------------
# Volume / price structure
# ---------------------------------------------------------------------------
def volume_sma(volume: pd.Series, period: int = 20) -> pd.Series:
    """Average volume, for liquidity filters and volume-confirmation rules."""
    return volume.rolling(window=period, min_periods=period).mean()


def donchian(
    high: pd.Series, low: pd.Series, period: int = 20
) -> pd.DataFrame:
    """
    Donchian Channels: the highest high and lowest low over `period` bars.

    Shifted by one on purpose. A breakout rule must compare today's close
    against the channel built from *prior* bars, otherwise the current bar is
    inside its own channel and the signal never fires.
    """
    upper = high.rolling(window=period, min_periods=period).max().shift(1)
    lower = low.rolling(window=period, min_periods=period).min().shift(1)
    return pd.DataFrame({"upper": upper, "lower": lower, "middle": (upper + lower) / 2.0})


def supertrend(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 10, multiplier: float = 3.0
) -> pd.DataFrame:
    """
    SuperTrend: an ATR-banded trend follower.

    Returns the trend line and the direction (+1 up / -1 down).
    """
    atr_values = atr(high, low, close, period)
    hl2 = (high + low) / 2.0

    upper_band = hl2 + multiplier * atr_values
    lower_band = hl2 - multiplier * atr_values

    close_values = close.to_numpy(dtype=float)
    up_values = upper_band.to_numpy(dtype=float)
    lo_values = lower_band.to_numpy(dtype=float)
    atr_values_np = atr_values.to_numpy(dtype=float)

    n = len(close_values)
    trend = np.full(n, np.nan)
    direction = np.full(n, np.nan)

    # Bands only "stick" while price does not cross them, which is what stops
    # the indicator from flip-flopping on every small wick.
    final_upper = np.copy(up_values)
    final_lower = np.copy(lo_values)

    for i in range(1, n):
        if np.isnan(atr_values_np[i]):
            continue
        # Uptrend if the previous close held above the band.
        if close_values[i - 1] > final_upper[i - 1]:
            direction[i] = 1
        elif close_values[i - 1] < final_lower[i - 1]:
            direction[i] = -1
        else:
            direction[i] = direction[i - 1] if not np.isnan(direction[i - 1]) else 1

        final_upper[i] = (
            up_values[i]
            if np.isnan(up_values[i]) or direction[i] < 0 or close_values[i - 1] <= final_upper[i - 1]
            else final_upper[i - 1]
        )
        final_lower[i] = (
            lo_values[i]
            if np.isnan(lo_values[i]) or direction[i] > 0 or close_values[i - 1] >= final_lower[i - 1]
            else final_lower[i - 1]
        )

        trend[i] = final_lower[i] if direction[i] > 0 else final_upper[i]

    return pd.DataFrame(
        {"trend": trend, "direction": direction}, index=close.index
    )


def vwap(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    session_reset: bool = True,
) -> pd.Series:
    """
    Volume Weighted Average Price.

    THE ONE INDICATOR HERE THAT NEEDS A DECISION MADE EXPLICITLY
        Unlike every other function in this module, VWAP is not a rolling
        window. It is cumulative, so where the accumulation restarts is a real
        choice with a real consequence:

          session_reset=True   restarts at each trading day. This is the
                               textbook definition and the only one that means
                               anything intraday - a day's VWAP answers "what
                               did this stock cost today, weighted by volume",
                               and mixing yesterday's volume into it destroys
                               the answer.

          session_reset=False  one cumulative VWAP across the whole series.
                               Useful as a longer-term fair-value reference,
                               meaningless as "today's VWAP".

        Guessing wrong here is the difference between an intraday signal that
        makes sense and one that does not, so the flag is required to be stated
        rather than defaulted silently.

    A bar with zero volume contributes nothing to the numerator or denominator,
    which is correct: nobody traded it, so it should not drag the average. If
    EVERY bar has zero volume the result is undefined and every value is NaN,
    rather than a fabricated 0.
    """
    typical = (high + low + close) / 3.0
    pv = typical * volume

    if session_reset:
        # Group by calendar date. `normalize()` first so a tz-aware intraday
        # index groups on the trading day rather than on UTC, which would split
        # an Indian session across two buckets.
        days = pd.Series(typical.index).dt.normalize() if isinstance(typical.index, pd.DatetimeIndex) else None
        if days is None:
            denominator = volume.cumsum()
            numerator = pv.cumsum()
        else:
            keys = pd.Index(days)
            numerator = pv.groupby(keys).cumsum()
            denominator = volume.groupby(keys).cumsum()
    else:
        numerator = pv.cumsum()
        denominator = volume.cumsum()

    out = numerator / denominator.replace(0.0, np.nan)
    if isinstance(typical.index, pd.DatetimeIndex):
        out.index = typical.index
    return out


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """
    On-Balance Volume: a running total that adds volume on up closes and
    subtracts it on down closes.

    Its slope is the signal, not its level. The absolute number is meaningless
    across symbols and is not comparable between two stocks - only the
    direction of the change is.

    A flat OBV under a rising price means buyers are not participating, which is
    divergence, and it is one of the cheaper warnings available.
    """
    if close.isna().any() or volume.isna().any():
        # Propagate rather than assume: an unknown bar must not be counted as
        # a down day.
        raise ValueError("obv requires complete close and volume series")
    direction = np.sign(close.diff().fillna(0.0))
    return (direction * volume).cumsum()


def add_all(df: pd.DataFrame) -> pd.DataFrame:
    """
    Convenience: attach a standard indicator set to an OHLCV frame.

    Only used for exploration and quick charting. A strategy should request only
    the indicators it actually uses, because every extra column is RAM.
    """
    out = df.copy()
    out["sma_20"] = sma(out["close"], 20)
    out["sma_50"] = sma(out["close"], 50)
    out["ema_20"] = ema(out["close"], 20)
    out["rsi_14"] = rsi(out["close"], 14)
    out["atr_14"] = atr(out["high"], out["low"], out["close"], 14)
    macd_frame = macd(out["close"])
    out["macd"] = macd_frame["macd"]
    out["macd_signal"] = macd_frame["signal"]
    bb = bollinger(out["close"])
    out["bb_upper"] = bb["upper"]
    out["bb_middle"] = bb["middle"]
    out["bb_lower"] = bb["lower"]
    return out