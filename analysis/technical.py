"""
TECHNICAL ANALYSIS
==================
Indicator readings and their plain-language interpretation.

REUSES engine.indicators - DOES NOT REIMPLEMENT IT
---------------------------------------------------
Every calculation here is delegated to `engine/indicators.py`, which is already
written, already tested and already correct. Reimplementing SMA, RSI or MACD in
a second place is how two subtly different definitions of the same indicator end
up disagreeing, and nobody notices until a signal quietly stops working.

This module's entire job is to answer two questions the raw indicators do not:
  1. What does this number MEAN right now?
  2. How much data was there, and is that enough to answer at all?

THE WARM-UP RULE
----------------
An indicator is undefined until its window fills. `last_valid()` is used
throughout rather than `.iloc[-1]`, so a value that does not exist yet reports
as absent rather than surfacing as a literal "nan" in the interface. That
distinction is the whole point of the module.
"""

from __future__ import annotations

import pandas as pd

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
    last_valid,
    require_columns,
    safe_float,
    usable_bars,
)
from engine import indicators

# Longest lookback any reading below uses, for the long moving average.
_LONGEST_WARMUP = 200

# What this module actually needs for its CORE output: RSI 14, MACD 26 with a
# 9-period signal, Bollinger 20, ATR 14. Around 35 bars covers all of them.
#
# This is deliberately NOT `_LONGEST_WARMUP`. Counting usable bars against the
# 200-day average means a 251-bar series reports only 51 usable bars - fewer
# than its own 60-bar requirement - so the module declares itself INSUFFICIENT
# DATA while simultaneously printing RSI, MACD and Bollinger values one line
# later. The long average is an optional extra, not a prerequisite, and
# conflating the two produces a self-contradicting report.
_CORE_WARMUP = 35

# A shorter series is still analysable, just less so. Reported honestly rather
# than refused outright.
_MINIMUM_BARS = 60


# ---------------------------------------------------------------------------
# Interpretations
# ---------------------------------------------------------------------------
def rsi_state(value: float | None) -> str:
    """
    Plain-language RSI reading.

    70/30 are the conventional thresholds and are used as-is. The wording
    deliberately says "overbought", not "sell" - an RSI of 75 in a strong
    uptrend can stay there for months, and a reading that tells someone to sell
    is making a prediction the number cannot support.
    """
    if value is None:
        return INSUFFICIENT_DATA
    if value >= 70:
        return "overbought"
    if value <= 30:
        return "oversold"
    if value >= 60:
        return "strong"
    if value <= 40:
        return "weak"
    return "neutral"


def macd_state(macd: float | None, signal: float | None, histogram: float | None) -> str:
    """MACD relationship to its signal line."""
    if macd is None or signal is None:
        return INSUFFICIENT_DATA
    if histogram is None:
        histogram = macd - signal
    if histogram > 0:
        return "above signal" if macd > 0 else "above signal, below zero"
    return "below signal" if macd < 0 else "below signal, above zero"


def macd_direction(macd: float | None, signal: float | None, histogram: float | None) -> str:
    """Directional bias of MACD, used as evidence."""
    if macd is None or signal is None:
        return INSUFFICIENT_DATA
    if histogram is None:
        histogram = macd - signal
    if histogram > 0:
        return BULLISH
    if histogram < 0:
        return BEARISH
    return NEUTRAL


def ma_alignment(price: float | None, fast: float | None, slow: float | None) -> str:
    """
    Price against a fast and a slow moving average.

    Alignment matters more than either level on its own: price above both in
    the right order (fast above slow) is a trend; price above one and below the
    other is a crossover in progress, which is a different and much weaker
    statement.
    """
    if price is None or fast is None or slow is None:
        return INSUFFICIENT_DATA
    if fast > slow:
        return "bullish stack" if price > fast else "bearish stack"
    return "recovery attempt" if price > fast else "bearish"


def bollinger_position(price: float | None, upper: float | None, lower: float | None) -> str:
    """
    Where price sits inside the Bollinger channel.

    "outside the band" is a volatility observation, not a reversal call. Price
    can ride an upper band for a long time in a genuine uptrend.
    """
    if price is None or upper is None or lower is None:
        return INSUFFICIENT_DATA
    if price > upper:
        return "above upper band"
    if price < lower:
        return "below lower band"
    middle = (upper + lower) / 2.0
    if price > middle:
        return "upper half"
    if price < middle:
        return "lower half"
    return "at the middle band"


def opening_range(df: pd.DataFrame, bars: int = 4) -> dict | None:
    """
    The Opening Range: the high and low of the first part of the session.

    Defaults to 4 fifteen-minute bars, i.e. the first hour of a 09:15-15:30
    Indian session (09:15-10:15).

    WHAT IT IS FOR
    ---------------
    The first hour tends to set a range that the rest of the day respects. Price
    above the opening high is one of the more durable intraday continuation
    signals there is; price back inside the opening range after breaking out is
    a common failure mode called a "failed breakout".

    HONEST LIMITS, STATED BECAUSE THEY MATTER
    ------------------------------------------
      * A break of the opening range is a CONTEXT, not a prediction. Roughly
        half of all opening-range breaks fail, which is why this is reported as
        a position rather than a signal.
      * This works on INTRADAY bars only. On daily bars every bar is its own
        session and the "range" is the whole day's range, which says nothing.
      * It is computed on the most recent complete session in the frame. The
        current, still-forming session is deliberately excluded, because its
        range keeps changing and a range that moves is not a level.
      * Free sources do not publish a session calendar, so the first bar of the
        day is identified by date change rather than by a known open time.

    Returns:
        {"high", "low", "width_pct", "bars", "date", "position"} or None when
        the frame cannot support it.
    """
    if df is None or not {"high", "low", "open", "close"} <= set(df.columns):
        return None
    if not isinstance(df.index, pd.DatetimeIndex) or len(df) < bars + 2:
        return None
    if is_daily_interval(df):
        return None

    # Walk back to the start of the most recent COMPLETE session.
    last_date = df.index[-1].date()
    dates = pd.Series(df.index.date, index=df.index)
    in_last = dates == last_date
    if int(in_last.sum()) < bars + 1:
        return None                      # only a partial session present
    complete_date = dates[~in_last].iloc[-1] if (~in_last).any() else None
    if complete_date is None:
        return None

    session = df[dates == complete_date].head(bars)
    if len(session) < bars:
        return None

    high = float(session["high"].max())
    low = float(session["low"].min())
    width_pct = ((high - low) / low * 100.0) if low else None

    # Where is the latest close relative to that range?
    last_close = safe_float(df["close"].iloc[-1])
    if last_close is None or high <= low:
        position = INSUFFICIENT_DATA
    elif last_close > high:
        position = "above the opening range"
    elif last_close < low:
        position = "below the opening range"
    else:
        position = "inside the opening range"

    return {
        "high": high,
        "low": low,
        "width_pct": width_pct,
        "bars": bars,
        "date": str(complete_date),
        "position": position,
        "last_close": last_close,
    }


def is_daily_interval(df: pd.DataFrame) -> bool:
    """
    Infer the bar size from the frame itself rather than trusting a label.

    A mislabelled interval is the usual cause of nonsense intraday readings, so
    this checks the actual spacing. Bars of a day or more apart are treated as
    daily regardless of what the caller said.
    """
    if df is None or not isinstance(df.index, pd.DatetimeIndex) or len(df) < 3:
        return True
    deltas = df.index.to_series().diff().dropna()
    if deltas.empty:
        return True
    return float(deltas.median().total_seconds()) >= 86_400


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def analyze(df: pd.DataFrame, interval: str = "1d", source: str | None = None) -> Evidence:
    """
    Full technical reading for one symbol.

    Args:
        df:       OHLCV frame, ascending by time.
        interval: bar size, for reporting only.
        source:   provider name, for provenance.

    Returns:
        An `Evidence`. `verdict` is INSUFFICIENT_DATA when the frame is too
        short to say anything defensible; `data` then explains why.
    """
    result = Evidence(module="technical")
    missing = require_columns(df)

    if missing:
        result.warnings.append(f"Frame is missing columns: {', '.join(missing)}.")
        result.quality = DataQuality(bars=0, usable_bars=0, required_bars=_MINIMUM_BARS,
                                     interval=interval, source=source)
        result.summary = INSUFFICIENT_DATA
        return result

    df = df.dropna(subset=["close"])
    usable = usable_bars(df, _CORE_WARMUP)
    quality = DataQuality(
        bars=len(df),
        usable_bars=usable,
        required_bars=_MINIMUM_BARS,
        interval=interval,
        source=source,
    )
    result.quality = quality

    if len(df) < _MINIMUM_BARS:
        quality.notes.append(
            f"Only {len(df)} bars available; at least {_MINIMUM_BARS} are needed for a "
            "defensible technical reading."
        )
        result.warnings.append(
            f"Technical analysis needs at least {_MINIMUM_BARS} bars; this series has {len(df)}. "
            "Indicators would be computed from too little history to be meaningful."
        )
        result.summary = INSUFFICIENT_DATA
        result.data = {"last_close": safe_float(df["close"].iloc[-1]) if len(df) else None}
        return result

    # --- Indicators, straight from the tested engine --------------------
    close = df["close"]
    rsi_14 = indicators.rsi(close, 14)
    macd_frame = indicators.macd(close)
    bands = indicators.bollinger(close, 20, 2.0)
    atr_14 = indicators.atr(df["high"], df["low"], close, 14)

    sma_20 = indicators.sma(close, 20)
    sma_50 = indicators.sma(close, 50)
    sma_200 = indicators.sma(close, 200)
    ema_20 = indicators.ema(close, 20)

    price = safe_float(close.iloc[-1])
    rsi_v = last_valid(rsi_14)
    macd_v = last_valid(macd_frame["macd"])
    signal_v = last_valid(macd_frame["signal"])
    hist_v = last_valid(macd_frame["histogram"])
    upper_v = last_valid(bands["upper"])
    lower_v = last_valid(bands["lower"])
    middle_v = last_valid(bands["middle"])
    atr_v = last_valid(atr_14)
    sma20_v = last_valid(sma_20)
    sma50_v = last_valid(sma_50)
    sma200_v = last_valid(sma_200)
    ema20_v = last_valid(ema_20)

    # VWAP is session-based, so it only means something intraday. Computing it
    # on daily bars would produce a number with no interpretation, which is
    # worse than not reporting one.
    intraday_frame = not is_daily_interval(df)
    vwap_v = None
    orb = None
    if intraday_frame:
        vwap_v = last_valid(
            indicators.vwap(df["high"], df["low"], close, df["volume"], session_reset=True)
        )
        orb = opening_range(df)

    atr_pct = None
    if atr_v is not None and price:
        atr_pct = atr_v / price * 100.0

    # --- Store the numbers ---------------------------------------------
    result.data = {
        "price": price,
        "sma_20": sma20_v, "sma_50": sma50_v, "sma_200": sma200_v, "ema_20": ema20_v,
        "rsi_14": rsi_v,
        "macd": macd_v, "macd_signal": signal_v, "macd_histogram": hist_v,
        "bb_upper": upper_v, "bb_middle": middle_v, "bb_lower": lower_v,
        "atr_14": atr_v, "atr_pct": atr_pct,
        "vwap": vwap_v,
        "bb_width_pct": _band_width(upper_v, lower_v, middle_v),
        "opening_range": orb,
    }

    if sma200_v is None and len(df) >= _MINIMUM_BARS:
        quality.notes.append("No 200-day average yet - long-term trend context is unavailable.")
    if vwap_v is None and intraday_frame:
        quality.notes.append("VWAP unavailable on this series.")
    if intraday_frame and orb is None:
        quality.notes.append(
            "No complete prior session in this frame, so no opening range could be measured."
        )

    # --- Findings -------------------------------------------------------
    result.add(Finding(
        label="RSI(14)", state=rsi_state(rsi_v),
        detail=f"RSI {rsi_v:.1f}" if rsi_v is not None else "",
        weight=0.35, supports=_rsi_bias(rsi_v), confidence=0.8,
        caveat="Overbought means extended, not 'sell'. It can persist through a strong trend.",
    ))
    result.add(Finding(
        label="MACD", state=macd_state(macd_v, signal_v, hist_v),
        detail=f"histogram {hist_v:.3f}" if hist_v is not None else "",
        weight=0.35, supports=macd_direction(macd_v, signal_v, hist_v), confidence=0.75,
        caveat="Lagging by construction; it confirms a move rather than forecasting one.",
    ))
    result.add(Finding(
        label="Moving averages", state=ma_alignment(price, sma20_v, sma50_v),
        detail=_ma_detail(price, sma20_v, sma50_v, sma200_v),
        weight=0.4, supports=_ma_bias(price, sma20_v, sma50_v), confidence=0.8,
    ))
    result.add(Finding(
        label="Bollinger", state=bollinger_position(price, upper_v, lower_v),
        weight=0.2, supports=None, confidence=0.6,
        caveat="A band touch measures volatility, not reversal.",
    ))
    result.add(Finding(
        label="ATR(14)", state=_volatility_state(atr_pct),
        detail=f"{atr_pct:.2f}% of price" if atr_pct is not None else "",
        weight=0.25, supports=None, confidence=0.7,
        caveat="Sets position sizing and stop distance. Not a direction signal.",
    ))
    if vwap_v is not None:
        side = "above" if price and price > vwap_v else "below"
        result.add(Finding(
            label="VWAP", state=f"price {side} VWAP",
            detail=f"VWAP {vwap_v:,.2f}",
            weight=0.3, supports=BULLISH if side == "above" else BEARISH, confidence=0.65,
            caveat="Session-based. Meaningful intraday only.",
        ))
    if orb is not None:
        result.add(Finding(
            label="Opening range", state=orb["position"],
            detail=f"{orb['low']:,.2f} - {orb['high']:,.2f} ({orb['width_pct']:.2f}% wide)"
            if orb.get("width_pct") is not None else
            f"{orb['low']:,.2f} - {orb['high']:,.2f}",
            weight=0.3,
            supports=BULLISH if orb["position"] == "above the opening range"
            else BEARISH if orb["position"] == "below the opening range" else None,
            confidence=0.5,
            caveat="About half of opening-range breaks fail. This is context for a position, "
                   "not a prediction.",
        ))

    result.verdict = _overall(result.findings)
    result.summary = _summarise(result, price, rsi_v, atr_pct)
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _band_width(upper, lower, middle) -> float | None:
    """Channel width as a percentage of the middle band - a squeeze gauge."""
    if upper is None or lower is None or not middle:
        return None
    return (upper - lower) / middle * 100.0


def _rsi_bias(rsi: float | None) -> str | None:
    """
    RSI as directional evidence.

    Oversold is treated as mildly bullish and overbought as mildly bearish, but
    with low weight. Both are continuation traps more often than reversals, and
    a module that leans on them will call every pullback a buy.
    """
    if rsi is None:
        return None
    if rsi <= 30:
        return BULLISH
    if rsi >= 70:
        return BEARISH
    return None


def _ma_bias(price, fast, slow) -> str | None:
    if price is None or fast is None or slow is None:
        return None
    if price > fast and fast > slow:
        return BULLISH
    if price < fast and fast < slow:
        return BEARISH
    return None


def _ma_detail(price, sma20, sma50, sma200) -> str:
    parts = []
    for label, value in (("SMA20", sma20), ("SMA50", sma50), ("SMA200", sma200)):
        if value is None:
            parts.append(f"{label} n/a")
        elif price is not None:
            side = "above" if price > value else "below"
            parts.append(f"{label} {value:,.2f} ({side})")
        else:
            parts.append(f"{label} {value:,.2f}")
    return " | ".join(parts)


def _volatility_state(atr_pct: float | None) -> str:
    """
    Coarse volatility band from ATR as a share of price.

    Thresholds are wide on purpose. This is a "how much does this thing move"
    label for sizing and stop placement, not a calibrated risk model, and
    pretending to three decimal places of precision here would be misleading.
    """
    if atr_pct is None:
        return INSUFFICIENT_DATA
    if atr_pct < 1.0:
        return "low"
    if atr_pct < 2.5:
        return "moderate"
    if atr_pct < 4.0:
        return "high"
    return "very high"


def _overall(findings: list[Finding]) -> str:
    """
    Blend directional findings into one word.

    Weighted by confidence and importance, but deliberately NOT a score out of
    100 - a number implies a precision this does not have. When bullish and
    bearish evidence are close, the answer is "mixed", which is more useful than
    forcing a direction the evidence does not support.
    """
    bull = sum(f.weight * f.confidence for f in findings if f.supports == BULLISH)
    bear = sum(f.weight * f.confidence for f in findings if f.supports == BEARISH)
    if bull == 0 and bear == 0:
        return NEUTRAL
    total = bull + bear
    if abs(bull - bear) / total < 0.2:
        return MIXED
    return BULLISH if bull > bear else BEARISH


def _summarise(result: Evidence, price, rsi_v, atr_pct) -> str:
    bits = [f"Technicals {result.verdict}."]
    if rsi_v is not None:
        bits.append(f"RSI {rsi_v:.0f} ({rsi_state(rsi_v)}).")
    if atr_pct is not None:
        bits.append(f"Daily range about {atr_pct:.1f}% of price.")
    note = result.quality.explain()
    if note:
        bits.append(note)
    return " ".join(bits)