"""
BACKTEST RUN
============
Runs a strategy over real history and shapes the result into something a person
can be honest about.

WHY THIS FILE EXISTS
--------------------
`engine/backtest.py` produces numbers. Numbers are easy to over-read. This module
adds the three things that stop a backtest result being mistaken for evidence:

1. A BENCHMARK. Every run is repeated as buy-and-hold through the same engine,
   the same costs and the same slippage. A strategy that returns 6% while simply
   holding the stock returned 14% has demonstrated nothing except that it was in
   the market less often. Without the benchmark there is no way to tell the
   difference, and a positive number alone reads as success.

2. AN ASSESSMENT. `BacktestResult.verdict()` already judges the result. This adds
   the checks that need the benchmark and the full context - trade count, costs
   versus gross, exposure, exit reasons - and returns them as plain sentences.

3. A STABLE PAYLOAD. The web layer and the interface both depend on the keys
   existing whether or not the run produced anything, so a screen can never be
   left reading `undefined` off a failed run.

WHAT THIS IS NOT
----------------
This is not an optimiser and there are deliberately no parameter sliders. A grid
that lets you search thresholds until a backtest looks good will always find one;
that is overfitting, and presenting the winner as a result is how people lose
money. If a strategy needs tuning to work on the sample it was tuned on, the
honest finding is that it does not work.

FUNDAMENTALS ARE NOT HERE, AND CANNOT BE
----------------------------------------
A backtest walks forward one bar at a time. Historical fundamentals for every
past bar do not exist in this data layer. Including them would mean either
reading the future - which the engine forbids and which makes every result
meaningless - or applying today's figures to a decision made two years ago. See
`strategies/__init__.py` for the longer argument.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from engine.backtest import BacktestEngine, BacktestResult
from engine.strategy import Strategy

# Below this many trades a result cannot be distinguished from luck. 30 is a
# deliberately low bar for what is usually treated as a weak result; the point
# is that most strategies on one symbol will fail it, and should say so.
MIN_TRADES = 30

# A strategy has to beat buy-and-hold by more than this to be called an
# improvement. The figure is deliberately wide: a few percent of difference over
# one symbol and one period is not a signal.
MIN_EDGE_OVER_BENCHMARK_PCT = 3.0

# A strategy held for this fraction of the run is treated as "always invested",
# so the caveat text is accurate. "Every trade exited on its stop" is literally
# false when one trade ran to the end of the window, and a caveat that is
# technically wrong is worse than none - but 74 of 75 stops is the same finding.
ALWAYS_STOPPED_PCT = 0.9

# Points sent to the chart. More than this is sub-pixel detail on a 900px wide
# plot, and the payload cost is real on a laptop.
MAX_EQUITY_POINTS = 400

# Trades returned in full. The rest are counted but not itemised, so a
# pathological strategy cannot return thousands of rows to the browser.
MAX_TRADES_RETURNED = 100


class BuyAndHold(Strategy):
    """
    The benchmark: buy the first available bar, hold to the end.

    Deliberately NOT in the strategy registry. It is not one of the five
    horizons and should never appear in a strategy list as though it were a
    candidate; its only job is to be the thing the others are measured against.
    It goes through the same engine, so it pays the same STT, brokerage, GST and
    slippage - which is the entire point. A benchmark that skipped costs would
    flatter the comparison rather than inform it.
    """

    name = "_buy_and_hold"
    description = "Benchmark only. Buys the first bar and holds to the end."
    warmup = 0

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        return df

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return pd.Series(1.0, index=df.index)


@dataclass
class Assessment:
    """What a result does and does not establish, in plain sentences."""

    verdict: str
    caveats: list[str] = field(default_factory=list)
    beats_benchmark: bool | None = None
    edge_over_benchmark_pct: float | None = None

    @property
    def strong(self) -> bool:
        return not self.caveats and self.beats_benchmark is True

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "caveats": list(self.caveats),
            "beats_benchmark": self.beats_benchmark,
            "edge_over_benchmark_pct": (round(self.edge_over_benchmark_pct, 2)
                                        if self.edge_over_benchmark_pct is not None else None),
            "strong": self.strong,
            "min_trades": MIN_TRADES,
        }


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def run_strategy(
    df: pd.DataFrame,
    strategy,
    symbol: str,
    capital: float = 100_000.0,
    product: str = "delivery",
    stop_loss_pct: float | None = None,
    take_profit_pct: float | None = None,
) -> BacktestResult:
    """
    Run one strategy, plus the buy-and-hold benchmark on identical settings.

    Both runs share the capital, product and slippage so the comparison isolates
    the only thing that differs: when the strategy chose to hold something.
    """
    engine = BacktestEngine(
        initial_capital=capital,
        product=product,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct,
    )
    # The benchmark gets NO stop or target. Buy-and-hold has no exit rule, and
    # applying one to the benchmark while the strategy has its own would make the
    # comparison meaningless in the other direction.
    bench_engine = BacktestEngine(initial_capital=capital, product=product)

    strategy_result = engine.run(df, strategy, symbol)
    benchmark_result = bench_engine.run(df, BuyAndHold(), f"{symbol} (buy & hold)")
    bundle = Bundle(result=strategy_result, benchmark=benchmark_result)
    # Computed once, here, so every consumer sees the same assessment. Making
    # callers remember to invoke `assess()` separately is how two parts of a
    # screen end up quoting different conclusions about one run.
    bundle.assessment = assess(bundle)
    return bundle


@dataclass
class Bundle:
    """A strategy run, its benchmark, and what the pair of them means."""

    result: BacktestResult
    benchmark: BacktestResult
    assessment: "Assessment | None" = None


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------
def assess(bundle: Bundle) -> Assessment:
    """
    Turn two results into the sentences a reader needs before trusting either.

    Every caveat here is a reason NOT to act on the number. They are ordered so
    the most disqualifying comes first: a result with too few trades says nothing
    regardless of what else it shows, so it should not sit below the cost
    breakdown in the reader's attention.
    """
    result, bench = bundle.result, bundle.benchmark
    m, b = result.metrics, bench.metrics
    assessment = Assessment(verdict=result.verdict())

    trades = m.get("total_trades", 0)
    return_pct = m.get("total_return_pct", 0.0)
    bench_pct = b.get("total_return_pct", 0.0)

    # -- the benchmark comparison, always reported -------------------------
    if trades == 0:
        assessment.beats_benchmark = None
        assessment.edge_over_benchmark_pct = None
    else:
        assessment.edge_over_benchmark_pct = return_pct - bench_pct
        assessment.beats_benchmark = return_pct > bench_pct

    # -- caveats, most disqualifying first ---------------------------------
    if trades == 0:
        signals = m.get("signal_bars_after_warmup", 0)
        if signals > 0:
            # The strategy DID want to be long, and nothing happened. That is an
            # engine or sizing problem, not a market one, and saying otherwise
            # would send the reader off tuning a strategy that is not the problem.
            assessment.caveats.append(
                f"The strategy signalled to be long on {signals} bars but no trade was "
                f"opened. That points at position sizing or the cash available, not at "
                f"the entry conditions."
            )
        else:
            # The honest and less comfortable reading: the market simply never
            # met the conditions. Deliberately NOT suggesting the thresholds be
            # loosened - a strategy that only trades after its conditions are
            # relaxed until it trades is a strategy fitted to this window.
            assessment.caveats.append(
                f"The strategy's entry conditions never occurred in this window "
                f"({m.get('signal_bars', 0)} signals across "
                f"{m.get('warmup_bars', 0)} bars of warm-up). Its rules require a "
                f"sustained uptrend, and this stock has not been in one here. That is "
                f"a fact about these dates, not a fault to be tuned away - loosening "
                f"the conditions until trades appear is fitting the strategy to this "
                f"window rather than finding an edge."
            )

    elif trades < MIN_TRADES:
        assessment.caveats.append(
            f"{trades} trades is below the {MIN_TRADES} needed to tell skill from luck. "
            "A single lucky trade can produce an excellent-looking result from a "
            "strategy that loses money most of the time."
        )

    if trades > 0 and return_pct <= 0:
        assessment.caveats.append(
            f"The strategy lost money after costs ({return_pct:.1f}%). That is a "
            "finding, not a glitch."
        )

    if trades > 0 and not assessment.beats_benchmark:
        assessment.caveats.append(
            f"Simply holding the stock returned {bench_pct:.1f}% over the same period. "
            f"This strategy returned {return_pct:.1f}%, so it added nothing and gave up "
            f"{m.get('exposure_pct', 0):.0f}% of the time to do it."
        )
    elif assessment.edge_over_benchmark_pct is not None and \
            assessment.edge_over_benchmark_pct < MIN_EDGE_OVER_BENCHMARK_PCT:
        assessment.caveats.append(
            f"It beat buy-and-hold by {assessment.edge_over_benchmark_pct:.1f}%, which is "
            f"inside the {MIN_EDGE_OVER_BENCHMARK_PCT:.0f}% margin set for calling a "
            "difference real on one symbol and one period."
        )

    # -- costs: the difference between a result and a mirage ----------------
    charges = m.get("total_charges", 0.0)
    slippage = m.get("total_slippage", 0.0)
    gross = sum(t.gross_pnl for t in result.trades)
    net = sum(t.net_pnl for t in result.trades)
    if trades > 0 and gross > 0 and net <= 0:
        assessment.caveats.append(
            f"Gross profit was {fmt_money(gross)} and net was {fmt_money(net)}. The edge "
            "was smaller than the cost of capturing it."
        )
    if trades > 0 and (charges + slippage) > 0:
        assessment.caveats.append(
            f"Charges and slippage took {fmt_money(charges + slippage)} across "
            f"{trades} trades. Indian delivery costs are why short high-turnover "
            "strategies lose money on small moves."
        )

    # -- exit reasons: what the result actually demonstrates -----------------
    stops = m.get("stop_exits", 0)
    if trades > 0 and stops / trades >= ALWAYS_STOPPED_PCT:
        detail = (f"Every trade exited on its stop"
                  if stops == trades
                  else f"{stops} of {trades} trades exited on its stop")
        assessment.caveats.append(
            f"{detail}. That demonstrates the entries are wrong; it says nothing "
            "about the exit rule."
        )

    exposure = m.get("exposure_pct", 0.0)
    if trades > 0 and exposure < 10:
        assessment.caveats.append(
            f"The strategy held a position for only {exposure:.1f}% of the bars. Its "
            "return is not comparable to a strategy that was fully invested."
        )

    # -- always, whatever the numbers say -----------------------------------
    assessment.caveats.append(
        "This is one symbol over one period. It is not evidence that the strategy "
        "works in general, and it was not tested on any other stock or any other "
        "date range."
    )
    assessment.caveats.append(
        "Backtests cannot model slippage in a fast market, partial fills, circuit "
        "limits, or the difficulty of following a system through a drawdown. Real "
        "results are worse than backtested ones."
    )
    if m.get("sharpe_basis") == "intraday":
        assessment.caveats.append(
            "This Sharpe is measured from intraday bars and is NOT comparable to a "
            "daily or weekly Sharpe. They measure different things."
        )

    return assessment


def fmt_money(value: float) -> str:
    return f"Rs {value:,.0f}"


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------
def _downsample(points: list[tuple], max_points: int = MAX_EQUITY_POINTS) -> tuple[list[dict], int]:
    """
    Thin (timestamp, equity) pairs to at most `max_points` samples.

    Bucketing keeps the LAST point in each bucket, so the value the chart ends
    on is the real final equity. The exact drawdown is computed over every bar
    and reported in the metrics, so thinning the picture loses no precision that
    matters - and the chart says so when it has done it.

    ONE ALIGNED ARRAY, NOT THREE
    -----------------------------
    An earlier version sent a downsampled equity array plus a full-resolution
    timestamp list alongside it. They were different lengths, and a chart that
    trusted both would pair the wrong time with the wrong value. Timestamps are
    now carried inside the thinned points, so there is exactly one array and it
    cannot disagree with itself. It also cut the payload by about 60%.
    """
    if len(points) <= max_points:
        return [{"t": ts, "e": round(float(value), 2)} for ts, value in points], 1

    size = (len(points) + max_points - 1) // max_points
    thinned = [points[min(i + size - 1, len(points) - 1)]
               for i in range(0, len(points), size)]
    return [{"t": ts, "e": round(float(value), 2)} for ts, value in thinned], size


def _equity_points(equity: pd.Series) -> list[tuple]:
    """Equity as (unix-seconds, value) pairs, skipping any NaN."""
    pairs: list[tuple] = []
    for ts, value in equity.items():
        if value != value:  # NaN
            continue
        stamp = int(ts.timestamp()) if hasattr(ts, "timestamp") else None
        pairs.append((stamp, float(value)))
    return pairs


def to_payload(bundle: Bundle, symbol: str, horizon, extra: dict | None = None) -> dict:
    """
    The JSON the interface reads.

    Key presence is guaranteed whether or not the run produced trades, so the
    view never has to guard against a missing field - it only has to decide how
    to present absence.
    """
    result, bench = bundle.result, bundle.benchmark
    assessment = assess(bundle)

    strategy_points, bucket = _downsample(_equity_points(result.equity_curve))
    bench_points, bench_bucket = _downsample(_equity_points(bench.equity_curve))

    m = result.metrics
    trades = [t.as_dict() for t in result.trades[:MAX_TRADES_RETURNED]]
    for trade in trades:
        # Timestamps are not JSON-serialisable by default in every path, and
        # the view only needs them as text.
        for key in ("entry_bar", "exit_bar"):
            if hasattr(trade.get(key), "isoformat"):
                trade[key] = trade[key].isoformat()

    payload = {
        "ok": True,
        "symbol": symbol,
        "horizon": horizon.key,
        "horizon_info": horizon.as_dict(),
        "strategy": result.strategy,
        "initial_capital": result.initial_capital,
        "metrics": m,
        "benchmark": {
            "label": "Buy and hold, same costs",
            "metrics": bench.metrics,
            "final_equity": bench.final_equity,
        },
        "assessment": assessment.as_dict(),
        "equity": {
            "strategy": strategy_points,
            "benchmark": bench_points,
            "bucket": max(bucket, bench_bucket),
            "downsampled": bucket > 1 or bench_bucket > 1,
        },
        "trades": trades,
        "trades_returned": len(trades),
        "trades_total": len(result.trades),
        "trades_truncated": len(result.trades) > MAX_TRADES_RETURNED,
    }
    if extra:
        payload.update(extra)
    return payload


__all__ = [
    "MIN_TRADES",
    "MIN_EDGE_OVER_BENCHMARK_PCT",
    "MAX_EQUITY_POINTS",
    "MAX_TRADES_RETURNED",
    "BuyAndHold",
    "Assessment",
    "run_strategy",
    "assess",
    "to_payload",
]