"""
YFINANCE PROVIDER
=================
The first concrete MarketDataProvider, and deliberately the only file in the
project that knows yfinance exists.

WHY YFINANCE, AND WITH WHAT EXPECTATIONS
----------------------------------------
It is pure Python, installs with prebuilt wheels, needs no API key, and covers
NSE (.NS), BSE (.BO), NIFTY and SENSEX. On a 4 GB machine with no GPU that is
the right trade-off.

It is also an unofficial scrape, which means:
  * it is rate-limited and will occasionally refuse,
  * it returns MultiIndex columns in some versions and flat in others,
  * `info` is slow and frequently omits fields for Indian tickers,
  * intraday history is capped (60 days for 1-minute bars),
  * it can change shape without warning.

None of that is a reason to reject it. It IS a reason to hide it behind
`MarketDataProvider` and to normalise its quirks here, in one place, so the
analysis engine never sees any of it.

WHAT THIS MODULE DELIBERATELY DOES NOT DO
------------------------------------------
It does not fill gaps. No forward-filling, no interpolation, no substituting a
previous close for a missing bar. A gap in the data stays a gap, because a
fabricated bar turns every indicator computed downstream into fiction.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

import pandas as pd

import config as cfg
from data.cache import get_cache
from data.errors import (
    DataUnavailable,
    InvalidSymbol,
    NetworkUnavailable,
    OfflineMode,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
)
from data.models import Fundamentals, IndexSnapshot, MarketContext, Metric, Quote
from data.provider import Capabilities, MarketDataProvider
from data.symbols import EXCHANGE_NSE, INDEX_ALIASES, describe_symbol

IST = ZoneInfo("Asia/Kolkata")

# Default benchmark set for market context: NIFTY 50 and SENSEX, because a
# signal read against only one of them is a weaker read.
DEFAULT_CONTEXT_INDICES = ["NIFTY", "SENSEX"]

# A genuine yfinance `info` payload for a listed equity carries well over a
# hundred keys. When the upstream symbol does not exist, yfinance logs a 404 and
# returns a stub of one or two None-valued keys instead of raising. Anything
# below this count is treated as "no record", never as "a company with no data".
_MIN_INFO_KEYS = 20


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ist_now() -> datetime:
    return datetime.now(IST)


def session_state(now: datetime | None = None) -> str:
    """
    Best-effort NSE session state from the local clock.

    HONESTY NOTE, and it matters:
        This knows about the trading *hours* (09:15-15:30 IST) and weekends.
        It does NOT know about exchange holidays, because no free source
        publishes a reliable calendar without another API call. On a holiday
        this will confidently say OPEN between 09:15 and 15:30.

        That is documented rather than hidden, because the alternative -
        reporting "unknown" all day - is less useful and no more honest. A paid
        feed with a holiday calendar becomes a drop-in replacement for this
        function and nothing else.
    """
    now = now or _ist_now()
    if now.weekday() >= 5:                       # Saturday, Sunday
        return "CLOSED"
    minutes = now.hour * 60 + now.minute
    open_min = int(cfg.MARKET_OPEN[:2]) * 60 + int(cfg.MARKET_OPEN[3:])
    close_min = int(cfg.MARKET_CLOSE[:2]) * 60 + int(cfg.MARKET_CLOSE[3:])
    if open_min <= minutes < close_min:
        return "OPEN"
    return "CLOSED"


def _is_true(value: Any) -> Optional[bool]:
    """yfinance mixes bool, 1/0, "yes"/"no" and None. Normalise or admit defeat."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "y", "1"):
            return True
        if low in ("false", "no", "n", "0"):
            return False
    return None


from data.providers import register_provider


@register_provider
class YFinanceProvider(MarketDataProvider):
    """Market data via yfinance. See the module docstring for its limits."""

    name = "yfinance"

    capabilities = Capabilities(
        quotes="yes",
        daily_history="yes",
        intraday_history="yes",
        # "partial", not "yes". yfinance populates most of these for large
        # caps and returns None for plenty of mid-caps. Downgrading the claim
        # here is what stops the analysis engine from treating a None as a zero.
        fundamentals="partial",
        indices="yes",
        intraday_lookback_days=60,
        notes=(
            "Unofficial source. Rate-limited, occasionally incomplete. Fundamentals "
            "are patchy for Indian tickers. No exchange holiday calendar."
        ),
    )

    def __init__(self, cache=None, offline: bool | None = None):
        self._cache = cache if cache is not None else get_cache()
        self._offline = cfg.OFFLINE_MODE if offline is None else offline
        self._yf = None    # imported lazily; see _lib()

    # ------------------------------------------------------------------
    # Infrastructure
    # ------------------------------------------------------------------
    def _lib(self):
        """
        Import yfinance on first use, not at module import.

        Two reasons, both about this machine: the import costs roughly a second
        and about 95 MB resident including numpy and pandas, and the test suite
        must be able to exercise the contract without paying for a library it
        mocks out.
        """
        if self._yf is not None:
            return self._yf
        try:
            import yfinance  # noqa: PLC0415
        except ImportError as exc:
            raise ProviderUnavailable(
                "The yfinance package is not installed.",
                hint="Run: .\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt",
            ) from exc
        self._yf = yfinance
        return yfinance

    def _guard_offline(self, what: str) -> None:
        if self._offline:
            raise OfflineMode(
                f"Offline mode is on, so {what} cannot be fetched.",
                hint="Set NEXUS_OFFLINE=0, or rely on cached data.",
            )

    def _retry(self, what: str, action: Callable[[], Any], *, symbol: str | None = None) -> Any:
        """
        Run a network call with bounded retries.

        Two classes of failure, treated differently on purpose:

          * Transient - the network dropped, the source is throttling us.
            Worth retrying. Losing connectivity for ten seconds should not lose
            the user their analysis. Backoff grows linearly with the attempt
            number, and the attempt count is deliberately small: on a slow
            connection a long retry loop is indistinguishable from a hang, and
            hammering a rate-limited source makes the limit worse.

          * Permanent - an invalid symbol, an unsatisfiable request. Retrying
            cannot help. It only burns the source's quota and delays the
            message the user actually needs to see, so it propagates at once.

        Each exception is re-raised with a bare `raise`, which re-raises the
        active exception. Naming it (`except X as exc: raise exc`) does not
        work here: Python unbinds `exc` at the end of the first except block,
        so a later clause referring to it would raise UnboundLocalError instead
        of the real error - a confusing failure while handling a failure.
        """
        attempts = cfg.PROVIDER_MAX_RETRIES + 1
        for attempt in range(1, attempts + 1):
            try:
                return action()
            except (NetworkUnavailable, RateLimited):
                if attempt >= attempts:
                    raise
                time.sleep(cfg.PROVIDER_RETRY_BACKOFF_SECONDS * attempt)
            except ProviderError:
                raise
        # Unreachable in practice: the loop either returns or raises.
        raise NetworkUnavailable(
            f"Could not fetch {what} after {attempts} attempts.",
            symbol=symbol,
            hint="Check your internet connection and try again.",
        )

    @staticmethod
    def _translate(exc: Exception, symbol: str, what: str):
        """
        Map a third-party exception onto a typed ProviderError.

        yfinance raises a wide and shifting variety - curl_cffi errors,
        requests errors, JSONDecodeError, bare KeyError. Anything unrecognised
        becomes NetworkUnavailable rather than escaping as a raw traceback,
        because an unhandled exception must never take the application down.
        """
        name = type(exc).__name__
        text = f"{name}: {exc}"

        # Rate limiting, by either of the names yfinance has used.
        if "RateLimit" in name or "429" in text:
            return RateLimited(
                "The data source is rate-limiting requests.",
                symbol=symbol,
                hint="Wait a moment, or use cached data. Repeated calls will make it worse.",
            )
        if isinstance(exc, (ConnectionError, TimeoutError)) or any(
            marker in name for marker in ("Connect", "Timeout", "SSLError", "ProxyError", "HTTPError")
        ):
            return NetworkUnavailable(
                f"Could not reach the data source while fetching {what}.",
                symbol=symbol,
                hint="Check your internet connection and try again.",
            )
        if "JSONDecode" in name:
            return NetworkUnavailable(
                f"The data source returned an unreadable response for {what}.",
                symbol=symbol,
                hint="This is usually a temporary upstream problem. Try again shortly.",
            )
        if isinstance(exc, KeyError):
            return InvalidSymbol(f"The data source does not recognise {symbol!r}.", symbol=symbol)
        return NetworkUnavailable(
            f"Unexpected failure while fetching {what} ({text}).",
            symbol=symbol,
            hint="This has been reported as a network problem so the app can continue.",
        )

    # ------------------------------------------------------------------
    # Column normalisation
    # ------------------------------------------------------------------
    @staticmethod
    def _normalise_frame(df: pd.DataFrame) -> pd.DataFrame:
        """
        Flatten yfinance's column shapes into a predictable OHLCV frame.

        Depending on version and call style, yfinance returns either flat
        columns or a two-level MultiIndex of (Price, Ticker). Downstream code
        should never have to care, so that difference is erased here.
        """
        if df is None or df.empty:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

        if isinstance(df.columns, pd.MultiIndex):
            # Level 0 carries the price field name; level 1 the ticker.
            df = df.copy()
            df.columns = [str(level[0]).strip().lower() for level in df.columns]

        out = df.copy()
        out.columns = [str(c).strip().lower().replace(" ", "_") for c in out.columns]
        # yfinance labels the adjusted close several ways across versions.
        for alias in ("adj_close", "adjclose", "adjusted_close"):
            if alias in out.columns and "close" in out.columns:
                out = out.drop(columns=[alias])

        keep = [c for c in ("open", "high", "low", "close", "volume") if c in out.columns]
        out = out[keep]

        if not isinstance(out.index, pd.DatetimeIndex):
            try:
                out.index = pd.to_datetime(out.index)
            except (TypeError, ValueError):
                pass
        if isinstance(out.index, pd.DatetimeIndex):
            out = out.sort_index()
            # Duplicate timestamps happen around index rebalances. Keeping the
            # last is the convention; keeping both would double-count a bar.
            out = out[~out.index.duplicated(keep="last")]

        out = out.dropna(how="all")

        # `how="all"` only removes a row when EVERY field is missing. The source
        # also produces a half-written session row: all four prices absent but
        # volume present. Observed live on RELIANCE for 2026-10-02, and it
        # survived this filter and was served onward as a bar with no price.
        #
        # A row with no close is not a price bar. It cannot be drawn, cannot feed
        # an indicator and cannot be traded, so it is dropped HERE, at the point
        # the defect enters, instead of in each consumer that happens to see it.
        # Cleaning it in the chart endpoint alone was not enough: the analysis and
        # probability paths read the frame directly and were refusing to work on a
        # history that was one row short for no good reason.
        #
        # Deliberately `subset=["close"]` rather than another blanket dropna: a bar
        # that has a price but no volume is still a valid price bar and is kept.
        # Rows are dropped, never forward-filled - filling would invent a price for
        # a session that never reported one.
        if "close" in out.columns:
            out = out.dropna(subset=["close"])

        return out

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------
    def get_history(
        self,
        symbol: str,
        exchange: str = EXCHANGE_NSE,
        interval: str = "1d",
        period: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        described = describe_symbol(symbol, exchange)
        target = described["provider_symbol"]
        ticker = described["ticker"]

        if interval not in cfg.INTERVALS_SUPPORTED:
            raise DataUnavailable(
                f"Unsupported bar interval {interval!r}.",
                symbol=ticker,
                hint=f"Supported intervals: {', '.join(cfg.INTERVALS_SUPPORTED)}.",
            )

        # A year of 5-minute bars is ~24,000 rows per symbol and is the fastest
        # way to pagefile this machine. Refuse rather than try.
        intraday = interval in cfg.MAX_INTRADAY_INTERVALS
        if intraday and period in ("10y", "5y", "2y", "1y", "max"):
            raise DataUnavailable(
                f"Intraday bars ({interval}) are only available for the last "
                f"{cfg.MAX_INTRADAY_HISTORY_DAYS} days.",
                symbol=ticker,
                hint="Use a daily interval for multi-year analysis.",
            )

        if period is None and start is None:
            period = "1y" if not intraday else "5d"

        key = self._cache.make_key(
            "history", provider=self.name, sym=target, interval=interval,
            period=period, start=start, end=end,
        )
        # Historical daily bars barely move within an hour; intraday bars move
        # constantly and deserve a much shorter life.
        ttl = cfg.CACHE_TTL_HISTORY_INTRADAY if intraday else cfg.CACHE_TTL_HISTORY_DAILY

        cached, _, stale = self._cache.get_frame(key, ttl, allow_stale=bool(self._offline))
        if cached is not None and not cached.empty:
            return cached

        self._guard_offline(f"history for {ticker}")
        if self._offline and cached is not None:
            return cached

        yf = self._lib()

        def fetch() -> pd.DataFrame:
            try:
                handle = yf.Ticker(target)
                raw = handle.history(
                    period=period, interval=interval, start=start, end=end,
                    # auto_adjust rescales for splits and dividends while
                    # leaving the most recent bar at its true traded price, so
                    # indicators stay continuous across a split without ever
                    # reporting today's price wrongly.
                    auto_adjust=True, actions=False, raise_errors=False,
                )
            except Exception as exc:  # noqa: BLE001 - translated immediately
                raise self._translate(exc, ticker, "historical data")
            return self._normalise_frame(raw)

        frame = self._retry(f"history for {ticker}", fetch, symbol=ticker)

        if frame is None or frame.empty or "close" not in frame.columns:
            raise DataUnavailable(
                f"No historical data is available for {ticker} on {described['exchange']}.",
                symbol=ticker,
                hint="Check the symbol, or try a longer period. Freshly listed symbols "
                     "have little history.",
            )

        self._cache.set_frame(key, frame)
        return frame

    # ------------------------------------------------------------------
    # Quote
    # ------------------------------------------------------------------
    def get_quote(self, symbol: str, exchange: str = EXCHANGE_NSE) -> Quote:
        described = describe_symbol(symbol, exchange)
        target = described["provider_symbol"]
        ticker = described["ticker"]

        key = self._cache.make_key("quote", provider=self.name, sym=target)
        cached, age, stale = self._cache.get(
            key, cfg.CACHE_TTL_QUOTE, allow_stale=bool(self._offline)
        )
        if cached is not None:
            return self._quote_from_cache(cached, stale or age > cfg.CACHE_TTL_QUOTE)

        self._guard_offline(f"the quote for {ticker}")

        yf = self._lib()

        def fetch() -> dict:
            try:
                handle = yf.Ticker(target)
                # fast_info is markedly cheaper than .info. It is used first
                # because a quote needs six numbers, not two hundred.
                fast = {}
                try:
                    fi = handle.fast_info
                    for attr, field in (
                        ("last_price", "price"), ("previous_close", "previous_close"),
                        ("open", "day_open"), ("day_high", "day_high"),
                        ("day_low", "day_low"), ("last_volume", "volume"),
                    ):
                        try:
                            value = getattr(fi, attr, None)
                            if value is not None:
                                fast[field] = float(value)
                        except (TypeError, ValueError):
                            continue
                except Exception:  # noqa: BLE001 - fall through to history
                    fast = {}

                if "price" not in fast:
                    # Slow path: last two daily bars give price and previous close.
                    hist = self.get_history(ticker, exchange, interval="1d", period="5d")
                    if len(hist) >= 2:
                        fast["price"] = float(hist["close"].iloc[-1])
                        fast["previous_close"] = float(hist["close"].iloc[-2])
                        fast.setdefault("day_high", float(hist["high"].iloc[-1]))
                        fast.setdefault("day_low", float(hist["low"].iloc[-1]))
                        fast.setdefault("volume", float(hist["volume"].iloc[-1]))
                        fast.setdefault("day_open", float(hist["open"].iloc[-1]))
                    elif len(hist) == 1:
                        fast["price"] = float(hist["close"].iloc[-1])
                return fast
            except ProviderError:
                # A bare `raise` re-raises the active exception. This clause used to
                # say `raise exc`, which is not just redundant - it is a different
                # bug. Python unbinds the name `exc` at the end of the first except
                # block, and there is no `as exc` on THIS clause to rebind it, so
                # referring to it here raised
                #
                #     UnboundLocalError: cannot access local variable 'exc'
                #
                # instead of the real error. The user's request for a stock with no
                # data therefore died as a 500 "NEXUS hit an unexpected error" rather
                # than the honest DATA UNAVAILABLE the provider had already built.
                # `_retry`'s docstring above documents this exact hazard; this call
                # site had violated it.
                raise
            except Exception as exc:  # noqa: BLE001
                raise self._translate(exc, ticker, "the quote")

        data = self._retry(f"the quote for {ticker}", fetch, symbol=ticker)

        if not data or not data.get("price"):
            raise DataUnavailable(
                f"No current price is available for {ticker} on {described['exchange']}.",
                symbol=ticker,
                hint="The symbol may be delisted, or the source may be temporarily unable "
                     "to serve it. Check the spelling.",
            )

        data["as_of"] = _utc_now_iso()
        data["market_state"] = session_state()
        data["source"] = self.name
        self._cache.set(key, data)
        return self._quote_from_cache(data, False)

    def _quote_from_cache(self, data: dict, is_stale: bool) -> Quote:
        return Quote(
            symbol=str(data.get("symbol", "")),
            exchange=str(data.get("exchange", EXCHANGE_NSE)),
            price=float(data["price"]),
            currency=str(data.get("currency", "INR")),
            previous_close=_maybe_float(data.get("previous_close")),
            day_open=_maybe_float(data.get("day_open")),
            day_high=_maybe_float(data.get("day_high")),
            day_low=_maybe_float(data.get("day_low")),
            volume=_maybe_float(data.get("volume")),
            as_of=data.get("as_of"),
            market_state=data.get("market_state"),
            source=data.get("source", self.name),
            is_stale=is_stale,
        )

    # ------------------------------------------------------------------
    # Fundamentals
    # ------------------------------------------------------------------
    def get_fundamentals(self, symbol: str, exchange: str = EXCHANGE_NSE) -> Fundamentals:
        """
        Financial figures from yfinance's `info` dictionary.

        `info` is the single call that carries nearly every field NEXUS wants,
        but it is a slow, separate HTTP round trip and it is frequently
        incomplete for Indian tickers. Every field therefore goes through
        `Metric.of`, which converts yfinance's several flavours of "no data"
        into an explicit MISSING rather than a zero.

        A coverage of 0% is a valid, reportable answer: it means the source has
        nothing for this company, and the UI must say so instead of scoring the
        company on numbers nobody has.
        """
        described = describe_symbol(symbol, exchange)
        target = described["provider_symbol"]
        ticker = described["ticker"]

        if described["is_index"]:
            # An index has no revenue, no ROE and no balance sheet. Saying so
            # plainly is correct; returning zeros for a dozen equity metrics
            # would be nonsense dressed as data.
            return Fundamentals(
                symbol=ticker, exchange=described["exchange"],
                source=self.name, fetched_at=_utc_now_iso(),
                long_business_summary=Metric.of(
                    f"{ticker} is a market index, not a company. Company fundamentals "
                    "do not apply.",
                    source=self.name,
                ),
            )

        key = self._cache.make_key("fundamentals", provider=self.name, sym=target)
        cached, _, _ = self._cache.get(key, cfg.CACHE_TTL_FUNDAMENTALS)
        if cached is not None:
            return _fundamentals_from_cache(cached, ticker, described["exchange"])

        self._guard_offline(f"fundamentals for {ticker}")
        yf = self._lib()

        def fetch() -> dict:
            try:
                info = yf.Ticker(target).info
            except Exception as exc:  # noqa: BLE001
                raise self._translate(exc, ticker, "fundamentals")
            if not isinstance(info, dict):
                return {}

            # yfinance does not raise when the upstream symbol does not exist.
            # It writes the 404 to stderr and hands back a stub like
            # {"trailingPegRatio": None} - one key, no values. A real equity
            # payload has well over a hundred keys. Without this check an
            # invalid ticker produces a Fundamentals object that looks
            # legitimate and scores 0% coverage, which reads as "this company
            # has no published financials" instead of "this symbol is wrong".
            if len(info) < _MIN_INFO_KEYS:
                raise DataUnavailable(
                    f"The data source has no company record for {ticker} on {described['exchange']}.",
                    symbol=ticker,
                    hint="Check the spelling and the exchange. Some symbols change after a "
                         "merger, demerger or renaming.",
                )
            return info

        info = self._retry(f"fundamentals for {ticker}", fetch, symbol=ticker)

        data = {
            "symbol": ticker,
            "exchange": described["exchange"],
            "source": self.name,
            "fetched_at": _utc_now_iso(),
            "revenue": Metric.of(_pick(info, "totalRevenue", "revenue"), "TTM", self.name).as_dict(),
            "revenue_growth_pct": Metric.of(_pick(info, "revenueGrowth"), "TTM", self.name).as_dict(),
            "net_profit": Metric.of(_pick(info, "netIncomeToCommon"), "TTM", self.name).as_dict(),
            "profit_growth_pct": Metric.of(_pick(info, "earningsGrowth"), "TTM", self.name).as_dict(),
            "eps": Metric.of(_pick(info, "trailingEps"), "TTM", self.name).as_dict(),
            "pe_ratio": Metric.of(_pick(info, "trailingPE"), None, self.name).as_dict(),
            "pb_ratio": Metric.of(_pick(info, "priceToBook"), None, self.name).as_dict(),
            "dividend_yield_pct": Metric.of(_dividend_yield(info), None, self.name).as_dict(),
            "market_cap": Metric.of(_pick(info, "marketCap"), None, self.name).as_dict(),
            "roe_pct": Metric.of(_percent(_pick(info, "returnOnEquity")), None, self.name).as_dict(),
            # ROCE is deliberately NOT filled in from returnOnAssets.
            #
            # yfinance's `info` carries no return-on-capital figure for most
            # Indian tickers, and `returnOnAssets` - which does sometimes appear
            # - is a different ratio computed on total assets, not on capital
            # employed. Substituting one for the other would report a precise,
            # confident and wrong number, which is precisely what NEXUS must not
            # do. ROCE stays MISSING until a source actually supplies it.
            "roce_pct": Metric.missing().as_dict(),
            "operating_margin_pct": Metric.of(_percent(_pick(info, "operatingMargins")), None, self.name).as_dict(),
            "net_margin_pct": Metric.of(_percent(_pick(info, "profitMargins")), None, self.name).as_dict(),
            "debt_to_equity": Metric.of(_pick(info, "debtToEquity"), None, self.name).as_dict(),
            "total_debt": Metric.of(_pick(info, "totalDebt"), None, self.name).as_dict(),
            "operating_cash_flow": Metric.of(_pick(info, "operatingCashflow"), "TTM", self.name).as_dict(),
            "free_cash_flow": Metric.of(_pick(info, "freeCashflow"), "TTM", self.name).as_dict(),
            "sector": Metric.of_text(_pick(info, "sector"), source=self.name).as_dict(),
            "industry": Metric.of_text(_pick(info, "industry"), source=self.name).as_dict(),
            "long_business_summary": Metric.of_text(_pick(info, "longBusinessSummary"), source=self.name).as_dict(),
        }
        self._cache.set(key, data)
        return _fundamentals_from_cache(data, ticker, described["exchange"])

    # ------------------------------------------------------------------
    # Market context
    # ------------------------------------------------------------------
    def get_market_context(self, symbols: Optional[list[str]] = None) -> MarketContext:
        """
        Fetch benchmark indices and derive a coarse trend for each.

        Trend comes from price relative to its own 50-day and 200-day moving
        averages: above both is bullish, below both is bearish, mixed is
        sideways. That is a deliberately blunt instrument. It is enough to tell
        a user whether a stock's signal is being made into a tailwind or a
        headwind, which is all this is for.
        """
        wanted = symbols or DEFAULT_CONTEXT_INDICES
        # self._cache, NOT the shared get_cache(). Every other method here uses
        # the injected cache, and mixing the two would let a provider built with
        # a private cache silently read and write the global one - which is how
        # an isolated instance ends up serving another instance's data.
        cache = self._cache
        key = cache.make_key("context", provider=self.name, syms=",".join(sorted(wanted)))
        cached, _, _ = cache.get(key, cfg.CACHE_TTL_MARKET_CONTEXT, allow_stale=True)
        if cached is not None:
            return _context_from_cache(cached)

        if self._offline:
            # Offline with nothing cached is a legitimate state: say so rather
            # than failing the whole request.
            return MarketContext(
                indices={}, source=self.name, as_of=_utc_now_iso(),
                notes=["Offline mode is on and no market context is cached yet."],
            )

        snapshots: dict[str, IndexSnapshot] = {}
        notes: list[str] = []

        for alias in wanted:
            entry = INDEX_ALIASES.get(str(alias).strip().upper())
            if entry is None:
                notes.append(f"{alias!r} is not a recognised index; skipped.")
                continue
            name, target = entry
            try:
                frame = self.get_history(alias, interval="1d", period="1y")
            except Exception as exc:  # noqa: BLE001 - one missing index is not fatal
                notes.append(f"Could not read {name}: {_short(exc)}")
                continue

            if frame is None or frame.empty or "close" not in frame.columns:
                notes.append(f"No data returned for {name}.")
                continue

            last = float(frame["close"].iloc[-1])
            prev = float(frame["close"].iloc[-2]) if len(frame) > 1 else None
            snapshots[alias] = IndexSnapshot(
                symbol=alias,
                name=name,
                last=last,
                change_pct=((last - prev) / prev * 100.0) if prev else None,
                trend=_trend_from_frame(frame),
                as_of=str(frame.index[-1]),
            )

        context = MarketContext(
            indices=snapshots, source=self.name, as_of=_utc_now_iso(), notes=notes
        )
        cache.set(key, {
            "as_of": context.as_of, "source": context.source, "notes": context.notes,
            "indices": {
                k: {
                    "symbol": v.symbol, "name": v.name, "last": v.last,
                    "change_pct": v.change_pct, "trend": v.trend, "as_of": v.as_of,
                } for k, v in snapshots.items()
            },
        })
        return context

    def is_market_open(self) -> Optional[bool]:
        """Clock-derived. Weekends are certain; exchange holidays are not known."""
        return session_state() == "OPEN"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _maybe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        number = float(value)
        return None if number != number else number
    except (TypeError, ValueError):
        return None


def _pick(info: dict, *keys: str) -> Any:
    """First present, non-None key from yfinance's info dict."""
    for key in keys:
        if key in info and info[key] is not None:
            return info[key]
    return None


def _percent(value: Any) -> Optional[float]:
    """
    Convert a ratio the source states as a FRACTION into a percent.

    Applies to `profitMargins`, `operatingMargins`, `earningsGrowth` and
    `revenueGrowth`, which yfinance reports as 0.0661 meaning 6.61%. Verified
    against RELIANCE: net margin 0.0661 on a net profit of Rs 74,727 crore and
    revenue of Rs 1,129,605 crore.

    Do NOT use this for `dividendYield`, which is already a percentage - see
    `_pct_already`. Mixing the two up is a 100x error.
    """
    number = _maybe_float(value)
    return None if number is None else number * 100.0


def _dividend_yield(info: dict) -> Optional[float]:
    """
    Dividend yield in percent, preferring the field whose unit we know.

    Order matters:
      1. `dividendYield`        - a percentage in yfinance 1.7. Trusted.
      2. `trailingAnnualDividendYield` - a FRACTION in the same payload.
                                 Converted, and only used as a fallback.

    The two fields disagree by a factor of 100 and use opposite conventions in
    the same dict, so the unit is stated here once rather than guessed per
    value. A company with no dividend returns None from both, which is
    reported as MISSING - not as a 0% yield implying a deliberate policy of
    retaining all earnings.
    """
    value = _pick(info, "dividendYield")
    if value is not None:
        return _pct_already(value)
    return _percent(_pick(info, "trailingAnnualDividendYield"))


def _pct_already(value: Any) -> Optional[float]:
    """
    Pass a value through unchanged because the source already reports percent.

    yfinance 1.7's `dividendYield` is a PERCENTAGE, not a fraction. Verified
    against real prices: ITC 6.25 with a Rs 16 dividend on a ~Rs 256 stock,
    ONGC 6.52, TCS 3.13, RELIANCE 0.51.

    This is worth being pedantic about, because the two neighbouring fields
    disagree - `trailingAnnualDividendYield` for TCS is 0.0317, a true fraction
    - and older yfinance versions reported `dividendYield` as a fraction too. A
    "is it above 1?" heuristic silently turns RELIANCE's 0.51% into 51%: a 100x
    error that looks like a spectacular yield rather than a bug. So the unit is
    stated per field, never guessed.
    """
    return _maybe_float(value)


def _trend_from_frame(frame: pd.DataFrame) -> str:
    """
    Coarse trend from moving-average structure.

    Returns one of: bullish, bearish, sideways, insufficient data.
    """
    if frame is None or len(frame) < 50 or "close" not in frame.columns:
        return "insufficient data"
    close = frame["close"]
    last = float(close.iloc[-1])
    ma50 = float(close.rolling(50, min_periods=50).mean().iloc[-1])
    if len(close) >= 200:
        ma200 = float(close.rolling(200, min_periods=200).mean().iloc[-1])
    else:
        return "bullish" if last > ma50 else "bearish"
    if last > ma50 > ma200:
        return "bullish"
    if last < ma50 < ma200:
        return "bearish"
    return "sideways"


def _short(exc: Exception) -> str:
    message = getattr(exc, "message", None) or str(exc)
    return message.split(".")[0][:120]


def _fundamentals_from_cache(payload: dict, symbol: str, exchange: str) -> Fundamentals:
    """Rebuild a Fundamentals from its cached dict, preserving MISSING fields."""
    fields: dict[str, Any] = {}
    for key, value in payload.items():
        if isinstance(value, dict) and "value" in value:
            fields[key] = Metric(
                value=value.get("value"),
                period=value.get("period"),
                source=value.get("source"),
            )
        elif key not in ("symbol", "exchange", "source", "fetched_at"):
            fields[key] = Metric.of(value)
    return Fundamentals(symbol=symbol, exchange=exchange, **fields)


def _context_from_cache(payload: dict) -> MarketContext:
    indices = {
        alias: IndexSnapshot(
            symbol=blob.get("symbol", alias), name=blob.get("name", alias),
            last=blob.get("last"), change_pct=blob.get("change_pct"),
            trend=blob.get("trend"), as_of=blob.get("as_of"),
        )
        for alias, blob in (payload.get("indices") or {}).items()
    }
    return MarketContext(
        indices=indices, as_of=payload.get("as_of"), source=payload.get("source"),
        notes=list(payload.get("notes") or []),
    )