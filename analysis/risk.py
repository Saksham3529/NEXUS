"""
RISK ANALYSIS
=============
What could go wrong, and how much of the account it could cost.

THIS MODULE DOES NOT PREDICT. IT MEASURES EXPOSURE.
----------------------------------------------------
Risk here is a set of measured quantities - volatility, drawdown, liquidity,
gap behaviour, data reliability - each with a stated level. That is the most
that historical data supports. Any "risk score out of 100" would imply a
calibrated probability that nothing here can produce.

THE HALF PEOPLE SKIP
--------------------
Liquidity and data limitations are included because they are what actually
ends small accounts. A technically perfect setup in a stock trading 20,000
shares a day, with fundamentals missing and intraday data unavailable, is a
worse trade than a mediocre one in a liquid large-cap - and a risk view that
ignores those facts would call them equivalent.

EVERY WARNING IS FUNCTIONAL
---------------------------
Each risk carries a consequence ("stops may fill away from the level"), because
a warning a user cannot act on is decoration.
"""

from __future__ import annotations

import pandas as pd

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    DataQuality,
    Evidence,
    Finding,
    safe_float,
    usable_bars,
)
from engine import indicators

_MINIMUM_BARS = 30
_DRAWDOWN_WINDOW = 60


def volatility_regime(returns: pd.Series) -> str:
    """
    Coarse volatility label from the standard deviation of daily returns.

    Annualised, then bucketed. The buckets are wide because the useful question
    is "is this unusually jumpy for what it is", not the exact number.
    """
    if returns is None or len(returns) < 20:
        return INSUFFICIENT_DATA
    std = safe_float(returns.std())
    if std is None:
        return INSUFFICIENT_DATA
    annual = std * (252 ** 0.5) * 100.0
    if annual < 15:
        return "low"
    if annual < 25:
        return "normal"
    if annual < 40:
        return "high"
    return "very high"


def max_drawdown(close: pd.Series, window: int = _DRAWDOWN_WINDOW) -> float | None:
    """
    Worst peak-to-trough fall over the recent window, as a negative percent.

    Reported on a window rather than the whole history because a 60-day
    drawdown is actionable and a five-year one is not - nobody is reacting to
    the last crash.
    """
    if close is None or len(close) < 5:
        return None
    window_close = close.iloc[-window:] if len(close) > window else close
    running_max = window_close.cummax()
    drawdown = (window_close - running_max) / running_max * 100.0
    return safe_float(drawdown.min())


def gap_risk(df: pd.DataFrame, window: int = _DRAWDOWN_WINDOW) -> dict:
    """
    Overnight gap behaviour.

    Gaps are where a stop-loss quietly fails: the market opens away from where
    it closed, so the exit fills at the open, not the level. A stock that gaps
    more often, or further, is materially harder to trade with a stop.
    """
    if df is None or len(df) < 10:
        return {"available": False}
    window_df = df.iloc[-window:] if len(df) > window else df
    opens = window_df["open"].to_numpy(dtype=float)
    prev_close = window_df["close"].shift(1).to_numpy(dtype=float)

    gaps = []
    for i in range(1, len(window_df)):
        if prev_close[i]:
            gaps.append((opens[i] - prev_close[i]) / prev_close[i] * 100.0)
    if not gaps:
        return {"available": False}

    series = pd.Series(gaps)
    return {
        "available": True,
        "gap_count": len(gaps),
        "mean_gap_pct": safe_float(series.mean()),
        "max_down_gap_pct": safe_float(series.min()),
        "max_up_gap_pct": safe_float(series.max()),
        "pct_over_1pc_down": safe_float((series < -1.0).sum() / len(series) * 100.0),
    }


def data_limitations(quality, fundamentals=None, interval: str = "1d") -> list[str]:
    """
    Honest statement of what is missing.

    Assembled from what the other modules actually reported rather than from
    assumptions, so it stays accurate as the analysis set changes.
    """
    limits: list[str] = []

    if quality is not None:
        if not quality.sufficient:
            limits.append(
                f"Only {quality.usable_bars} usable bars against a {quality.required_bars} "
                f"requirement ({quality.interval}) - some indicators are unavailable."
            )
        elif quality.usable_bars < quality.required_bars * 2:
            limits.append(
                f"Bars available ({quality.usable_bars}) are thin. Readings will be noisy."
            )
        limits.extend(quality.notes)

    if fundamentals is not None:
        coverage = fundamentals.coverage_pct()
        if coverage == 0.0:
            limits.append("No fundamental data available - fundamental analysis is disabled.")
        elif coverage < 50:
            limits.append(
                f"Only {coverage:.0f}% of fundamental fields available. "
                f"Missing: {', '.join(fundamentals.missing_fields()[:6])}."
            )

    if interval in ("1d", "1wk", "1mo"):
        limits.append(
            "Daily bars only - VWAP, opening range and intraday levels are not available. "
            "Jobbing and intraday analysis need finer bars."
        )

    return limits


def analyze(
    df: pd.DataFrame,
    interval: str = "1d",
    source: str | None = None,
    fundamentals=None,
    trend_direction: str | None = None,
    atr_pct: float | None = None,
    liquidity: str | None = None,
    relative_volume: float | None = None,
    median_volume: float | None = None,
) -> Evidence:
    """
    Risk reading for one symbol.

    Args:
        df:                 OHLCV frame.
        interval:           bar size.
        source:             provider name.
        fundamentals:       a Fundamentals object, if one was fetched, so its
                            coverage can be reported as a data limitation.
        trend_direction:    from the trend module, if known.
        atr_pct:            from the technical module, if known.
        liquidity:          from the volume module, if known.
        relative_volume:    from the volume module, if known.
        median_volume:      from the volume module, if known.

    Every context argument is optional. This module computes what it can from
    the frame alone and reports the rest as unknown - it does not import the
    other modules to get them.
    """
    result = Evidence(module="risk")

    if df is None or len(df) < _MINIMUM_BARS:
        available = 0 if df is None else len(df)
        result.quality = DataQuality(bars=available, usable_bars=0,
                                     required_bars=_MINIMUM_BARS, interval=interval, source=source)
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            f"Risk reading needs at least {_MINIMUM_BARS} bars, has {available}."
        )
        return result

    close = df["close"].dropna()
    returns = close.pct_change().dropna()

    # ATR is cheap to recompute here and keeps the module standalone. When the
    # caller already has it, theirs wins.
    if atr_pct is None:
        atr = indicators.atr(df["high"], df["low"], close, 14)
        atr_v = safe_float(atr.dropna().iloc[-1]) if atr.notna().any() else None
        price = safe_float(close.iloc[-1])
        atr_pct = (atr_v / price * 100.0) if atr_v and price else None

    vol_regime = volatility_regime(returns)
    drawdown = max_drawdown(close)
    gaps = gap_risk(df)

    limitations = data_limitations(result.quality if result.quality.bars else
                                   DataQuality(bars=len(df), usable_bars=usable_bars(df, 3),
                                               required_bars=_MINIMUM_BARS,
                                               interval=interval, source=source),
                                   fundamentals, interval)

    result.quality = DataQuality(
        bars=len(df), usable_bars=usable_bars(df, 3), required_bars=_MINIMUM_BARS,
        interval=interval, source=source, notes=limitations,
    )
    result.data = {
        "volatility_regime": vol_regime,
        "annualised_volatility_pct": safe_float(returns.std() * (252 ** 0.5) * 100.0)
        if len(returns) > 20 else None,
        "atr_pct": atr_pct,
        "max_drawdown_pct": drawdown,
        "gap_behaviour": gaps,
        "liquidity": liquidity or INSUFFICIENT_DATA,
        "data_limitations": limitations,
        "trend_risk": _trend_risk(trend_direction),
    }

    result.add(Finding(
        label="Volatility", state=vol_regime,
        detail=f"ATR {atr_pct:.2f}% of price" if atr_pct is not None else "",
        weight=0.35, supports=None, confidence=0.7,
        caveat="Drives position size and stop distance, not direction.",
    ))
    if drawdown is not None:
        result.add(Finding(
            label=f"Max drawdown ({_DRAWDOWN_WINDOW} bars)", state=f"{drawdown:.1f}%",
            weight=0.3, supports=None, confidence=0.75,
            caveat="A historical window, not a forecast of the next fall.",
        ))
    if gaps.get("available"):
        result.add(Finding(
            label="Gap risk", state=_gap_state(gaps),
            detail=f"worst overnight gap {gaps['max_down_gap_pct']:.2f}%",
            weight=0.3, supports=None, confidence=0.6,
            caveat="A stop can fill away from its level after a gap.",
        ))
    if liquidity:
        result.add(Finding(
            label="Liquidity", state=liquidity, weight=0.35, supports=None, confidence=0.6,
            caveat="Positions may be hard to enter or exit near the quoted price.",
        ))
    if limitations:
        result.add(Finding(
            label="Data limitations", state=f"{len(limitations)} issue(s)",
            detail=limitations[0], weight=0.25, supports=None, confidence=0.9,
        ))

    result.warnings.extend(limitations)

    if atr_pct is not None and atr_pct >= 4.0:
        result.warnings.append(
            f"Very high volatility (ATR {atr_pct:.1f}% of price). Stops placed at normal "
            "distances will be hit by ordinary daily movement."
        )
    if liquidity == "thin":
        result.warnings.append(
            "Thin liquidity: use limit orders, and expect slippage worse than the backtest assumed."
        )
    if gaps.get("available") and abs(gaps.get("max_down_gap_pct") or 0) > 5.0:
        result.warnings.append(
            f"Overnight gaps of up to {gaps['max_down_gap_pct']:.1f}% have occurred. "
            "A stop-loss is not a guarantee of the exit price."
        )
    if trend_direction == BEARISH:
        result.warnings.append("Trend risk: price is in a downtrend, so losses can extend quickly.")
    if drawdown is not None and drawdown < -20:
        result.warnings.append(
            f"A {drawdown:.0f}% drawdown occurred in the recent window. Sizing for a "
            "repeat of that requires capital most accounts do not have."
        )

    result.verdict = _overall(result.data)
    result.summary = _summarise(result.data)
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _trend_risk(direction: str | None) -> str:
    if direction == BEARISH:
        return "high - downtrend"
    if direction == BULLISH:
        return "moderate"
    if direction:
        return "moderate - unclear trend"
    return INSUFFICIENT_DATA


def _gap_state(gaps: dict) -> str:
    down = abs(gaps.get("max_down_gap_pct") or 0)
    frequency = gaps.get("pct_over_1pc_down") or 0
    if down > 5.0:
        return "high"
    if down > 2.0 or frequency > 10:
        return "moderate"
    return "low"


def _overall(data: dict) -> str:
    """
    Highest of the individual risk levels, not an average.

    Averaging would let one low reading hide one high one. If a stock is quiet
    but illiquid, the risk is illiquidity - not "moderate on average".

    WHY ATR IS INCLUDED ALONGSIDE RETURN VOLATILITY
    -------------------------------------------------
    Standard deviation of daily returns measures how erratically RETURNS move,
    and a smooth grind upward has almost none - even when every single day
    swings 10%. That stock is not low risk in any sense that matters to
    someone placing a stop: the stop gets hit by ordinary daily movement.

    So the price range itself is graded too. Return volatility and ATR measure
    genuinely different things, and using only one of them understates risk for
    an entire class of stock.
    """
    levels = []
    order = {"low": 1, "normal": 1, "moderate": 2, "high": 3, "very high": 4}

    for key in ("volatility_regime", "liquidity"):
        value = data.get(key)
        if value in order:
            levels.append(order[value])

    # ATR as a share of price: the range the market actually visits.
    atr_pct = data.get("atr_pct")
    if atr_pct is not None:
        if atr_pct >= 4.0:
            levels.append(4)
        elif atr_pct >= 2.5:
            levels.append(3)
        elif atr_pct >= 1.5:
            levels.append(2)

    if (data.get("max_drawdown_pct") or 0) < -30:
        levels.append(3)
    elif (data.get("max_drawdown_pct") or 0) < -15:
        levels.append(2)

    gaps = data.get("gap_behaviour") or {}
    if gaps.get("available") and abs(gaps.get("max_down_gap_pct") or 0) > 5.0:
        levels.append(3)

    if data.get("data_limitations"):
        levels.append(1)   # missing data is a caveat, not a primary risk

    if not levels:
        return INSUFFICIENT_DATA
    peak = max(levels)
    for label, value in order.items():
        if value == peak:
            return label
    return INSUFFICIENT_DATA


def _summarise(data: dict) -> str:
    parts = [f"Overall risk {data['volatility_regime']}."]
    if data.get("atr_pct") is not None:
        parts.append(f"ATR {data['atr_pct']:.2f}% of price.")
    if data.get("max_drawdown_pct") is not None:
        parts.append(f"Worst recent drawdown {data['max_drawdown_pct']:.1f}%.")
    if data.get("liquidity") and data["liquidity"] != INSUFFICIENT_DATA:
        parts.append(f"Liquidity {data['liquidity']}.")
    return " ".join(parts)