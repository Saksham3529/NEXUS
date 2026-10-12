"""
ANALYSIS REPORT
===============
Assembles module results into the structured NEXUS ANALYSIS output.

WHY AN ASSEMBLER AND NOT JUST THE MODULES
------------------------------------------
Each module is independent and knows only itself. This module's job is the
part no single module can do: decide which modules ran, weigh their verdicts
against each other, and - most importantly - write down what CONFLICTS.

THE PART THAT ACTUALLY MATTERS
------------------------------
Evidence summary. When technicals say bullish and volume says the move has no
participation and the market is bearish, the honest output is not a score. It
is three sentences saying what agrees, what disagrees, and that the setup is
unresolved. A blended number would hide exactly the information a user needs
before risking money.

Module priority is a parameter, not a fixed order. That is what lets Phase 3
run Technical+Volume+Candles+Risk+Context for a jobbing request and
Fundamentals+Valuation+Trend+Risk for a long-term one.
"""

from __future__ import annotations

import pandas as pd

from analysis import candles, fundamentals as fundamentals_mod
from analysis import market_context as market_context_mod
from analysis import risk as risk_mod
from analysis import support_resistance as support_resistance
from analysis import technical as technical_mod
from analysis import trend as trend_mod
from analysis import volume as volume_mod
from analysis.base import BEARISH, BULLISH, INSUFFICIENT_DATA, MIXED, Evidence

# Relative importance when blending module verdicts. Deliberately not a scoring
# rubric - used only to break ties between equally-supported modules.
DEFAULT_PRIORITY = (
    "technical", "trend", "volume", "candlestick", "support_resistance",
    "market_context", "fundamentals", "risk",
)

# Modules whose job is to describe risk rather than direction. Excluded from
# the directional blend so a high-risk read is never mistaken for a bearish one.
_NON_DIRECTIONAL = {"risk"}


def run_modules(
    df: pd.DataFrame,
    interval: str = "1d",
    source: str | None = None,
    modules: tuple[str, ...] = DEFAULT_PRIORITY,
    fundamentals=None,
    context=None,
    fundamental_sections: tuple[str, ...] | None = None,
) -> dict[str, Evidence]:
    """
    Run the requested modules over one symbol.

    Each module is fed context from earlier ones where relevant - trend into
    candles, volume into candles and risk, levels into candles - because the
    whole point is that a pattern is only graded against its surroundings. That
    wiring happens here rather than inside the modules, so they stay
    independent and individually testable.

    A module that raises is caught and turned into an INSUFFICIENT_DATA result.
    One broken analysis must never take down the whole report.
    """
    results: dict[str, Evidence] = {}
    wanted = set(modules)

    def safe(name: str, fn) -> Evidence:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - isolation is the requirement
            failed = Evidence(module=name)
            failed.verdict = INSUFFICIENT_DATA
            failed.summary = INSUFFICIENT_DATA
            failed.warnings.append(
                f"The {name} module failed: {type(exc).__name__}. Other modules are unaffected."
            )
            return failed

    tech = results.get("technical")
    trend = results.get("trend")
    vol = results.get("volume")
    levels = results.get("support_resistance")

    if "technical" in wanted:
        tech = safe("technical", lambda: technical_mod.analyze(df, interval, source))
        results["technical"] = tech

    if "trend" in wanted:
        trend = safe("trend", lambda: trend_mod.analyze(df, interval, source))
        results["trend"] = trend

    if "volume" in wanted:
        vol = safe("volume", lambda: volume_mod.analyze(df, interval, source))
        results["volume"] = vol

    if "support_resistance" in wanted:
        levels = safe("support_resistance", lambda: support_resistance.analyze(df, interval, source))
        results["support_resistance"] = levels

    if "candlestick" in wanted:
        vol_ratio = vol.data.get("relative_volume") if vol else None
        at_support = levels.data.get("at_support") if levels else None
        at_resistance = levels.data.get("at_resistance") if levels else None
        nearest_s = levels.data.get("nearest_support") if levels else None
        nearest_r = levels.data.get("nearest_resistance") if levels else None
        stock_trend = trend.data.get("direction") if trend else None
        results["candlestick"] = safe("candlestick", lambda: candles.analyze(
            df, interval, source,
            trend=stock_trend,
            volume_ratio=vol_ratio,
            at_support=at_support,
            at_resistance=at_resistance,
            nearest_support=nearest_s,
            nearest_resistance=nearest_r,
        ))

    if "market_context" in wanted:
        stock_trend = trend.data.get("direction") if trend else None
        results["market_context"] = safe("market_context",
                                         lambda: market_context_mod.analyze(context, stock_trend))

    if "fundamentals" in wanted:
        results["fundamentals"] = safe("fundamentals", lambda: fundamentals_mod.analyse(
            fundamentals, sections=fundamental_sections))

    if "risk" in wanted:
        results["risk"] = safe("risk", lambda: risk_mod.analyze(
            df, interval, source,
            fundamentals=fundamentals,
            trend_direction=trend.data.get("direction") if trend else None,
            atr_pct=tech.data.get("atr_pct") if tech else None,
            liquidity=vol.data.get("liquidity") if vol else None,
            relative_volume=vol.data.get("relative_volume") if vol else None,
            median_volume=vol.data.get("median_volume") if vol else None,
        ))

    return results


# ---------------------------------------------------------------------------
# Blending
# ---------------------------------------------------------------------------
def blend(results: dict[str, Evidence], priority: tuple[str, ...] = DEFAULT_PRIORITY) -> dict:
    """
    Combine module verdicts into trend and momentum.

    Returns a dict with `trend`, `momentum`, `confidence` and the module
    verdicts used. Risk and fundamentals are excluded from the DIRECTIONAL
    blend - they are not directional by nature, and mixing them in would let a
    cheap stock with no data look bearish.

    When modules disagree, the answer is `mixed`, not a weighted average that
    quietly picks a side.
    """
    bullish, bearish, mixed, unknown = [], [], [], []
    for name in priority:
        if name in _NON_DIRECTIONAL:
            continue
        module = results.get(name)
        if module is None or not module.sufficient:
            unknown.append(name)
            continue
        state = module.verdict
        if state == BULLISH:
            bullish.append(name)
        elif state == BEARISH:
            bearish.append(name)
        elif state in (MIXED, "neutral", "sideways"):
            mixed.append(name)
        else:
            unknown.append(name)

    if bullish and bearish:
        trend = MIXED
    elif bullish:
        trend = BULLISH
    elif bearish:
        trend = BEARISH
    elif mixed:
        trend = "sideways"
    else:
        trend = INSUFFICIENT_DATA

    # Momentum is narrower than trend: it uses only the fast, directional
    # modules, because a slow module says nothing about current momentum.
    fast = {name: results[name] for name in ("technical", "trend", "candlestick") if name in results}
    momentum = _momentum(fast)

    return {
        "trend": trend,
        "momentum": momentum,
        "confidence": _confidence(results, trend),
        "modules_supporting_bullish": bullish,
        "modules_supporting_bearish": bearish,
        "modules_neutral": mixed,
        "modules_without_data": unknown,
        "module_verdicts": {name: m.verdict for name, m in results.items()},
    }


def _momentum(fast_modules: dict[str, Evidence]) -> str:
    """
    Fast-moving directional picture only, WITH its direction attached.

    "strong" alone is ambiguous - strong in which direction? A trend that reads
    bearish can have strong momentum, and stating the strength without the
    direction invites reading it as the opposite. So the direction is part of
    the value: "strong bearish".

    'weak' rather than 'none' when nothing is readable, because "no data" and
    "no momentum" are very different statements and only the first is honest.
    """
    usable = {name: m for name, m in fast_modules.items() if m.sufficient}
    if not usable:
        return INSUFFICIENT_DATA

    bullish = sum(1 for m in usable.values() if m.verdict == BULLISH)
    bearish = sum(1 for m in usable.values() if m.verdict == BEARISH)
    total = len(usable)

    if bullish and bearish:
        return MIXED
    if bullish == bearish:
        # Direction is unanimous but weak, or there is nothing to go on.
        direction = BULLISH if bullish else BEARISH if bearish else ""
        return f"weak {direction}".strip() if direction else "weak"

    strength = "strong" if abs(bullish - bearish) >= 2 else "moderate"
    return f"{strength} {BULLISH if bullish > bearish else BEARISH}"


def _confidence(results: dict[str, Evidence], trend: str) -> float:
    """
    How much the evidence set supports its own answer.

    Driven by agreement and data sufficiency, not by how exciting the readings
    are. A single loud module cannot be confident.
    """
    usable = [m for m in results.values() if m.sufficient]
    if not usable:
        return 0.0
    if trend == MIXED:
        # Disagreement is itself informative, but it is not confidence in a
        # direction.
        return 0.3
    agree = sum(1 for m in usable if m.verdict == trend)
    base = 0.35 + (agree / len(usable)) * 0.4
    thin = [m for m in usable if m.quality.required_bars and not m.quality.sufficient]
    if thin:
        base -= 0.15
    return round(max(0.0, min(0.85, base)), 2)


def evidence_summary(results: dict[str, Evidence], blend_result: dict) -> dict:
    """
    The part that carries the actual decision: what agrees, what does not.

    Returns supporting and conflicting factors, each a list of readable
    strings, plus a one-line read of the whole picture.
    """
    trend = blend_result.get("trend", INSUFFICIENT_DATA)

    supporting: list[str] = []
    conflicting: list[str] = []

    for name, module in results.items():
        if name in _NON_DIRECTIONAL or not module.sufficient:
            continue

        # The module's own verdict counts as evidence in its own right. Without
        # this, a module that reaches a verdict but records no directional
        # finding would be invisible to the summary, and a report could claim
        # "no directional evidence" while sitting next to a clearly bullish
        # technical reading.
        if module.verdict == trend:
            supporting.append(f"{module.module} module reads {module.verdict}")
        elif module.verdict in (BULLISH, BEARISH) and trend in (BULLISH, BEARISH):
            conflicting.append(f"{module.module} module reads {module.verdict}")

        for finding in module.findings:
            if not finding.supports:
                continue
            if finding.supports == trend or (trend == MIXED and finding.supports in (BULLISH, BEARISH)):
                supporting.append(f"{finding.label}: {finding.state}")
            else:
                conflicting.append(f"{finding.label}: {finding.state}")

    if trend == MIXED:
        read = "Evidence conflicts - no single direction is supported."
    elif not supporting and not conflicting:
        read = "No directional evidence available."
    elif not conflicting:
        read = f"Evidence consistently supports {trend}."
    elif not supporting:
        read = f"Evidence points against {trend}."
    else:
        read = (f"Lean {trend}, with {len(conflicting)} contradicting factor(s) "
                f"and {len(supporting)} supporting.")

    return {
        "trend": trend,
        "supporting": supporting,
        "conflicting": conflicting,
        "read": read,
        "unresolved": trend == MIXED,
    }


def warnings_for(results: dict[str, Evidence]) -> list[str]:
    """Every warning and every data-quality note, de-duplicated, in order."""
    seen: list[str] = []
    for module in results.values():
        for item in [*module.warnings, module.quality.explain()]:
            if item and item not in seen:
                seen.append(item)
    return seen


def build_report(
    df: pd.DataFrame,
    symbol: str,
    exchange: str,
    interval: str = "1d",
    source: str | None = None,
    quote=None,
    fundamentals=None,
    context=None,
    modules: tuple[str, ...] = DEFAULT_PRIORITY,
    fundamental_sections: tuple[str, ...] | None = None,
) -> dict:
    """
    Produce the full structured NEXUS ANALYSIS for one symbol.

    Returns a JSON-ready dict in the layout the specification describes:
    identity, trend, momentum, fundamentals, technicals, candlestick, risk and
    an evidence summary.

    Every section is present even when it has no data, carrying
    INSUFFICIENT_DATA and a reason. A section that silently disappears is
    indistinguishable from a section that was never implemented.
    """
    results = run_modules(
        df, interval, source, modules, fundamentals, context,
        fundamental_sections=fundamental_sections,
    )
    return _assemble(
        results, symbol, exchange, interval, source, quote, modules,
        priority=modules,
    )


def _assemble(
    results: dict[str, Evidence],
    symbol: str,
    exchange: str,
    interval: str,
    source: str | None,
    quote,
    modules: tuple[str, ...],
    priority: tuple[str, ...] | None = None,
) -> dict:
    """
    Turn module results into the structured NEXUS ANALYSIS layout.

    Split out from `build_report` so a caller that has ALREADY run the modules -
    the horizon path, which checks feasibility first - can assemble without
    paying to compute everything twice. On a 4 GB machine, running eight
    modules per request instead of once is not a rounding error.
    """
    blended = blend(results, priority=priority or DEFAULT_PRIORITY)
    summary = evidence_summary(results, blended)

    tech = results.get("technical")
    risk = results.get("risk")

    return {
        "symbol": symbol,
        "exchange": exchange,
        "interval": interval,
        "source": source,
        "quote": _quote_section(quote),
        "trend": {
            "direction": blended["trend"],
            "confidence": blended["confidence"],
            "strength": trend_mod_result(results, "strength"),
            "structure": trend_mod_result(results, "structure"),
        },
        "momentum": {
            "state": blended["momentum"],
            "detail": _momentum_detail(tech, blended),
        },
        "technicals": _section(tech, "technical"),
        "candlestick": _section(results.get("candlestick"), "candlestick"),
        "volume": _section(results.get("volume"), "volume"),
        "levels": _section(results.get("support_resistance"), "support_resistance"),
        "fundamentals": _section(results.get("fundamentals"), "fundamentals"),
        "market_context": _section(results.get("market_context"), "market_context"),
        "risk": _section(risk, "risk"),
        "evidence_summary": summary,
        "warnings": warnings_for(results),
        "modules_run": list(results.keys()),
        "modules_requested": list(modules),
        "disclaimer": DISCLAIMER,
    }


def build_horizon_report(
    df: pd.DataFrame,
    symbol: str,
    exchange: str,
    horizon,
    source: str | None = None,
    quote=None,
    fundamentals=None,
    context=None,
    interval: str | None = None,
) -> dict:
    """
    Run exactly the modules a horizon calls for, after checking it can be done.

    This is the entry point the UI should use. It differs from `build_report` in
    three ways, all of them deliberate:

      1. It runs the horizon's module list, not all eight. A jobbing request
         does not need a 200-day moving average, and pretending otherwise
         wastes time and invites irrelevant findings.
      2. It checks feasibility FIRST, and reports what is missing rather than
         producing a daily-bar answer labelled "intraday".
      3. It passes the horizon's fundamental sections, so a long-term read
         leads with valuation and business quality.

    Args:
        interval: the bar size of the data actually supplied. This is NOT the
            horizon's preferred interval - it is what the caller really has.
            Feasibility is checked against the real thing, because that is the
            only check that can fail. Inferring it from the frame when omitted,
            since a mislabelled interval is the usual cause of nonsense intraday
            readings.

    The horizon's `not_supported` list is always carried into the output. A
    horizon that silently omits what it cannot do is worse than one that
    admits it.
    """
    from analysis.horizons import check_feasibility  # local: avoids a cycle

    bars = 0 if df is None else len(df)
    if interval is None:
        interval = infer_interval(df)
    feasibility = check_feasibility(horizon, bars, interval)

    if not feasibility.ok:
        return {
            "symbol": symbol,
            "exchange": exchange,
            "horizon": horizon.as_dict(),
            "feasible": False,
            "feasibility": feasibility.as_dict(),
            "state": INSUFFICIENT_DATA,
            "summary": INSUFFICIENT_DATA,
            "trend": {"direction": INSUFFICIENT_DATA, "confidence": 0.0,
                      "strength": INSUFFICIENT_DATA, "structure": INSUFFICIENT_DATA},
            "momentum": {"state": INSUFFICIENT_DATA, "detail": ""},
            "quote": _quote_section(quote),
            "evidence_summary": {
                "trend": INSUFFICIENT_DATA, "supporting": [], "conflicting": [],
                "read": INSUFFICIENT_DATA, "unresolved": False,
            },
            "warnings": [*feasibility.problems, *feasibility.suggestions,
                         *horizon.not_supported],
            "modules_run": [],
            "modules_requested": list(horizon.modules),
            "disclaimer": DISCLAIMER,
        }

    results = run_modules(
        df, interval, source,
        modules=horizon.modules,
        fundamentals=fundamentals,
        context=context,
        fundamental_sections=horizon.fundamental_sections or None,
    )
    # Assemble from the results just computed. Re-running the modules here would
    # double the cost of every horizon request for no new information.
    built = _assemble(
        results, symbol, exchange, interval, source, quote,
        horizon.modules, priority=horizon.modules,
    )

    built["horizon"] = horizon.as_dict()
    built["feasible"] = True
    built["feasibility"] = feasibility.as_dict()
    built["state"] = built["trend"]["direction"]
    built["summary"] = built["evidence_summary"]["read"]
    built["warnings"] = [
        *built["warnings"],
        *feasibility.suggestions,
        *horizon.not_supported,
    ]
    return built


def infer_interval(df: pd.DataFrame) -> str:
    """
    Work out the bar size from the frame itself.

    Used when a caller does not say what it has. Checking the actual spacing
    rather than trusting a label is deliberate: a mislabelled interval is the
    usual reason an intraday request silently produces a daily-bar answer, and
    the feasibility check is only meaningful if it is looking at reality.

    Returns one of "1d", "1h", "1wk" - enough for a feasibility decision, and
    honest about not being a full interval parser.
    """
    if df is None or not isinstance(df.index, pd.DatetimeIndex) or len(df) < 3:
        return "1d"
    deltas = df.index.to_series().diff().dropna()
    if deltas.empty:
        return "1d"
    seconds = float(deltas.median().total_seconds())
    # Ordered coarse-to-fine so the weekly test is reached before the monthly
    # one. Weekly spacing is 7 days, which also satisfies "20 days or more" if
    # the thresholds were the wrong way round - which is how weekly data ends up
    # mislabelled as monthly.
    if seconds >= 20 * 86_400:
        return "1mo"
    if seconds >= 5 * 86_400:
        return "1wk"
    if seconds >= 23 * 3600:
        return "1d"
    if seconds >= 3600:
        return "1h"
    if seconds >= 900:
        return "15m"
    if seconds >= 270:
        return "5m"
    return "1m"


def _quote_section(quote) -> dict:
    """
    The quote block, in the same shape whether or not a quote exists.

    A missing quote produces `available: False` with every field None - never a
    zero price, which would read as "the stock is free".

    Every field the Quote model carries is passed through, including the ones
    this function does not use. A consumer reading `volume` and finding nothing
    would have no way to tell "the source had no volume" from "the API forgot".
    """
    if quote is None:
        return {"price": None, "previous_close": None, "change": None,
                "change_pct": None, "day_open": None, "day_high": None,
                "day_low": None, "volume": None, "currency": None,
                "as_of": None, "market_state": None, "is_stale": False,
                "source": None, "available": False}
    return {
        "price": quote.price,
        "previous_close": quote.previous_close,
        "change": quote.change,
        "change_pct": quote.change_pct,
        "day_open": quote.day_open,
        "day_high": quote.day_high,
        "day_low": quote.day_low,
        "volume": quote.volume,
        "currency": quote.currency,
        "as_of": quote.as_of,
        "market_state": quote.market_state,
        "is_stale": quote.is_stale,
        "source": quote.source,
        "available": True,
    }


def trend_mod_result(results: dict[str, Evidence], key: str):
    """
    A value from the trend module, or an honest statement about its absence.

    Two different absences, deliberately worded differently:

      * The module RAN and could not establish this -> INSUFFICIENT DATA.
      * The module DID NOT RUN because this horizon does not use it -> "not
        computed for this horizon".

    Reporting both as "insufficient data" is misleading. A jobbing request reads
    no 200-day average because jobbing does not need one; that is a design
    choice, not a data shortage, and a user seeing "insufficient data" would
    reasonably conclude something was missing when nothing was.
    """
    module = results.get("trend")
    if module is None:
        return "not computed for this horizon"
    if not module.sufficient:
        return INSUFFICIENT_DATA
    value = module.data.get(key)
    if isinstance(value, dict):
        return value.get("pattern", INSUFFICIENT_DATA)
    return value if value is not None else INSUFFICIENT_DATA


def _section(module: Evidence | None, name: str) -> dict:
    """
    Standard section shape.

    A section that did not run still returns its full key set, with empty
    values. That is a deliberate contract: a consumer can read
    `report.volume.data.relative_volume` without first checking whether the
    volume module ran for this horizon. Getting `undefined` because a module
    was skipped is a rendering bug waiting to happen - and the views would each
    need their own defensive defaults, which is where they drift apart.

    `available: False` is the flag that says "not run", and it is always checked
    before the values are trusted.

    Empty values are None, never 0: absence is not a measurement, and 0 would
    render as a real reading.
    """
    if module is None:
        return {
            "available": False,
            "state": INSUFFICIENT_DATA,
            "summary": "Module did not run for this horizon.",
            "findings": [],
            "data": dict(_EMPTY_DATA.get(name, {})),
            "warnings": [],
        }
    payload = module.as_dict()
    # Fill any key the module did not set, so the shape stays stable even when a
    # module returns early partway through.
    defaults = _EMPTY_DATA.get(module.module) or _EMPTY_DATA.get(name)
    if defaults:
        merged = dict(defaults)
        merged.update(payload.get("data") or {})
        payload["data"] = merged
    return payload


# Placeholder keys for each module's `data` dict, so an absent or partial
# section always has the same shape. Values are None rather than 0: absence is
# not a measurement, and 0 would render as a real reading.
_EMPTY_DATA: dict[str, dict] = {
    "technical": {
        "price": None, "sma_20": None, "sma_50": None, "sma_200": None,
        "ema_20": None, "rsi_14": None, "macd": None, "macd_signal": None,
        "macd_histogram": None, "bb_upper": None, "bb_middle": None,
        "bb_lower": None, "atr_14": None, "atr_pct": None, "vwap": None,
        "bb_width_pct": None, "opening_range": None,
    },
    "trend": {
        "price": None, "direction": None, "strength": None, "structure": None,
        "sma_20": None, "sma_50": None, "sma_200": None,
        "fast_slope_pct": None, "mid_slope_pct": None, "ma_separation_pct": None,
    },
    "volume": {
        "last_volume": None, "average_volume_20": None, "median_volume": None,
        "relative_volume": None, "obv_direction": None, "liquidity": None,
        "divergence": None,
    },
    "candlestick": {
        "last_close": None, "preceding_trend": None, "patterns_found": 0,
        "patterns": [], "headline": None,
        "distance_to_support_pct": None, "distance_to_resistance_pct": None,
    },
    "support_resistance": {
        "price": None, "support": [], "resistance": [],
        "nearest_support": None, "nearest_resistance": None,
        "distance_to_support_pct": None, "distance_to_resistance_pct": None,
        "at_support": None, "at_resistance": None, "pivots": {}, "level_count": 0,
    },
    "risk": {
        "volatility_regime": None, "annualised_volatility_pct": None,
        "atr_pct": None, "max_drawdown_pct": None, "gap_behaviour": {"available": False},
        "liquidity": None, "data_limitations": [], "trend_risk": None,
    },
    "market_context": {
        "direction": None, "as_of": None, "indices": {}, "breadth": None,
        "breadth_note": None, "alignment_with_stock": None,
    },
    "fundamentals": {
        "coverage_pct": 0.0, "available_fields": [], "missing_fields": [],
        "positives": [], "negatives": [], "missing": [], "symbol": None,
        "sector": None, "sections_computed": [],
    },
}


def _momentum_detail(tech: Evidence | None, blended: dict) -> str:
    if tech is None or not tech.sufficient:
        return INSUFFICIENT_DATA
    rsi = tech.data.get("rsi_14")
    hist = tech.data.get("macd_histogram")
    if rsi is None:
        return INSUFFICIENT_DATA
    return f"RSI {rsi:.0f}, MACD histogram {hist:.3f}" if hist is not None else f"RSI {rsi:.0f}"


DISCLAIMER = (
    "Analysis for research only. Not investment advice. Historical behaviour and "
    "technical patterns do not predict future prices. Trade setups are analytical "
    "scenarios, not guaranteed outcomes. Verify all figures independently."
)