"""
DATA MODELS
===========
The value objects a MarketDataProvider returns.

THE ONE RULE THESE TYPES ENCODE:
    A field is either genuinely available, or it is explicitly absent. There is
    no third state, and nothing in this module invents a value.

Indian market data is patchy. yfinance returns a clean price for most NSE
tickers but frequently omits ROCE, sometimes omits dividends entirely, and
answers `None` rather than an error for symbols it does not recognise. If a
missing number silently became `0`, then ROCE would read as "this company earns
nothing on capital" - a confident, completely false statement. That is the
failure mode this module exists to prevent.

So every optional number is a `Metric`, which knows whether it holds a value
and, when it does, when it was measured. `Fundamentals.missing_fields()` gives
the UI an honest list to display under "Missing information".
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Iterator, Optional, Union


# ---------------------------------------------------------------------------
# Metric - a single optional number that admits when it is missing
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Metric:
    """
    One field, plus enough provenance to be honest about it.

    Holds either a number or a short piece of text (a sector name, a business
    summary). Numeric coercion is NOT automatic - `of()` refuses text and
    `of_text()` refuses numbers, because silently dropping "Energy" for want of
    a float conversion is how a company ends up displaying no sector at all
    while the source had one.

    Args:
        value:      the number or string, or None when the source had none.
        period:     what the number describes - "TTM", "FY2025", "2025-03-31".
                    Meaningless for ratios like P/E, present for flows like
                    revenue, and a reader who cannot tell them apart will
                    compare an annual figure against a trailing-twelve figure
                    and reach a wrong conclusion.
        source:     which provider supplied it, so a figure can be traced when
                    a vendor and a broker disagree.
    """

    value: Optional[Union[float, str]] = None
    period: Optional[str] = None
    source: Optional[str] = None

    @property
    def available(self) -> bool:
        """True only when a real value is present."""
        return self.value is not None

    @property
    def is_numeric(self) -> bool:
        """True when `value` is a number, false for text or absent."""
        return isinstance(self.value, (int, float)) and not isinstance(self.value, bool)

    def __bool__(self) -> bool:
        """
        Truthy exactly when a value is present.

        So `if metric:` reads as "do we have this figure?" and
        `metric or Metric.missing()` works as a fallback. Without this a
        dataclass instance is always truthy and `if metric:` would silently
        pass for an absent field - the exact bug this type exists to prevent.
        """
        return self.value is not None

    @classmethod
    def missing(cls) -> "Metric":
        """An explicitly absent metric. Never `Metric(0)` - that is a claim."""
        return cls(value=None)

    #: Sentinel strings sources use to mean "no value".
    _ABSENT_STRINGS = frozenset({"", "-", "--", "---", "None", "nan", "NaN", "N/A", "n/a", "null"})

    @classmethod
    def of(
        cls,
        value: Any,
        period: Optional[str] = None,
        source: Optional[str] = None,
    ) -> "Metric":
        """
        Build a numeric Metric, coercing junk to absent rather than to a number.

        yfinance returns NaN, None, the string "None", a placeholder dash and
        occasionally a bare "-" depending on the field and the ticker. None of
        those are zero, and treating any of them as zero is exactly the mistake
        this class exists to stop.

        Text that is not a number is also treated as absent - reach for
        `of_text` when that is what the field actually holds.
        """
        if value is None:
            return cls.missing()

        if isinstance(value, bool):
            return cls.missing()
        if isinstance(value, str):
            text = value.strip().replace(",", "")
            if text in cls._ABSENT_STRINGS:
                return cls.missing()
            try:
                value = float(text)
            except ValueError:
                return cls.missing()
        try:
            number = float(value)
        except (TypeError, ValueError):
            return cls.missing()
        # NaN and infinities are not measurements.
        if number != number or number in (float("inf"), float("-inf")):
            return cls.missing()
        return cls(value=number, period=period, source=source)

    @classmethod
    def of_text(
        cls,
        value: Any,
        period: Optional[str] = None,
        source: Optional[str] = None,
        max_length: int = 2000,
    ) -> "Metric":
        """
        Build a text Metric (sector, industry, business summary).

        Empty strings and the same placeholder set as `of()` become MISSING.
        Long text is truncated rather than dropped, because a truncated
        description is still informative while a missing one tells the user
        nothing at all.
        """
        if value is None or isinstance(value, (bool, int, float)):
            return cls.missing()
        if not isinstance(value, str):
            return cls.missing()
        text = value.strip()
        if text in cls._ABSENT_STRINGS:
            return cls.missing()
        if len(text) > max_length:
            text = text[: max_length - 1].rstrip() + "…"
        return cls(value=text, period=period, source=source)

    def __float__(self) -> float:
        """Only meaningful once `available` has been checked."""
        if self.value is None:
            raise ValueError("Metric has no value - check .available first")
        return self.value

    def as_dict(self) -> dict:
        """
        Plain dict form, for the disk cache and the JSON API.

        Always includes `value`, including when it is None. A consumer must be
        able to tell "the field is absent" from "the field was dropped from the
        payload", and silently omitting the key would make an absent metric
        indistinguishable from a metric NEXUS does not track.
        """
        return {"value": self.value, "period": self.period, "source": self.source}


MISSING = Metric.missing()
"""Shorthand for the absent case: `price_change_pct = MISSING`."""


# ---------------------------------------------------------------------------
# Quote - the latest available price for one instrument
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Quote:
    """
    A snapshot price.

    `price` is required; everything else is optional because different sources
    populate different fields. `as_of` records WHEN the price was true, which
    on a closed market is hours ago - the UI must show that rather than imply
    the price is live.
    """

    symbol: str
    exchange: str
    price: float
    currency: str = "INR"

    previous_close: Optional[float] = None
    day_open: Optional[float] = None
    day_high: Optional[float] = None
    day_low: Optional[float] = None
    volume: Optional[float] = None

    as_of: Optional[str] = None
    market_state: Optional[str] = None   # OPEN / CLOSED / PRE / POST
    source: Optional[str] = None
    is_stale: bool = False               # served from cache past its TTL

    # -- derived, computed rather than stored -----------------------------
    # Derived so they can never disagree with `price` or `previous_close`.
    @property
    def change(self) -> Optional[float]:
        """Absolute change from previous close, or None if unknown."""
        if self.previous_close is None:
            return None
        return self.price - self.previous_close

    @property
    def change_pct(self) -> Optional[float]:
        """Percentage change from previous close, or None if unknown."""
        change = self.change
        if change is None or not self.previous_close:
            return None
        return change / self.previous_close * 100.0

    @property
    def gap_pct(self) -> Optional[float]:
        """
        Gap between previous close and today's open, when known.

        Relevant to jobbing and intraday: a large positive gap that fails to
        hold often marks a trapped-long opening, though it is context and
        never a signal on its own.
        """
        if self.day_open is None or not self.previous_close:
            return None
        return (self.day_open - self.previous_close) / self.previous_close * 100.0

    @property
    def is_market_open(self) -> bool:
        return (self.market_state or "").upper() == "OPEN"


# ---------------------------------------------------------------------------
# Fundamentals
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Fundamentals:
    """
    Financial figures for one company.

    Every field is a `Metric`, so "we do not know" is a first-class answer that
    is impossible to confuse with zero.

    Flows (revenue, profit, cash flow) carry a `period`. Stocks and ratios
    (EPS, margins, ROE, debt/equity) are point-in-time or trailing and are
    labelled as such. Mixing the two without labels is how people end up
    comparing a quarterly revenue against an annual one.
    """

    symbol: str
    exchange: str

    # --- Size and growth ---
    revenue: Metric = field(default_factory=Metric.missing)
    revenue_growth_pct: Metric = field(default_factory=Metric.missing)
    net_profit: Metric = field(default_factory=Metric.missing)
    profit_growth_pct: Metric = field(default_factory=Metric.missing)
    eps: Metric = field(default_factory=Metric.missing)

    # --- Valuation ---
    pe_ratio: Metric = field(default_factory=Metric.missing)
    pb_ratio: Metric = field(default_factory=Metric.missing)
    dividend_yield_pct: Metric = field(default_factory=Metric.missing)
    market_cap: Metric = field(default_factory=Metric.missing)

    # --- Profitability ---
    roe_pct: Metric = field(default_factory=Metric.missing)
    roce_pct: Metric = field(default_factory=Metric.missing)
    operating_margin_pct: Metric = field(default_factory=Metric.missing)
    net_margin_pct: Metric = field(default_factory=Metric.missing)

    # --- Balance sheet ---
    debt_to_equity: Metric = field(default_factory=Metric.missing)
    total_debt: Metric = field(default_factory=Metric.missing)

    # --- Cash generation ---
    operating_cash_flow: Metric = field(default_factory=Metric.missing)
    free_cash_flow: Metric = field(default_factory=Metric.missing)

    # --- Descriptive ---
    sector: Metric = field(default_factory=Metric.missing)
    industry: Metric = field(default_factory=Metric.missing)
    long_business_summary: Metric = field(default_factory=Metric.missing)

    source: Optional[str] = None
    fetched_at: Optional[str] = None

    def available_fields(self) -> list[str]:
        """Names of every metric that holds a real number."""
        return [f.name for f in fields(self) if isinstance(getattr(self, f.name), Metric) and getattr(self, f.name).available]

    def missing_fields(self) -> list[str]:
        """
        Names of every metric the source did not supply.

        This list is what the UI renders as "Missing information". It is the
        opposite of an error: a company with no dividend data is a normal
        situation, and the correct response is to say so rather than to show a
        zero yield that implies a deliberate policy of retaining all earnings.
        """
        return [f.name for f in fields(self) if isinstance(getattr(self, f.name), Metric) and not getattr(self, f.name).available]

    def coverage_pct(self) -> float:
        """
        Share of known metrics that are actually available, 0-100.

        This is a data-quality score, not a quality score. A low number means
        "we cannot analyse this properly", and the analysis modules use it to
        refuse to draw conclusions rather than to draw thin ones.
        """
        total = len(self.available_fields()) + len(self.missing_fields())
        return (len(self.available_fields()) / total * 100.0) if total else 0.0

    def value_of(self, name: str) -> Optional[Union[float, str]]:
        """Read one metric by name, returning None when absent."""
        metric = getattr(self, name, None)
        if isinstance(metric, Metric):
            return metric.value
        return None

    def __iter__(self) -> Iterator[tuple[str, Metric]]:
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, Metric):
                yield f.name, value


# ---------------------------------------------------------------------------
# Market context
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class IndexSnapshot:
    """One benchmark index - NIFTY, SENSEX or a sector index."""

    symbol: str
    name: str
    last: Optional[float] = None
    change_pct: Optional[float] = None
    trend: Optional[str] = None   # bullish / bearish / sideways / insufficient data
    as_of: Optional[str] = None


@dataclass(frozen=True)
class MarketContext:
    """
    The state of the broader market, so a stock signal is never read in a vacuum.

    `notes` carries anything the provider could not establish - a missing index,
    a stale feed, a holiday. The UI shows these rather than quietly rendering a
    confident-looking context built on partial data.
    """

    indices: dict[str, IndexSnapshot] = field(default_factory=dict)
    volatility: Optional[str] = None   # low / normal / high / insufficient data
    as_of: Optional[str] = None
    source: Optional[str] = None
    notes: list[str] = field(default_factory=list)

    def get(self, symbol: str) -> Optional[IndexSnapshot]:
        return self.indices.get(symbol.upper())

    @property
    def is_usable(self) -> bool:
        """True when at least one index has a usable trend reading."""
        return any(s.trend for s in self.indices.values())