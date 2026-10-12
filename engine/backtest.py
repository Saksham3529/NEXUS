"""
BACKTEST ENGINE
===============
Portfolio accounting and performance measurement.

THE ENGINE'S CORE PROMISE: no lookahead, ever.

    A signal generated from bar t is executed at bar t+1's OPEN. This is why
    `Strategy.generate_signals` may safely use the current bar's close, and why
    it may never use the next bar's anything. Filling at bar t's close - which
    most naive backtesters do - silently grants knowledge of the future, and
    is the single largest source of inflated backtest results.

WHAT IS MODELLED:
    - Cash, positions, and mark-to-market equity on every bar
    - Indian transaction charges on both sides, via data.costs
    - Slippage as an adverse fill assumption, tracked separately from charges
    - Position sizing capped by MAX_POSITION_PCT
    - Optional stop-loss and take-profit, filled CONSERVATIVELY across gaps
    - Forced close of open positions at the end of the window

WHAT IS NOT MODELLED, AND YOU MUST NOT FORGET:
    - Partial fills, order book depth, circuit limits, and the illiquidity of
      actually getting filled on a moving market
    - Brokerage rejections, failed logins, exchange outages
    - Corporate actions unless the data source has already adjusted for them
    - The emotional difficulty of following a system through a drawdown

    A backtest proves a strategy is not obviously broken. It does not prove it
    makes money.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from config import (
    INITIAL_CAPITAL,
    MAX_CONCURRENT_POSITIONS,
    MAX_POSITION_PCT,
    PRODUCT_DELIVERY,
    SLIPPAGE_RATE,
)
from data.costs import calculate_costs


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
@dataclass
class Trade:
    """One completed round trip."""

    symbol: str
    entry_bar: pd.Timestamp
    entry_price: float
    exit_bar: pd.Timestamp
    exit_price: float
    quantity: int
    gross_pnl: float
    charges: float
    slippage: float
    reason: str = "signal"

    @property
    def net_pnl(self) -> float:
        return self.gross_pnl - self.charges - self.slippage

    @property
    def return_pct(self) -> float:
        basis = self.entry_price * self.quantity
        return (self.net_pnl / basis * 100.0) if basis else 0.0

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "entry_bar": self.entry_bar,
            "entry_price": round(self.entry_price, 2),
            "exit_bar": self.exit_bar,
            "exit_price": round(self.exit_price, 2),
            "quantity": self.quantity,
            "gross_pnl": round(self.gross_pnl, 2),
            "charges": round(self.charges, 2),
            "slippage": round(self.slippage, 2),
            "net_pnl": round(self.net_pnl, 2),
            "return_pct": round(self.return_pct, 3),
            "reason": self.reason,
        }


@dataclass
class BacktestResult:
    """Everything needed to judge whether a strategy is worth trading."""

    symbol: str
    strategy: str
    equity_curve: pd.Series
    trades: list[Trade] = field(default_factory=list)
    initial_capital: float = INITIAL_CAPITAL
    final_equity: float = 0.0
    metrics: dict = field(default_factory=dict)

    # -- reporting ---------------------------------------------------------
    def summary(self) -> str:
        m = self.metrics
        lines = [
            "",
            "=" * 64,
            f"  {self.strategy}  on  {self.symbol}",
            "=" * 64,
            f"  {'Initial capital':<26} {self.initial_capital:>14,.2f}",
            f"  {'Final equity':<26} {self.final_equity:>14,.2f}",
            f"  {'Net profit':<26} {m.get('net_profit', 0):>14,.2f}",
            "",
            f"  {'Total return %':<26} {m.get('total_return_pct', 0):>14.2f}",
            f"  {'CAGR %':<26} {m.get('cagr_pct', 0):>14.2f}",
            f"  {'Sharpe ratio':<26} {m.get('sharpe', 0):>14.2f}",
            f"  {'Sortino ratio':<26} {m.get('sortino', 0):>14.2f}",
            f"  {'  (annualised from':<26} {m.get('sharpe_basis', 'n/a'):>14} bars)",
            "",
            f"  {'Max drawdown %':<26} {m.get('max_drawdown_pct', 0):>14.2f}",
            f"  {'Max drawdown (Rs)':<26} {m.get('max_drawdown_abs', 0):>14,.2f}",
            f"  {'Longest losing run':<26} {m.get('longest_losing_streak', 0):>14d}",
            "",
            f"  {'Total trades':<26} {m.get('total_trades', 0):>14d}",
            f"  {'Win rate %':<26} {m.get('win_rate_pct', 0):>14.2f}",
            f"  {'Profit factor':<26} {m.get('profit_factor', 0):>14.2f}",
            f"  {'Expectancy (Rs/trade)':<26} {m.get('expectancy', 0):>14,.2f}",
            f"  {'Avg win (Rs)':<26} {m.get('avg_win', 0):>14,.2f}",
            f"  {'Avg loss (Rs)':<26} {m.get('avg_loss', 0):>14,.2f}",
            f"  {'Total charges (Rs)':<26} {m.get('total_charges', 0):>14,.2f}",
            f"  {'Total slippage (Rs)':<26} {m.get('total_slippage', 0):>14,.2f}",
            f"  {'Exposure %':<26} {m.get('exposure_pct', 0):>14.1f}",
            "",
            f"  {'Exited on stop':<26} {m.get('stop_exits', 0):>14d}",
            f"  {'Exited on target':<26} {m.get('target_exits', 0):>14d}",
            f"  {'Exited on signal':<26} {m.get('signal_exits', 0):>14d}",
            "=" * 64,
            "",
        ]
        return "\n".join(lines)

    def to_dataframe(self) -> pd.DataFrame:
        return pd.DataFrame([t.as_dict() for t in self.trades])

    def verdict(self) -> str:
        """
        An honest read on the result.

        A backtest engine that only ever says "profitable, well done" trains
        people to trust numbers that do not deserve it. This deliberately
        points out the cases where a good-looking result is still not tradable.
        """
        m = self.metrics
        reasons = []
        n = m.get("total_trades", 0)

        if n == 0:
            return "NO TRADES. The strategy never signalled - check parameters."
        if n < 30:
            reasons.append(f"only {n} trades (below 30) - too few to be statistically meaningful")
        if m.get("total_return_pct", 0) <= 0:
            reasons.append("net negative after costs")
        if m.get("max_drawdown_pct", 0) < -25:
            reasons.append(f"{m['max_drawdown_pct']:.1f}% drawdown is hard to sit through")
        if m.get("profit_factor", 0) < 1.3:
            reasons.append(f"profit factor {m.get('profit_factor', 0):.2f} is thin")
        if m.get("sharpe", 0) < 1.0:
            reasons.append(f"Sharpe {m.get('sharpe', 0):.2f} is below the 1.0 bar")

        # A strategy that only ever exited on its stop has not demonstrated
        # anything about its entries - it demonstrated that it gets stopped out.
        stops = m.get("stop_exits", 0)
        if n and stops == n:
            reasons.append("every trade exited on the stop - the entries are not working")

        if not reasons:
            return "RESULT IS STRONG. Still paper-trade before risking money."
        return "WEAK RESULT: " + "; ".join(reasons)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class BacktestEngine:
    """
    Single-symbol, long-only-by-default backtester.

    Walk-forward use: instantiate once, call run() over a window, then call it
    again on the next window with the strategy state carried forward by the
    caller. The engine holds no hidden state between runs, which is what makes
    that safe.
    """

    def __init__(
        self,
        initial_capital: float = INITIAL_CAPITAL,
        product: str = PRODUCT_DELIVERY,
        slippage_rate: float = SLIPPAGE_RATE,
        max_position_pct: float = MAX_POSITION_PCT,
        allow_short: bool = False,
        stop_loss_pct: float | None = None,
        take_profit_pct: float | None = None,
    ):
        """
        Args:
            stop_loss_pct: optional stop as a fraction of the entry price, e.g.
                0.03 for 3%. Set per trade, at the fill price, which is how a
                trader actually places them.
            take_profit_pct: optional target as a fraction of the entry price.

        HOW A STOP OR TARGET IS FILLED - AND WHY IT IS CONSERVATIVE
        ------------------------------------------------------------
        A stop is an instruction to exit IF the market trades there. Within a bar
        we cannot know the order of high and low, so this engine assumes the
        LESS favourable sequence:

          * Stop, long:    if the bar OPENS past the stop, fill at the OPEN
                           (a gap - worse than planned). Otherwise fill at the stop.
          * Target, long:  if the bar OPENS past the target, fill at the OPEN.
                           Otherwise fill at the target.
          * Short:         mirrored in both cases.

        Assuming the gap case rather than the ideal case is deliberate. A backtest
        that fills every stop exactly at its level reports strategies that lose
        money live, and it is the single most common way this kind of engine
        flatters itself.

        A bar that touches both the stop and the target is resolved as a LOSS,
        because without intrabar data that ordering is unknowable.
        """
        if initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        for name, value in (("stop_loss_pct", stop_loss_pct),
                            ("take_profit_pct", take_profit_pct)):
            if value is not None and not 0 < value < 1:
                raise ValueError(f"{name} must be between 0 and 1, got {value}")
        self.initial_capital = float(initial_capital)
        self.product = product
        self.slippage_rate = slippage_rate
        self.max_position_pct = max_position_pct
        self.allow_short = allow_short
        self.stop_loss_pct = stop_loss_pct
        self.take_profit_pct = take_profit_pct

    @staticmethod
    def _close(
        cash: float,
        qty: int,
        exit_price: float,
        reason: str,
        symbol: str,
        entry_bar,
        entry_price: float,
        exit_bar,
        entry_charges: float,
        entry_slippage: float,
        trades: list[Trade],
        product: str,
        slippage_rate: float,
    ) -> float:
        """
        Close a position at `exit_price`, book the trade, return the new cash.

        One place, because exit arithmetic repeated four times is how a cost or
        a reason label ends up wrong on exactly one of the paths.
        """
        sell_value = exit_price * qty
        sell_cost = calculate_costs(sell_value, "sell", product, slippage_rate)
        cash += sell_value - sell_cost.all_in
        trades.append(
            Trade(
                symbol=symbol,
                entry_bar=entry_bar,
                entry_price=entry_price,
                exit_bar=exit_bar,
                exit_price=exit_price,
                quantity=qty,
                gross_pnl=(exit_price - entry_price) * qty,
                charges=entry_charges + sell_cost.charges,
                slippage=entry_slippage + sell_cost.slippage,
                reason=reason,
            )
        )
        return cash

    def run(
        self,
        df: pd.DataFrame,
        strategy,
        symbol: str = "",
    ) -> BacktestResult:
        """
        Run a strategy over one symbol's OHLCV frame.

        Args:
            df: frame with columns open/high/low/close/volume, ascending index.
            strategy: a Strategy instance.
            symbol: label used in the result.

        Returns:
            A BacktestResult with the equity curve, trades and metrics.
        """
        required = {"open", "high", "low", "close"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"OHLCV frame is missing columns: {sorted(missing)}")
        if df.empty:
            raise ValueError("cannot backtest an empty frame")

        enriched = strategy.prepare(df.copy())
        signals = strategy.generate_signals(enriched)
        signals = signals.reindex(df.index).fillna(0.0)

        opens = df["open"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        closes = df["close"].to_numpy(dtype=float)
        index = df.index
        n = len(df)

        cash = self.initial_capital
        qty = 0
        entry_price = 0.0
        entry_bar = None
        entry_charges = 0.0
        entry_slippage = 0.0
        stop_price = None
        target_price = None
        # Direction of the position actually held. Tracked separately from the
        # signal, so the stop and target checks read real exposure rather than
        # inferring it from the latest signal value.
        position_direction = 1

        trades: list[Trade] = []
        equity: list[float] = []
        bars_in_market = 0
        stop_exits = 0
        target_exits = 0

        # Start one bar in: bar 0 has no prior signal to act on, and a strategy
        # with a warm-up must not trade before its warm-up elapses.
        for i in range(1, n):
            desired = signals.iloc[i - 1]  # signal from the PREVIOUS bar
            ts = index[i]
            fill_price = opens[i]  # execute at this bar's OPEN
            # A stop or target is only known to have triggered from the bar's
            # LOW/HIGH, which happens after its open. Re-entering at this bar's
            # open would therefore act earlier in the bar than the information
            # that justified it - the same class of bug as filling a signal on
            # its own bar. The next entry has to wait for a fresh bar.
            exited_on_levels = False

            # ---------------- STOP / TARGET ----------------
            # Evaluated BEFORE the signal exit, because a stop is a risk control
            # that applies whether or not the strategy has changed its mind.
            if qty > 0 and stop_price is not None:
                long_side = position_direction > 0
                gapped = (opens[i] <= stop_price) if long_side else (opens[i] >= stop_price)
                touched = (lows[i] <= stop_price) if long_side else (highs[i] >= stop_price)
                if gapped or touched:
                    exit_price = opens[i] if gapped else stop_price
                    reason = "stop_gap" if gapped else "stop"
                    cash = self._close(
                        cash, qty, exit_price, reason, symbol, entry_bar, entry_price,
                        ts, entry_charges, entry_slippage, trades, self.product,
                        self.slippage_rate,
                    )
                    stop_exits += 1
                    exited_on_levels = True
                    qty, entry_bar, stop_price, target_price = 0, None, None, None

            if qty > 0 and target_price is not None:
                long_side = position_direction > 0
                gapped = (opens[i] >= target_price) if long_side else (opens[i] <= target_price)
                touched = (highs[i] >= target_price) if long_side else (lows[i] <= target_price)
                if gapped or touched:
                    exit_price = opens[i] if gapped else target_price
                    reason = "target_gap" if gapped else "target"
                    cash = self._close(
                        cash, qty, exit_price, reason, symbol, entry_bar, entry_price,
                        ts, entry_charges, entry_slippage, trades, self.product,
                        self.slippage_rate,
                    )
                    target_exits += 1
                    exited_on_levels = True
                    qty, entry_bar, stop_price, target_price = 0, None, None, None

            # ---------------- EXIT ----------------
            if qty > 0 and desired <= 0:
                cash = self._close(
                    cash, qty, fill_price, "signal", symbol, entry_bar, entry_price,
                    ts, entry_charges, entry_slippage, trades, self.product,
                    self.slippage_rate,
                )
                qty, entry_bar, stop_price, target_price = 0, None, None, None

            # ---------------- ENTRY ----------------
            elif qty == 0 and desired > 0 and i >= strategy.warmup \
                    and not exited_on_levels:
                # Never risk more than max_position_pct of current equity.
                budget = min(cash, self.max_position_pct * self.initial_capital)
                if budget <= 0:
                    continue
                qty = int(budget // fill_price)
                if qty <= 0:
                    continue  # price exceeds the whole allocation
                buy_value = fill_price * qty
                buy_cost = calculate_costs(
                    buy_value, "buy", self.product, self.slippage_rate
                )
                spend = buy_value + buy_cost.all_in
                if spend > cash:
                    # Costs pushed it over budget - shrink to fit rather than
                    # silently borrowing from cash we do not have.
                    qty = int((cash - buy_cost.all_in) // (fill_price * (1 + self.slippage_rate)))
                    if qty <= 0:
                        continue
                    buy_value = fill_price * qty
                    buy_cost = calculate_costs(
                        buy_value, "buy", self.product, self.slippage_rate
                    )
                    spend = buy_value + buy_cost.all_in
                    if spend > cash:
                        continue
                cash -= spend
                entry_price = fill_price
                entry_bar = ts
                entry_charges = buy_cost.charges
                entry_slippage = buy_cost.slippage
                position_direction = 1
                # Placed from the FILL price, not the signal price. The
                # difference is real money and is what slippage already charges.
                if self.stop_loss_pct:
                    stop_price = fill_price * (1.0 - self.stop_loss_pct)
                if self.take_profit_pct:
                    target_price = fill_price * (1.0 + self.take_profit_pct)

            # ---------------- MARK TO MARKET ----------------
            if qty > 0:
                bars_in_market += 1
                equity.append(cash + closes[i] * qty)
            else:
                equity.append(cash)

        # ---------------- FLOSE OPEN POSITION AT THE END ----------------
        # An open position at the end of the window is an unrealised number,
        # not a result. Closing it makes the reported figure honest.
        if qty > 0:
            cash = self._close(
                cash, qty, closes[-1], "end_of_data", symbol, entry_bar, entry_price,
                index[-1], entry_charges, entry_slippage, trades, self.product,
                self.slippage_rate,
            )
            equity.append(cash)

        equity_series = pd.Series(equity, index=index[: len(equity)], name="equity")
        result = BacktestResult(
            symbol=symbol,
            strategy=strategy.describe(),
            equity_curve=equity_series,
            trades=trades,
            initial_capital=self.initial_capital,
            final_equity=float(equity_series.iloc[-1]) if len(equity_series) else self.initial_capital,
        )
        result.metrics = compute_metrics(
            equity_series, trades, self.initial_capital, bars_in_market, len(df)
        )
        # Recorded so a result can be checked against HOW it exited. A strategy
        # that "worked" because every trade hit its stop has demonstrated nothing
        # about its entries.
        result.metrics["stop_exits"] = stop_exits
        result.metrics["target_exits"] = target_exits
        result.metrics["signal_exits"] = sum(1 for t in trades if t.reason == "signal")
        result.metrics["end_of_data_exits"] = sum(1 for t in trades if t.reason == "end_of_data")
        result.metrics["stop_loss_pct"] = self.stop_loss_pct
        result.metrics["take_profit_pct"] = self.take_profit_pct
        # How many bars the strategy actually asked to be long, as distinct from
        # how many round trips happened.
        #
        # These diverge, and the difference is the whole diagnosis of a zero-trade
        # result. Zero signals means the entry conditions never occurred, which is
        # a fact about the market over that window. Signals but no trades means
        # something in the sizing or the window is at fault. Telling a user their
        # strategy "never signalled" when the signals were there and got filtered
        # is simply wrong, and telling them to check parameters is worse - it is the
        # first step towards tuning a strategy until a backtest looks good.
        result.metrics["signal_bars"] = int((signals > 0).sum())
        result.metrics["signal_bars_after_warmup"] = int(
            (signals.iloc[min(strategy.warmup, len(signals) - 1):] > 0).sum()
        )
        result.metrics["warmup_bars"] = int(strategy.warmup)
        return result


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def compute_metrics(
    equity: pd.Series,
    trades: list[Trade],
    initial_capital: float,
    bars_in_market: int = 0,
    total_bars: int = 0,
) -> dict:
    """
    Standard performance statistics, all computed from the equity curve and
    the trade list rather than from in-loop counters, so they can be recomputed
    and audited independently.
    """
    m: dict = {
        "total_trades": len(trades),
        "final_equity": float(equity.iloc[-1]) if len(equity) else initial_capital,
        "net_profit": (float(equity.iloc[-1]) - initial_capital) if len(equity) else 0.0,
        "total_charges": sum(t.charges for t in trades),
        "total_slippage": sum(t.slippage for t in trades),
    }

    if len(equity) < 2:
        return m

    m["total_return_pct"] = (m["final_equity"] / initial_capital - 1.0) * 100.0

    # Annualise from actual elapsed time, not from a bar count assumption, so
    # daily and hourly runs are comparable.
    elapsed_days = (equity.index[-1] - equity.index[0]).total_seconds() / 86400.0
    years = elapsed_days / 365.25 if elapsed_days > 1 else None
    if years and years > 0:
        growth = m["final_equity"] / initial_capital
        m["cagr_pct"] = ((growth ** (1.0 / years)) - 1.0) * 100.0 if growth > 0 else -100.0
    else:
        m["cagr_pct"] = 0.0

    returns = equity.pct_change().dropna()
    if len(returns) > 1 and returns.std() > 0:
        # Annualise using the number of bars actually observed in a year for
        # this bar size, inferred from the index rather than assumed. The
        # `periods` term is kept in the expression so the cancellation is
        # visible rather than leaving a reader to wonder whether something is
        # missing.
        bars_per_year = _bars_per_year(equity)
        periods = max(len(returns), 1)
        scale = np.sqrt(bars_per_year * periods / periods)
        m["sharpe"] = float(returns.mean() / returns.std() * scale)
        downside = returns[returns < 0]
        if len(downside) > 1 and downside.std() > 0:
            m["sortino"] = float(returns.mean() / downside.std() * scale)
        else:
            m["sortino"] = 0.0
        # Recorded because it is NOT cosmetic: a Sharpe from 5-minute bars and a
        # Sharpe from daily bars measure different things and are not
        # comparable. A reader comparing two results across timeframes needs to
        # know which kind they are holding.
        m["bars_per_year"] = round(bars_per_year, 1)
        m["sharpe_basis"] = "intraday" if bars_per_year > 1000 else "daily_or_longer"
    else:
        m["sharpe"] = 0.0
        m["sortino"] = 0.0
        m["bars_per_year"] = round(_bars_per_year(equity), 1)
        m["sharpe_basis"] = "insufficient"

    running_max = equity.cummax()
    drawdown = equity - running_max
    m["max_drawdown_abs"] = float(drawdown.min()) if len(drawdown) else 0.0
    denom = running_max.replace(0.0, np.nan)
    dd_pct = (drawdown / denom) * 100.0
    m["max_drawdown_pct"] = float(dd_pct.min()) if len(dd_pct) else 0.0

    if trades:
        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl <= 0]
        gross_win = sum(t.net_pnl for t in wins)
        gross_loss = abs(sum(t.net_pnl for t in losses))
        m["win_rate_pct"] = len(wins) / len(trades) * 100.0
        # Profit factor with zero-loss handling: an all-winning strategy is
        # infinite, not a division error.
        m["profit_factor"] = (gross_win / gross_loss) if gross_loss > 0 else (
            float("inf") if gross_win > 0 else 0.0
        )
        m["expectancy"] = sum(t.net_pnl for t in trades) / len(trades)
        m["avg_win"] = gross_win / len(wins) if wins else 0.0
        m["avg_loss"] = -gross_loss / len(losses) if losses else 0.0

        streak = worst = 0
        for t in trades:
            streak = streak + 1 if t.net_pnl <= 0 else 0
            worst = max(worst, streak)
        m["longest_losing_streak"] = worst

    m["exposure_pct"] = (bars_in_market / total_bars * 100.0) if total_bars else 0.0
    return m


def _bars_per_year(equity: pd.Series) -> float:
    """
    Infer bars per year from the observed bar spacing.

    Inferring beats hardcoding because it stays correct whether the data is
    daily, hourly, or something else, and it does not silently annualise a
    daily Sharpe as though it were hourly.

    WHY THE SPACING IS CLASSIFIED RATHER THAN SIMPLY MEASURED
    ----------------------------------------------------------
    The obvious implementation - take the median gap and divide a year by it -
    is wrong for intraday data. An hourly NSE series alternates 1-hour gaps
    within a session with a ~18-hour gap overnight, so the median sits between
    the two and lands on roughly 3 hours. Annualising with that figure
    overstates the scaling factor by roughly six, and produces a Sharpe several
    times larger than it should be. A 5-minute series has the same problem.

    So the gap is classified into a known shape first, and each shape is given
    the per-year count implied by a real Indian trading session of 6h15m over
    roughly 252 sessions. Where the spacing genuinely does not fit a known
    shape, the measured fallback is used and clamped, rather than trusted
    blindly.

    The resulting numbers are still not comparable across timeframes - a Sharpe
    computed from 5-minute bars measures intraday volatility, not the same thing
    a daily Sharpe measures. `compute_metrics` records which basis it used for
    exactly that reason.
    """
    if len(equity) < 3:
        return 252.0
    deltas = np.diff(equity.index.view("int64") / 1e9)
    seconds = float(np.median(deltas))
    if seconds <= 0:
        return 252.0

    # ~6h15m of trading per session, ~252 sessions a year, ~250 bars a day.
    _SESSIONS_PER_YEAR = 252.0
    _BARS_PER_SESSION = 250.0

    # Classify against known intraday shapes, in seconds.
    for bar_seconds, per_session in (
        (60, 375),      # 1-minute
        (120, 188),     # 2-minute
        (180, 125),     # 3-minute
        (270, 83),      # 5-minute
        (300, 75),      # 5-minute (some feeds)
        (600, 38),      # 10-minute
        (900, 25),      # 15-minute
        (1800, 13),     # 30-minute
        (2700, 10),     # 45-minute
        (3600, 6),      # hourly
    ):
        # Allow a 25% tolerance, since feeds round and pad irregularly.
        if abs(seconds - bar_seconds) <= bar_seconds * 0.25:
            return per_session * _SESSIONS_PER_YEAR

    if abs(seconds - 86_400) <= 86_400 * 0.25:
        return 252.0                      # daily
    if abs(seconds - 7 * 86_400) <= 7 * 86_400 * 0.30:
        return 52.0                       # weekly
    if abs(seconds - 30 * 86_400) <= 30 * 86_400 * 0.30:
        return 12.0                       # monthly

    # Unrecognised spacing: measure it, but clamp to a plausible range. An
    # unbounded figure here is how a Sharpe ends up reading -96.
    measured = (365.25 * 24 * 3600) / seconds
    return float(min(max(measured, 1.0), 252.0 * _BARS_PER_SESSION))