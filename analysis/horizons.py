"""
MARKET HORIZONS
===============
The five ways NEXUS can analyse a stock, and what each one actually does.

WHY THIS IS A REGISTRY AND NOT A FLAG
-------------------------------------
A `timeframe="intraday"` string somewhere in the UI looks simpler, and it is a
trap. It implies the only thing that changes is the bar size. In reality the
horizon decides:

  * WHICH ANALYSIS MODULES RUN AT ALL
  * which bar interval and how much history is needed
  * whether intraday data is required, and whether the source can even supply it
  * which fundamental sections matter (valuation matters over years; it is
    noise over five minutes)
  * what the system cannot honestly say at this horizon

All five decisions are made here, once, where they can be read and tested
together. A user selecting "Jobbing" is choosing an analysis configuration, not
just a zoom level.

THE INSUFFICIENT-DATA RULE APPLIES HERE TOO
-------------------------------------------
`check_feasibility()` is the important function. A horizon that needs 15-minute
bars but was handed daily ones cannot do its job, and saying so is far more
useful than producing a daily-bar answer labelled "jobbing". The check runs
before any module and reports exactly what is missing and what to request
instead.

WHAT SPEC LANGUAGE MAPS TO HERE
-------------------------------
The specification lists "Valuation" and "Business Quality" as separate analysis
steps for long-term investing. Those are sections WITHIN the fundamentals
module rather than separate modules, so they are expressed as
`fundamental_sections` - which also means a long-term request reads more from
that one module instead of running three near-identical passes over the same
fundamental data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from analysis.base import INSUFFICIENT_DATA

# Module names, matching analysis.report.DEFAULT_PRIORITY.
TECHNICAL = "technical"
TREND = "trend"
VOLUME = "volume"
CANDLESTICK = "candlestick"
LEVELS = "support_resistance"
CONTEXT = "market_context"
FUNDAMENTALS = "fundamentals"
RISK = "risk"

# Fundamental sections, matching the analyse_* functions in analysis.fundamentals.
SECTIONS = ("growth", "profitability", "balance_sheet", "valuation", "business")


@dataclass(frozen=True)
class Horizon:
    """
    One market horizon and its complete analysis configuration.

    Attributes:
        key:                 stable identifier used in config and the UI.
        name:                display name.
        description:         one line, shown when the horizon is selected.
        holding_period:      roughly how long a position is held.
        modules:             analysis modules to run, IN PRIORITY ORDER. This
                              list is what `analysis.report.run_modules`
                              consumes, so it directly determines what runs.
        interval:            the bar size this horizon needs.
        min_bars:            minimum usable bars before it will say anything.
        history_period:      what to request from the provider.
        indicators:          which readings to surface most prominently.
        requires_intraday:   True when daily bars cannot support this horizon.
        fundamental_sections: which fundamental sections to compute.
        entry_context:       what an entry decision rests on at this horizon.
        risk_context:        what the risk view focuses on.
        not_supported:       what this horizon cannot do, stated plainly.
        risk_per_trade_pct:  default capital to risk per trade at this horizon.
    """

    key: str
    name: str
    description: str
    holding_period: str

    modules: tuple[str, ...]
    interval: str
    min_bars: int
    history_period: str

    indicators: tuple[str, ...] = field(default=())
    requires_intraday: bool = False
    fundamental_sections: tuple[str, ...] = field(default=())

    entry_context: tuple[str, ...] = field(default=())
    risk_context: tuple[str, ...] = field(default=())
    not_supported: tuple[str, ...] = field(default=())

    risk_per_trade_pct: float = 0.01

    def uses(self, module: str) -> bool:
        return module in self.modules

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "holding_period": self.holding_period,
            "modules": list(self.modules),
            "interval": self.interval,
            "min_bars": self.min_bars,
            "history_period": self.history_period,
            "indicators": list(self.indicators),
            "requires_intraday": self.requires_intraday,
            "fundamental_sections": list(self.fundamental_sections),
            "entry_context": list(self.entry_context),
            "risk_context": list(self.risk_context),
            "not_supported": list(self.not_supported),
            "risk_per_trade_pct": self.risk_per_trade_pct,
        }


# ============================================================================
# The five horizons
# ============================================================================
HORIZONS: dict[str, Horizon] = {}


def _register(horizon: Horizon) -> Horizon:
    HORIZONS[horizon.key] = horizon
    return horizon


_register(Horizon(
    key="jobbing",
    name="Jobbing",
    description="Very short-term movement within and across a single session.",
    holding_period="minutes to a few hours",
    # Technical leads because intraday momentum is the whole basis; volume is
    # second because an intraday move without participation is usually not real.
    modules=(TECHNICAL, VOLUME, CANDLESTICK, LEVELS, RISK, CONTEXT),
    interval="5m",
    min_bars=40,
    history_period="1mo",
    indicators=("rsi_14", "vwap", "atr_pct", "relative_volume"),
    requires_intraday=True,
    entry_context=("short-term momentum", "volume confirmation", "proximity to a level"),
    risk_context=("spread and slippage", "intraday volatility", "liquidity"),
    not_supported=(
        "Fundamentals are irrelevant at this horizon.",
        "No order book, depth or tick data is available, so real liquidity cannot be "
        "measured - only traded volume.",
        "Free data sources cap intraday history at about 60 days, so there is no long "
        "intraday sample to judge this horizon's behaviour against.",
        "Backtesting this horizon needs intraday bars, which limits it to a few months.",
    ),
    # High turnover, so a smaller slice of capital per trade.
    risk_per_trade_pct=0.005,
))

_register(Horizon(
    key="intraday",
    name="Intraday",
    description="Direction and momentum within a trading day.",
    holding_period="hours to a few days",
    # The specification's own order for this horizon.
    modules=(TECHNICAL, VOLUME, CANDLESTICK, CONTEXT, LEVELS, RISK),
    interval="15m",
    min_bars=30,
    history_period="1mo",
    indicators=("vwap", "rsi_14", "macd_histogram", "atr_pct", "relative_volume"),
    requires_intraday=True,
    entry_context=("intraday trend", "VWAP position", "opening range", "momentum"),
    risk_context=("intraday volatility", "overnight gap exposure", "liquidity"),
    not_supported=(
        "Long moving averages are not meaningful on intraday bars.",
        "No live order book or tick data.",
        "Intraday history from free sources is limited, so backtests here cover weeks "
        "rather than years.",
    ),
    risk_per_trade_pct=0.0075,
))

_register(Horizon(
    key="swing",
    name="Swing",
    description="Multi-day moves, entering on pullbacks within a trend.",
    holding_period="several days to a few weeks",
    modules=(TECHNICAL, TREND, VOLUME, LEVELS, CANDLESTICK, CONTEXT, RISK),
    interval="1d",
    min_bars=60,
    history_period="1y",
    indicators=("sma_50", "rsi_14", "macd_histogram", "atr_14", "relative_volume"),
    entry_context=("multi-day trend", "pullback to support", "candle confirmation", "volume"),
    risk_context=("daily volatility", "gap risk", "liquidity"),
    not_supported=(
        "Intraday structure is not examined.",
        "Fundamental data changes too slowly to inform a swing entry, so it is "
        "deliberately excluded from this horizon's modules.",
    ),
    risk_per_trade_pct=0.01,
))

_register(Horizon(
    key="positional",
    name="Positional",
    description="Weeks to months, where trend and business quality both matter.",
    holding_period="weeks to months",
    modules=(TREND, FUNDAMENTALS, TECHNICAL, CONTEXT, LEVELS, RISK),
    interval="1d",
    min_bars=120,
    history_period="2y",
    indicators=("sma_50", "sma_200", "rsi_14", "atr_pct"),
    fundamental_sections=("growth", "profitability", "balance_sheet", "valuation"),
    entry_context=("trend structure", "fundamental support", "technical confirmation"),
    risk_context=("trend risk", "valuation risk", "sector context"),
    not_supported=(
        "Nothing is inferred from intraday price action.",
        "No sector-specific valuation norms are applied, because the data needed to "
        "apply them reliably is not consistently available.",
    ),
    risk_per_trade_pct=0.0125,
))

_register(Horizon(
    key="long_term",
    name="Long-Term Investment",
    description="Business quality and valuation over years.",
    holding_period="months to years",
    # Fundamentals lead, then trend, then risk. The specification lists
    # "valuation" and "business quality" separately; those are sections within
    # the fundamentals module, and their order is expressed in
    # `fundamental_sections` below rather than as duplicate modules.
    modules=(FUNDAMENTALS, TREND, RISK, CONTEXT),
    interval="1wk",
    min_bars=100,
    history_period="5y",
    indicators=("sma_200", "sma_50", "atr_pct"),
    fundamental_sections=("valuation", "business", "growth", "profitability", "balance_sheet"),
    entry_context=("business consistency", "valuation", "long-term trend", "balance sheet"),
    risk_context=("long-term volatility", "valuation risk", "concentration"),
    not_supported=(
        "Candlestick and volume microstructure carry no weight at this horizon.",
        "Free sources frequently omit ROCE and cash-flow figures, so those parts of a "
        "business-quality assessment may simply be unavailable rather than good or bad.",
        "No moat, management-quality or governance analysis is performed - those need "
        "filings and judgement, not price data.",
    ),
    # Low turnover, so a larger slice per position.
    risk_per_trade_pct=0.015,
))


# ============================================================================
# Lookup
# ============================================================================
def available_horizons() -> list[str]:
    """Keys in a sensible display order for a selector."""
    return ["jobbing", "intraday", "swing", "positional", "long_term"]


def get_horizon(key: str) -> Horizon:
    """
    Fetch a horizon by key.

    Raises:
        KeyError: with the available keys listed, so a typo in the UI or config
                  is immediately diagnosable rather than silently defaulting to
                  some other horizon and analysing the wrong thing.
    """
    wanted = str(key or "").strip().lower().replace("-", "_").replace(" ", "_")
    if wanted in HORIZONS:
        return HORIZONS[wanted]
    # Accept a few friendly spellings.
    aliases = {"longterm": "long_term", "long": "long_term", "investment": "long_term",
               "short_term": "swing", "position": "positional", "day": "intraday"}
    wanted = aliases.get(wanted, wanted)
    if wanted in HORIZONS:
        return HORIZONS[wanted]
    raise KeyError(
        f"Unknown horizon {key!r}. Available: {', '.join(available_horizons())}."
    )


def is_intraday_interval(interval: str) -> bool:
    """Whether a bar size counts as intraday."""
    return interval in ("1m", "2m", "5m", "10m", "15m", "30m", "45m", "60m", "1h")


# ============================================================================
# Feasibility
# ============================================================================
@dataclass(frozen=True)
class Feasibility:
    """
    Can this horizon be analysed with this data?

    Attributes:
        ok:             whether the analysis may proceed.
        problems:       things that block a proper answer, each with a remedy.
        suggestions:    non-blocking notes.
        horizon:        the horizon that was checked.
        bars:           bars actually available.
        interval:       bar size actually available.
    """

    ok: bool
    problems: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()
    horizon: Horizon | None = None
    bars: int = 0
    interval: str = ""

    @property
    def state(self) -> str:
        return "available" if self.ok else INSUFFICIENT_DATA

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "state": self.state,
            "problems": list(self.problems),
            "suggestions": list(self.suggestions),
            "horizon": self.horizon.key if self.horizon else None,
            "bars": self.bars,
            "interval": self.interval,
        }


def check_feasibility(horizon: Horizon, bars: int, interval: str) -> Feasibility:
    """
    Decide whether a horizon can be answered with the data on hand.

    This runs BEFORE any module, and it is the difference between a useful
    message and a confidently wrong answer. The commonest real case is asking
    for a jobbing or intraday view on daily bars - the modules would all run
    happily and produce a daily-bar answer wearing an intraday label.
    """
    problems: list[str] = []
    suggestions: list[str] = []

    actual_intraday = is_intraday_interval(interval)
    needs_intraday = horizon.requires_intraday

    if needs_intraday and not actual_intraday:
        problems.append(
            f"{horizon.name} needs intraday bars but {interval} data was supplied. "
            f"Request {horizon.interval} instead."
        )
    elif not needs_intraday and actual_intraday:
        suggestions.append(
            f"{horizon.name} is usually analysed on {horizon.interval} bars. Intraday data "
            "works, but moving averages and trend structure will be noisy."
        )

    if bars < horizon.min_bars:
        problems.append(
            f"{horizon.name} needs at least {horizon.min_bars} bars of {horizon.interval} "
            f"data; {bars} available."
        )

    if needs_intraday and bars:
        # Within a single session, not across days. Jobbing needs to be judged
        # inside a day, and a month of 5-minute bars is ~25 sessions.
        if horizon.key == "jobbing" and bars > 200:
            suggestions.append(
                f"{bars} five-minute bars is more than a session. Jobbing reads best on "
                "one trading day at a time."
            )

    return Feasibility(
        ok=not problems,
        problems=tuple(problems),
        suggestions=tuple(suggestions),
        horizon=horizon,
        bars=bars,
        interval=interval,
    )