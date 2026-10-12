"""
COST MODEL
==========
Indian equity trading costs, computed per side.

This module exists because it is the single most common way a backtest lies.
A strategy that ignores STT, exchange charges, GST and stamp duty will show a
comfortable profit while bleeding money on every trade in reality. Indian
equities are taxed on several different bases at several different rates, and
they do not all apply to both sides of a trade.

Everything is a plain function of trade value with no hidden state, so the
backtest engine can be tested against hand-computed numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import config as cfg
from config import (
    PRODUCT_DELIVERY,
    PRODUCT_INTRADAY,
)


# The RATES above are deliberately NOT imported by name.
#
# `from config import STT_INTRADAY_RATE` copies the value into this module at
# import time. Changing `config.STT_INTRADAY_RATE` afterwards then does
# nothing here - the old number is already baked in. That is a real defect,
# not a test artefact: it means a caller cannot vary cost rates at runtime,
# and it made `test_backtest.py`'s zero-cost check fail, because it patches
# `config` and the patch never arrived.
#
# Reading them as `cfg.<RATE>` instead means config stays the single source of
# truth, which is exactly what config.py promises when it says every tunable
# "lives here so that a backtest can be reproduced by changing one file".
#
# The two PRODUCT_* names above stay bound directly. They are string identities
# used as default arguments, which Python evaluates at `def` time anyway, so
# binding them early costs nothing and keeps the signatures readable.


@dataclass(frozen=True)
class Cost:
    """
    A full breakdown of one side of a trade.

    IMPORTANT: `total` deliberately EXCLUDES slippage.

    Slippage is an execution assumption - how far from the quoted price we
    assume we actually fill - not a charge that appears on a contract note.
    Folding the two together makes cost reports meaningless and, worse, hides
    the fact that a strategy's edge may be smaller than its slippage. The
    backtest engine tracks slippage separately and subtracts both.
    """

    stt: float = 0.0
    brokerage: float = 0.0
    exchange: float = 0.0
    sebi: float = 0.0
    stamp_duty: float = 0.0
    gst: float = 0.0
    slippage: float = 0.0

    @property
    def charges(self) -> float:
        """Brokerage + statutory taxes. This is what a contract note shows."""
        return (
            self.stt
            + self.brokerage
            + self.exchange
            + self.sebi
            + self.stamp_duty
            + self.gst
        )

    @property
    def total(self) -> float:
        """Charges only. Slippage is intentionally excluded - see above."""
        return self.charges

    @property
    def all_in(self) -> float:
        """Charges plus slippage. What actually leaves the account."""
        return self.charges + self.slippage

    def as_dict(self) -> dict:
        data = asdict(self)
        data["charges"] = self.charges
        data["total"] = self.total
        data["all_in"] = self.all_in
        return data


def _is_intraday(product: str) -> bool:
    return product == PRODUCT_INTRADAY


def calculate_costs(
    value: float,
    side: str,
    product: str = PRODUCT_DELIVERY,
    slippage_rate: float = cfg.SLIPPAGE_RATE,
) -> Cost:
    """
    Cost of one side of a trade.

    Args:
        value: trade value in rupees BEFORE slippage (price x quantity).
        side:  "buy" or "sell".
        product: intraday or delivery. Charges differ meaningfully between them.
        slippage_rate: adverse price movement assumed on execution.

    Returns:
        A Cost with every component broken out.

    Notes on the Indian tax structure:
        - STT intraday is charged on both sides; delivery only on the sell.
        - Stamp duty is only ever levied on the buy side.
        - GST applies to brokerage and statutory charges, but NOT to STT and
          NOT to stamp duty. Getting this wrong is easy and inflates costs.
        - Brokerage is capped per order, so it is a min(), not a plain product.
    """
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"value must be numeric, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"value must be non-negative, got {value}")

    intraday = _is_intraday(product)

    # --- STT: the dominant cost, and asymmetric by product -------------------
    if intraday:
        stt = value * cfg.STT_INTRADAY_RATE
    else:
        stt = value * cfg.STT_DELIVERY_SELL_RATE if side == "sell" else 0.0

    # --- Brokerage: rate, then a per-order cap that may also mean "free" ---
    # The three cases are genuinely different and conflating them is a common
    # source of silently wrong P&L:
    #   cap is None  -> no cap, pure percentage
    #   cap is 0     -> brokerage is waived for this product
    #   cap is > 0   -> charged at the rate up to the cap
    cap = cfg.BROKERAGE_CAP_INTRADAY if intraday else cfg.BROKERAGE_CAP_DELIVERY
    if cap is None:
        brokerage = value * cfg.BROKERAGE_RATE
    elif cap <= 0:
        brokerage = 0.0
    else:
        brokerage = min(value * cfg.BROKERAGE_RATE, cap)

    # --- Statutory charges, both sides ---------------------------------------
    exchange = value * cfg.EXCHANGE_CHARGE_RATE
    sebi = value * cfg.SEBI_CHARGE_RATE

    # --- Stamp duty: buy side only --------------------------------------------
    stamp = 0.0
    if side == "buy":
        stamp = value * (
            cfg.STAMP_DUTY_INTRADAY_BUY_RATE
            if intraday
            else cfg.STAMP_DUTY_DELIVERY_BUY_RATE
        )

    # --- GST on brokerage + statutory charges (never on STT/stamp) ----------
    gst = (brokerage + exchange + sebi) * cfg.GST_RATE

    # --- Slippage is a cost, so it comes out of your side -------------------
    slippage = value * slippage_rate

    return Cost(
        stt=stt,
        brokerage=brokerage,
        exchange=exchange,
        sebi=sebi,
        stamp_duty=stamp,
        gst=gst,
        slippage=slippage,
    )


def round_trip_cost_pct(product: str = PRODUCT_DELIVERY) -> float:
    """
    Total cost of a buy+sell round trip as a fraction of trade value.

    Uses charges only, not slippage, because this number is meant to be
    compared against a strategy's expected edge. Slippage is a property of how
    you execute; charges are a property of the market you trade in.

    For reference, Indian delivery is roughly 0.12% and intraday roughly 0.11%
    per round trip. A strategy whose backtested edge is under 0.5% is living
    dangerously close to being noise.
    """
    probe = 100_000.0
    buy = calculate_costs(probe, "buy", product).charges
    sell = calculate_costs(probe, "sell", product).charges
    return (buy + sell) / probe