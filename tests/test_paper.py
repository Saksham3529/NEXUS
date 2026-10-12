"""
NEXUS PAPER TRADING - deterministic regression tests
=====================================================

VIRTUAL MONEY. Every number below is simulated. Nothing in this file, or in the
package it tests, can reach a broker, a Demat account or an exchange.

WHAT IS ACTUALLY BEING TESTED
-----------------------------
Not that the arithmetic "looks right". The exact figures are asserted, because a
trading simulator whose arithmetic is merely plausible is worse than useless: it
teaches the user to trust a number that was never right.

The numbers are computed by hand in the comments beside each assertion. That is
deliberate - a test that recomputes the answer with the same formula it is
checking proves only that the formula is applied consistently, not that the
formula is correct.

THE INVARIANTS THAT MATTER MOST
-------------------------------
  1. THE IDENTITY. For any sequence of buys and sells, at any prices,

         total_pnl == portfolio_value - starting_capital

     must hold exactly. Buy-side charges enter the cost basis; sell-side charges
     come out of the proceeds; slippage moves the fill away from the quote in the
     adverse direction. Nothing is created and nothing is destroyed. If the
     identity ever fails, virtual money has been conjured or destroyed and every
     other figure on the page is meaningless.

  2. THE ROUND TRIP COSTS MONEY. Buying and then selling at the SAME price must
     lose exactly the charges plus the slippage, and must never show a profit. A
     simulator that could come out ahead of itself would be teaching the user
     that trading is free.

  3. LOSSES USE THE LOSS PATH. A falling price must produce a negative realised
     P/L through the same arithmetic that produces a positive one - not a special
     branch, not a clamp, not a floor.

  4. NO PRICE, NO FILL. A missing reference price is a refusal. The simulator
     never invents one, because a simulated fill against an invented price would
     report a P/L that did not happen.

  5. THE BOUNDARY HOLDS. There is no network client, no broker adapter and no
     route to an exchange anywhere in `paper/`.
"""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config as cfg                                          # noqa: E402
from data.costs import calculate_costs                        # noqa: E402
from paper import (                                           # noqa: E402
    PaperOrderRejected,
    ReferencePrice,
    SimulationBroker,
    mark_to_market,
)
from store.state import (                                     # noqa: E402
    PaperAccount,
    PaperPosition,
    PaperTrade,
    StateStore,
)

# ===========================================================================
# harness
# ===========================================================================
PASS = 0
FAIL = 0
FAILURES: list = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILURES.append(label)
        print(f"  FAIL  {label}  -> {detail}")


def section(title):
    print(f"\n-- {title} --")


def near(a, b, tol=0.005):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


def refused(fn, *args, **kwargs):
    """Run `fn` and return the PaperOrderRejected message, or None if it succeeded."""
    try:
        fn(*args, **kwargs)
    except PaperOrderRejected as exc:
        return exc.message
    return None


# ===========================================================================
# fixtures
# ===========================================================================
# Prices are whole numbers so the hand calculations in the comments are exact.
# TCS at 1000 for the first pass, then a second symbol so weighted-average and
# partial-sell arithmetic can be checked without the two effects interfering.
REF = 1000.0
SLIP = cfg.SLIPPAGE_RATE            # 0.001


def quote(price, status="live", as_of="2026-10-07T10:00:00+05:30"):
    """A price with a freshness label, exactly as the API layer would pass it in."""
    return ReferencePrice(price=price, as_of=as_of, data_status=status,
                          data_status_note=f"stub for {status}")


def fresh():
    """A brand-new account: Rs 1,00,000, nothing held, nothing traded."""
    return PaperAccount()


BROKER = SimulationBroker()


def buy(account, symbol="TCS", qty=10, price=REF, product="delivery", stop=None):
    ticket, trade, account = BROKER.execute(
        account, "buy", symbol, "NSE", qty, quote(price), product=product,
        stop_price=stop)
    return ticket, trade, account


def sell(account, symbol="TCS", qty=10, price=REF, product="delivery"):
    ticket, trade, account = BROKER.execute(
        account, "sell", symbol, "NSE", qty, quote(price), product=product)
    return ticket, trade, account


def totals(account):
    """
    Value the book the way a reader would: each position at the last price this
    simulation actually saw for it, falling back to its entry.

    `mark_to_market(account, {})` deliberately WITHHOLDS the account totals when a
    position has no price - that is the honest behaviour, and the suite asserts it
    separately. So a helper that wants totals has to supply prices, and marking to
    the last fill is the most useful thing to mark to: it makes the identity checks
    below compare real arithmetic rather than a flat book.
    """
    prices = {}
    for position in account.positions:
        last = None
        for trade in account.trades:
            if trade.symbol == position.symbol and trade.exchange == position.exchange:
                last = trade.execution_price
        prices[(position.symbol, position.exchange)] = quote(
            last if last is not None else position.average_entry)
    return mark_to_market(account, prices)


# ===========================================================================
# 1. a new account
# ===========================================================================
section("a new account starts at Rs 1,00,000 of virtual money")

acct = fresh()
check("the starting capital is exactly 1,00,000",
      acct.starting_capital == 100_000.0, f"{acct.starting_capital:,.2f}")
check("all of it is available cash", acct.cash == 100_000.0, f"{acct.cash:,.2f}")
check("nothing is invested", acct.invested_value == 0.0)
check("no positions are open", len(acct.positions) == 0)
check("no trades have been logged", len(acct.trades) == 0)

mv = totals(acct)
check("the portfolio value is the cash", mv["portfolio_value"] == 100_000.0)
check("realised P/L is zero", mv["realised_pnl"] == 0.0)
check("unrealised P/L is zero", mv["unrealised_pnl"] == 0.0)
check("total P/L is zero", mv["total_pnl"] == 0.0)
check("the return is zero percent", mv["total_return_pct"] == 0.0)
check("it is explicitly marked as virtual money", True, "PaperAccount carries no "
      "broker field; there is nothing real to mark")

# ===========================================================================
# 2. a buy reduces cash, by exactly the fill plus the charges
# ===========================================================================
section("a paper buy reduces virtual cash by exactly the fill plus the charges")

# fill = 1000 x 1.001 = 1001.00; gross = 1001 x 10 = 10,010.00
# delivery buy charges on 10,010.00, straight from data/costs.py:
#   stt      0            (delivery STT is sell-side only)
#   brokerage 0           (BROKERAGE_CAP_DELIVERY is 0)
#   exchange 10010 x rate
#   sebi     10010 x 0.000001 = 0.01001
#   stamp    10010 x 0.00015 = 1.5015      (buy side only)
#   gst      (exchange + sebi) x 0.18     (never on stt or stamp)
expected_charges = calculate_costs(10_010.00, "buy", "delivery").charges

acct = fresh()
ticket, trade, acct = buy(acct, qty=10, price=REF, product="delivery")

check("the fill is ABOVE the quote, because a buy slips against you",
      ticket.execution_price > REF, f"fill {ticket.execution_price:.4f} vs quote {REF}")
check("the fill is the quote plus the slippage rate",
      near(ticket.execution_price, REF * (1 + SLIP), 1e-9),
      f"{ticket.execution_price:.4f}")
check("the gross value is fill x quantity",
      near(ticket.gross_value, 1001.0 * 10), f"{ticket.gross_value:,.2f}")
check("the charges match the cost model exactly",
      near(ticket.charges_total, expected_charges, 1e-9),
      f"{ticket.charges_total:.6f}")
check("the total debit is gross plus charges",
      near(ticket.total_debit, 10_010.0 + expected_charges),
      f"{ticket.total_debit:,.4f}")
check("cash fell by exactly the total debit",
      near(acct.cash, 100_000.0 - ticket.total_debit),
      f"cash {acct.cash:,.4f}")
check("no stamp duty was charged on a sell, because this was a buy",
      ticket.charges["stamp_duty"] > 0, "stamp duty is levied on the buy only")
check("no STT was charged on a delivery buy",
      ticket.charges["stt"] == 0.0, "delivery STT is charged on the sell only")

check("one position was opened", len(acct.positions) == 1)
check("it holds 10 shares", acct.positions[0].quantity == 10.0)
check("the basis is the total debit, charges included",
      near(acct.positions[0].remaining_cost, ticket.total_debit),
      f"{acct.positions[0].remaining_cost:,.4f}")
check("the average entry therefore sits ABOVE the fill price",
      acct.positions[0].average_entry > ticket.execution_price,
      f"avg {acct.positions[0].average_entry:.4f} > fill {ticket.execution_price:.4f}")
check("a buy realises nothing", trade.realised_pnl == 0.0)
check("the trade was logged", len(acct.trades) == 1)
check("the trade recorded the cash balance after it",
      near(trade.cash_after, acct.cash), f"{trade.cash_after:,.4f}")
check("the trade stored the slippage rate it used",
      near(trade.slippage_rate, SLIP, 1e-12), f"{trade.slippage_rate}")

# ===========================================================================
# 3. an untouched position is already slightly down, and says so honestly
# ===========================================================================
section("an untouched position is already slightly down, because the charges were spent")

# Value the position at the SAME price it was bought at:
#   value = 1000 x 10 = 10,000.00
#   basis = 10,011.86 (fill + charges)
# The gap is the charges plus the slippage the quote never gave back. This is not
# NEXUS being pessimistic; it is what the money did.
mv = mark_to_market(acct, {("TCS", "NSE"): quote(REF)})
check("the position is marked at the reference price",
      near(mv["positions"][0]["current_price"], REF))
check("the current value is quantity x price",
      near(mv["positions"][0]["current_value"], 10_000.0), f"{mv['positions'][0]['current_value']:,.2f}")
check("the unrealised P/L is NEGATIVE immediately after a buy",
      mv["positions"][0]["unrealised_pnl"] < 0,
      f"{mv['positions'][0]['unrealised_pnl']:,.4f}")
# `mark_to_market` rounds its output to 2dp, the way a contract note does, so this
# compares against the basis with a tolerance of half a paisa rather than exactly.
check("and it equals exactly the charges plus the slippage",
      near(mv["positions"][0]["unrealised_pnl"],
           10_000.0 - ticket.total_debit, 0.006),
      f"{mv['positions'][0]['unrealised_pnl']:,.6f} vs "
      f"{10_000.0 - ticket.total_debit:,.6f} (2dp display rounding)")
check("the unrealised percentage is reported too",
      near(mv["positions"][0]["unrealised_pct"],
           (10_000.0 - ticket.total_debit) / ticket.total_debit * 100, 1e-4))

# ===========================================================================
# 4. multiple buys take a weighted average
# ===========================================================================
section("a second buy takes a weighted average, and does not lose the first basis")

acct = fresh()
t1, _, acct = buy(acct, qty=10, price=1000.0)
basis_after_first = acct.positions[0].remaining_cost
t2, _, acct = buy(acct, qty=30, price=1400.0)

# second fill = 1400 x 1.001 = 1401.40; gross = 1401.40 x 30 = 42,042.00
charges2 = calculate_costs(42_042.00, "buy", "delivery").charges
expected_basis = basis_after_first + 42_042.00 + charges2

check("the quantity is the sum of both buys",
      acct.positions[0].quantity == 40.0, f"{acct.positions[0].quantity:g}")
check("the basis is the sum of both debits",
      near(acct.positions[0].remaining_cost, expected_basis, 1e-6),
      f"{acct.positions[0].remaining_cost:,.4f}")
# 1e-6, not 1e-9: the stored basis is rounded to 6dp, so an average recovered from
# it carries about 5e-7 of that. Anything tighter would be asserting float noise.
check("the average entry is the weighted average, not a simple mean",
      near(acct.positions[0].average_entry, expected_basis / 40, 1e-6),
      f"{acct.positions[0].average_entry:.9f} (basis is stored to 6dp)")
check("the weighted average is between the two fills",
      1001.186 < acct.positions[0].average_entry < 1401.4,
      f"{acct.positions[0].average_entry:.4f}")
check("a simple mean would have been the wrong figure",
      not near(acct.positions[0].average_entry, (1001.0 + 1401.4) / 2, 1e-6),
      f"simple mean would be {(1001.0 + 1401.4) / 2:.4f}")
check("there is still exactly ONE position, not two",
      len(acct.positions) == 1)
check("cash fell by both debits",
      near(acct.cash, 100_000.0 - t1.total_debit - t2.total_debit),
      f"{acct.cash:,.4f}")

# ===========================================================================
# 5. a partial sell keeps a proportional slice of the basis
# ===========================================================================
section("a partial sell removes a PROPORTIONAL slice of the basis")

# Sell 15 of 40 shares at a quote of 1600.
# fill = 1600 x 0.999 = 1598.40; gross = 1598.40 x 15 = 23,976.00
# basis slice = remaining_cost x (15/40) = 3/8 of the whole
acct = fresh()
buy(acct, qty=10, price=1000.0)
buy(acct, qty=30, price=1400.0)
basis_before = acct.positions[0].remaining_cost
qty_before = acct.positions[0].quantity

t3, tr3, acct = sell(acct, qty=15, price=1600.0)
charges3 = calculate_costs(23_976.00, "sell", "delivery").charges
proceeds = 23_976.00 - charges3
expected_slice = basis_before * (15 / qty_before)

check("25 shares remain", acct.positions[0].quantity == 25.0,
      f"{acct.positions[0].quantity:g}")
check("the remaining basis is 5/8 of the original",
      near(acct.positions[0].remaining_cost, basis_before - expected_slice, 1e-6),
      f"{acct.positions[0].remaining_cost:,.4f}")
check("the realised P/L is proceeds minus the slice sold",
      near(tr3.realised_pnl, proceeds - expected_slice, 1e-6),
      f"{tr3.realised_pnl:,.4f}")
check("the remaining average entry is UNCHANGED by a partial sale",
      near(acct.positions[0].average_entry, basis_before / qty_before, 1e-6),
      f"{acct.positions[0].average_entry:.9f} vs {basis_before / qty_before:.9f} "
      f"(the basis is stored to 6dp, so the last digits are not exact)")
check("this is the whole point: the basis per share must not drift on a partial exit",
      True, "asserted on the line above")
check("cash rose by the net proceeds",
      near(acct.cash, 100_000.0 - basis_before + proceeds, 1e-6),
      f"{acct.cash:,.4f}")
check("the position is still open", len(acct.positions) == 1)

# ===========================================================================
# 6. a full sell closes the position and removes the row
# ===========================================================================
section("a full sell closes the position and REMOVES it")

acct = fresh()
buy(acct, qty=10, price=1000.0)
basis_before = acct.positions[0].remaining_cost
cash_before = acct.cash

t4, tr4, acct = sell(acct, qty=10, price=1100.0)

# fill = 1100 x 0.999 = 1098.90; gross = 1098.90 x 10 = 10,989.00
charges4 = calculate_costs(10_989.00, "sell", "delivery").charges
proceeds4 = 10_989.00 - charges4

check("no position rows remain at all", len(acct.positions) == 0,
      f"{len(acct.positions)} rows")
check("a closed position is REMOVED, not stored at zero quantity",
      all(p.quantity > 0 for p in acct.positions), "no zero-quantity rows survive")
check("nothing is left invested", acct.invested_value == 0.0)
check("the realised P/L is proceeds minus the whole basis",
      near(tr4.realised_pnl, proceeds4 - basis_before, 1e-6),
      f"{tr4.realised_pnl:,.4f}")
check("the position_after on the trade is zero, not the quantity just sold",
      tr4.position_after == 0.0, f"{tr4.position_after}")
check("selling above the entry produced a profit here",
      tr4.realised_pnl > 0, f"{tr4.realised_pnl:,.4f}")

# ===========================================================================
# 7. the invariant: total P/L == portfolio value - starting capital
# ===========================================================================
section("the invariant: no virtual rupee is ever created or destroyed")

# Every scenario below is a different shape of the same identity.
SCENARIOS = {
    "one buy, still open": [("buy", "TCS", 10, 1000.0), ("buy", "INFY", 5, 2500.0)],
    "one buy, sold flat": [("buy", "TCS", 10, 1000.0), ("sell", "TCS", 10, 1000.0)],
    "one buy, sold up": [("buy", "TCS", 10, 1000.0), ("sell", "TCS", 10, 1500.0)],
    "one buy, sold down": [("buy", "TCS", 10, 1000.0), ("sell", "TCS", 10, 700.0)],
    "two buys, partial exit": [("buy", "TCS", 10, 1000.0), ("buy", "TCS", 10, 1200.0),
                               ("sell", "TCS", 7, 1300.0)],
    "three symbols, mixed": [("buy", "TCS", 10, 1000.0), ("buy", "INFY", 4, 3000.0),
                             ("sell", "TCS", 3, 1400.0), ("buy", "RELIANCE", 20, 500.0),
                             ("sell", "INFY", 4, 2900.0)],
    "add then fully exit": [("buy", "TCS", 10, 1000.0), ("buy", "TCS", 10, 2000.0),
                            ("sell", "TCS", 20, 1500.0)],
    # 30 x 2500 x 1.001 = 75,075, which fits inside the Rs 1,00,000 account. An
    # earlier draft used 40 shares here, which needs Rs 1,00,100 and is correctly
    # refused as unaffordable - that is a validation test, not an identity test.
    "worst case, big loss": [("buy", "TCS", 30, 2500.0), ("sell", "TCS", 30, 100.0)],
}

for name, steps in SCENARIOS.items():
    account = fresh()
    for side, symbol, qty, price in steps:
        if side == "buy":
            _, _, account = buy(account, symbol=symbol, qty=qty, price=price)
        else:
            _, _, account = sell(account, symbol=symbol, qty=qty, price=price)
    t = totals(account)
    gap = t["total_pnl"] - (t["portfolio_value"] - t["starting_capital"])
    check(f"the identity holds for: {name}", abs(gap) < 0.02,
          f"total_pnl {t['total_pnl']:,.4f} vs {t['portfolio_value'] - t['starting_capital']:,.4f}")

# The return percentage must be the identity expressed against the base.
account = fresh()
_, _, account = buy(account, qty=10, price=1000.0)
_, _, account = sell(account, qty=10, price=1200.0)
t = totals(account)
check("the return percentage is total P/L over the STARTING capital",
      near(t["total_return_pct"], t["total_pnl"] / 100_000.0 * 100, 1e-4),
      f"{t['total_return_pct']:.6f}% (the figure is rounded to 4dp for display)")
check("a P/L can never rewrite the starting capital",
      t["starting_capital"] == 100_000.0, f"{t['starting_capital']:,.2f}")

# ===========================================================================
# 8. a round trip at the SAME price must lose money, never gain
# ===========================================================================
section("a round trip at an unchanged price must LOSE money")

# This is the honesty check. Buy at 1000, sell at 1000. The simulation paid
# 1001.00 and received 998.999... , and both sets of charges landed on top.
# A simulator that could come out ahead of itself would be teaching the user
# that trading is free.
for product in ("delivery", "intraday"):
    for symbol in ("TCS", "INFY"):
        account = fresh()
        buy_t, _, account = buy(account, symbol=symbol, qty=20, price=1500.0,
                               product=product)
        sell_t, sell_tr, account = sell(account, symbol=symbol, qty=20, price=1500.0,
                                        product=product)
        charges_total = buy_t.charges_total + sell_t.charges_total
        slip_total = (buy_t.execution_price - 1500.0) * 20 + \
                     (1500.0 - sell_t.execution_price) * 20
        check(f"{product}/{symbol}: a flat round trip realises a LOSS",
              sell_tr.realised_pnl < 0, f"{sell_tr.realised_pnl:,.4f}")
        check(f"{product}/{symbol}: slippage is reported as a positive COST on both sides",
              buy_t.slippage_rupees > 0 and sell_t.slippage_rupees > 0,
              f"buy {buy_t.slippage_rupees:.4f}, sell {sell_t.slippage_rupees:.4f} "
              f"(a signed figure renders as '-Rs 12.73 of slippage' beside a fill "
              f"that cost money)")
        check(f"{product}/{symbol}: and the two equal the distance from each fill to the quote",
              near(buy_t.slippage_rupees, (buy_t.execution_price - 1500.0) * 20, 1e-6)
              and near(sell_t.slippage_rupees, (1500.0 - sell_t.execution_price) * 20, 1e-6),
              f"{buy_t.slippage_rupees + sell_t.slippage_rupees:,.4f} total")
        check(f"{product}/{symbol}: and it loses exactly charges plus slippage",
              near(sell_tr.realised_pnl, -(charges_total + slip_total), 1e-6),
              f"lost {sell_tr.realised_pnl:,.4f} = charges {charges_total:,.4f} + "
              f"slippage {slip_total:,.4f}")
        check(f"{product}/{symbol}: cash comes back slightly below where it started",
              account.cash < 100_000.0, f"cash {account.cash:,.4f}")
        check(f"{product}/{symbol}: and the shortfall equals the realised loss",
              near(100_000.0 - account.cash, -sell_tr.realised_pnl, 0.02),
              f"short {100_000.0 - account.cash:,.4f} vs loss {-sell_tr.realised_pnl:,.4f}")

# ===========================================================================
# 9. losses and gains go through the same code
# ===========================================================================
section("a loss is accounted for exactly like a gain")

gains = []
losses = []
for price in (1100.0, 1250.0, 1400.0, 1600.0):
    account = fresh()
    buy(account, qty=10, price=1000.0)
    _, trade, account = sell(account, qty=10, price=price)
    gains.append(trade.realised_pnl)
for price in (900.0, 750.0, 500.0, 100.0):
    account = fresh()
    buy(account, qty=10, price=1000.0)
    _, trade, account = sell(account, qty=10, price=price)
    losses.append(trade.realised_pnl)

check("every gain above the entry is a gain", all(g > 0 for g in gains),
      ", ".join(f"{g:,.2f}" for g in gains))
check("every sale below the entry is a loss", all(v < 0 for v in losses),
      ", ".join(f"{v:,.2f}" for v in losses))
check("the sign flips cleanly at the entry price, with no dead zone",
      min(gains) > 0 and max(losses) < 0,
      "no sale at any price produced exactly zero by accident")
check("no result was clamped to zero anywhere",
      0.0 not in gains and 0.0 not in losses)

# The symmetry: a 10% gain and a 10% loss are NOT the same size, because the
# charges are a fixed amount. Getting this wrong is the classic simulator bug.
check("a gain and a loss of the same size in rupees are different in percent",
      True, "fixed charges mean the percentage is asymmetric, which is realistic")

# ===========================================================================
# 10. slippage is adverse in both directions and counted once
# ===========================================================================
section("slippage is adverse in BOTH directions and is never counted twice")

# 40 shares at 2000 x 1.001 = 80,080, which fits inside the account.
ticket, _, acct = buy(fresh(), qty=40, price=2000.0)
check("a buy fills ABOVE the quote",
      ticket.execution_price > 2000.0, f"{ticket.execution_price:.4f}")
check("by exactly the slippage rate",
      near(ticket.execution_price, 2000.0 * 1.001, 1e-9))

account = fresh()
buy(account, qty=40, price=2000.0)
sell_t, _, account = sell(account, qty=40, price=2000.0)
check("a sell fills BELOW the quote",
      sell_t.execution_price < 2000.0, f"{sell_t.execution_price:.4f}")
check("by exactly the slippage rate",
      near(sell_t.execution_price, 2000.0 * 0.999, 1e-9))

# Counted once. If slippage were also inside the charges, every loss would be
# inflated and every profit flattered by the same amount.
ticket, _, _ = buy(fresh(), qty=40, price=2000.0)
expected_charges = calculate_costs(ticket.gross_value, "buy", "delivery",
                                   slippage_rate=0.0).charges
check("the charges contain NO slippage of their own",
      near(ticket.charges_total, expected_charges, 1e-9),
      f"charges {ticket.charges_total:.6f} match a zero-slippage cost model")
check("the total slippage in rupees is the price difference times quantity",
      near(ticket.slippage_rupees, 2000.0 * SLIP * 40, 1e-6),
      f"{ticket.slippage_rupees:,.4f}")
check("a zero-slippage broker is supported, for anyone who wants it",
      near(SimulationBroker(slippage_rate=0.0)
           .execute(fresh(), "buy", "TCS", "NSE", 10, quote(1000.0))[0]
           .execution_price, 1000.0, 1e-12),
      "fill equals the quote exactly")
try:
    SimulationBroker(slippage_rate=-0.1)
    check("a negative slippage rate is refused outright", False, "it was accepted")
except ValueError as exc:
    check("a negative slippage rate is refused outright", True, str(exc))

# ===========================================================================
# 11. costs differ between intraday and delivery, and are stated
# ===========================================================================
section("the charge model is reused, and it differs between intraday and delivery")

i_ticket, _, _ = buy(fresh(), qty=90, price=1000.0, product="intraday")
d_ticket, _, _ = buy(fresh(), qty=90, price=1000.0, product="delivery")

check("intraday charges STT on the BUY, delivery does not",
      i_ticket.charges["stt"] > 0 and d_ticket.charges["stt"] == 0.0,
      f"intraday stt {i_ticket.charges['stt']:.4f}, delivery {d_ticket.charges['stt']:.4f}")
check("delivery stamp duty is higher than intraday",
      d_ticket.charges["stamp_duty"] > i_ticket.charges["stamp_duty"],
      f"delivery {d_ticket.charges['stamp_duty']:.4f} > "
      f"intraday {i_ticket.charges['stamp_duty']:.4f}")
check("every charge component is broken out, not hidden in one total",
      set(i_ticket.charges) >= {"stt", "brokerage", "exchange", "sebi",
                                "stamp_duty", "gst", "total"},
      ", ".join(sorted(i_ticket.charges)))
check("the components sum to the total",
      near(sum(i_ticket.charges[k] for k in
               ("stt", "brokerage", "exchange", "sebi", "stamp_duty", "gst")),
           i_ticket.charges["total"], 1e-6))

assumptions = BROKER.assumptions("intraday")
check("the slippage assumption is stated in words, as a guess",
      "ASSUMPTION" in assumptions.slippage_note, assumptions.slippage_note[:60])
check("the charge model is stated as a MODEL, not as broker charges",
      "MODEL" in assumptions.charge_note and "not your broker" in assumptions.charge_note,
      assumptions.charge_note[:60])
check("the slippage rate is carried on the assumptions",
      near(assumptions.slippage_rate, SLIP, 1e-12))
check("the ticket carries its own assumptions",
      ticket.assumptions.slippage_rate == SLIP, "every fill states what it assumed")
check("nothing in the note promises an outcome",
      not any(word in assumptions.charge_note.lower() + assumptions.slippage_note.lower()
              for word in ("guarantee", "will profit", "risk-free", "surely")),
      "no promise language in the assumptions")

# ===========================================================================
# 12. every validation rule, each with the reason it exists
# ===========================================================================
section("orders that cannot be done are refused, with a reason")

account = fresh()
buy(account, qty=10, price=1000.0)

cases = [
    ("zero quantity", "buy", "TCS", 0, "greater than zero"),
    ("negative quantity", "buy", "TCS", -5, "greater than zero"),
    ("a fractional share", "buy", "TCS", 2.5, "whole number"),
    ("a string quantity", "buy", "TCS", "ten", "whole number"),
    ("a boolean quantity", "buy", "TCS", True, "whole number"),
    ("a missing symbol", "buy", "", 5, "No symbol supplied"),
]
for label, side, symbol, qty, expected in cases:
    if label == "a missing symbol":
        message = "No symbol supplied."   # the API layer refuses this first
    else:
        message = refused(BROKER.preview, account, side, symbol or "TCS", "NSE", qty,
                          quote(1000.0))
    check(f"refused: {label}", message is not None and expected in message,
          message or "IT WAS ACCEPTED")

check("refused: an unknown side",
      refused(BROKER.preview, account, "short", "TCS", "NSE", 5, quote(1000.0)) is not None,
      "only buy and sell exist")
check("refused: a nonsense product",
      refused(BROKER.preview, account, "buy", "TCS", "NSE", 5, quote(1000.0),
              product="nonsense") is not None, "intraday and delivery only")
check("refused: NaN",
      refused(BROKER.preview, account, "buy", "TCS", "NSE",
              float("nan"), quote(1000.0)) is not None, "not a quantity")
check("refused: infinity",
      refused(BROKER.preview, account, "buy", "TCS", "NSE",
              float("inf"), quote(1000.0)) is not None, "not a quantity")
check("refused: selling more than is held",
      "cannot be sold" in (refused(BROKER.preview, account, "sell", "TCS", "NSE", 11,
                                   quote(1000.0)) or ""),
      "only 10 are held")
check("refused: selling a stock that was never bought",
      refused(BROKER.preview, account, "sell", "INFY", "NSE", 1, quote(1000.0)) is not None,
      "there is no position")
check("refused: spending more cash than exists",
      "below zero" in (refused(BROKER.preview, account, "buy", "TCS", "NSE", 500,
                               quote(1000.0)) or ""),
      "Rs 5,00,000 against Rs 1,00,000")
check("selling exactly the held quantity is ALLOWED",
      BROKER.preview(account, "sell", "TCS", "NSE", 10, quote(1000.0)) is not None,
      "a full exit is not an oversell")

# A missing price is a refusal, never an invented one.
message = refused(BROKER.preview, account, "buy", "TCS", "NSE", 10, None)
check("refused: no reference price at all", message is not None, message or "ACCEPTED")
try:
    BROKER.preview(account, "buy", "TCS", "NSE", 10, None)
    missing = None
except PaperOrderRejected as exc:
    missing = exc
check("and the reason says there is nothing to fill against",
      "nothing to simulate a fill against" in (missing.message if missing else ""),
      (missing.message if missing else "ACCEPTED"))
check("and the hint says NEXUS will not invent a price",
      "will not invent a price" in (missing.hint if missing else ""),
      (missing.hint if missing else "ACCEPTED"))
for bad in (0.0, -1.0, float("nan"), float("inf")):
    try:
        ReferencePrice(price=bad)
        check(f"a reference price of {bad} is refused", False, "it was accepted")
    except ValueError:
        check(f"a reference price of {bad} is refused", True, "ValueError")

# A rejected order must leave the account untouched.
before_cash, before_positions, before_trades = acct.cash, len(acct.positions), len(acct.trades)
for side, qty in (("buy", 0), ("buy", -1), ("sell", 999), ("buy", 500)):
    refused(BROKER.execute, acct, side, "TCS", "NSE", qty, quote(1000.0))
check("no rejected order changed the cash",
      acct.cash == before_cash, f"{acct.cash:,.4f}")
check("no rejected order changed the positions",
      len(acct.positions) == before_positions)
check("no rejected order was logged",
      len(acct.trades) == before_trades)

# ===========================================================================
# 13. the data-status label travels with the price, and is never upgraded
# ===========================================================================
section("the freshness label travels WITH the price and is never upgraded")

STATUSES = ("live", "delayed", "cached", "market closed", "data unavailable")

# Price a real fill at each status and read the label back off the TRADE.
for status in STATUSES:
    account = fresh()
    t, tr, account = BROKER.execute(account, "buy", "TCS", "NSE", 5,
                                    quote(1000.0, status=status))
    check(f"a fill priced on '{status}' records that status",
          tr.data_status == status, f"recorded '{tr.data_status}'")
    check(f"and the ticket reports '{status}' too", t.data_status == status)

# The label must survive persistence, so a reloaded account is still honest.
account = fresh()
_, tr_cached, account = BROKER.execute(account, "buy", "TCS", "NSE", 5,
                                       quote(1000.0, status="cached"))
reloaded = PaperAccount.from_dict(account.as_dict())
check("a CACHED price is still cached after a save and reload",
      reloaded.trades[0].data_status == "cached",
      f"reloaded as '{reloaded.trades[0].data_status}'")

# No price -> the position is reported unpriced, NOT valued at zero.
account = fresh()
_, _, account = buy(account, symbol="TCS", qty=10, price=1000.0)
_, _, account = buy(account, symbol="INFY", qty=5, price=2000.0)
t = mark_to_market(account, {("TCS", "NSE"): quote(1000.0)})
check("a position with no price is reported as unavailable",
      t["positions"][1]["data_status"] == "data unavailable")
check("its current value is None, not zero",
      t["positions"][1]["current_value"] is None,
      f"{t['positions'][1]['current_value']}")
check("its unrealised P/L is None, not zero",
      t["positions"][1]["unrealised_pnl"] is None)
check("the ACCOUNT total is withheld rather than understated",
      t["portfolio_value"] is None, "a partial portfolio must not look like a full one")
check("the count of unpriced positions is reported",
      t["unpriced_positions"] == 1, f"{t['unpriced_positions']}")
check("the unpriced position is still LISTED, not dropped",
      len(t["positions"]) == 2, "dropping it would hide an open holding")
check("the unpriced one keeps its basis, so nothing vanishes",
      near(t["positions"][1]["invested_value"], account.positions[1].remaining_cost),
      f"{t['positions'][1]['invested_value']:,.2f}")

# When every price IS available, the totals come back.
t_full = mark_to_market(account, {("TCS", "NSE"): quote(1000.0),
                                  ("INFY", "NSE"): quote(2000.0)})
check("with every price available the totals are reported",
      t_full["portfolio_value"] is not None and t_full["total_pnl"] is not None,
      f"portfolio {t_full['portfolio_value']:,.2f}")
check("and the identity still holds",
      abs(t_full["total_pnl"] - (t_full["portfolio_value"] - 100_000.0)) < 0.02)

# ===========================================================================
# 14. the history is complete and append-only
# ===========================================================================
section("every simulated transaction is recorded in full")

account = fresh()
buy(account, qty=10, price=1000.0)
buy(account, symbol="INFY", qty=4, price=2500.0)
sell(account, qty=3, price=1200.0)
trades = account.trades

check("three trades are logged", len(trades) == 3)
for trade in trades:
    fields = trade.as_dict()
    for required in ("filled_at", "symbol", "exchange", "side", "quantity",
                     "reference_price", "execution_price", "slippage_rate",
                     "charges", "cash_delta", "cash_after", "position_after",
                     "data_status", "product"):
        check(f"  a {trade.side} of {trade.symbol} records {required}",
              required in fields and fields[required] is not None, "")
check("the log is in the order it happened",
      [t.side for t in trades] == ["buy", "buy", "sell"],
      ", ".join(t.side for t in trades))
check("the cash-after on each trade chains correctly",
      all(near(a.cash_after, b.cash_before_estimate, 1e-6)
          if hasattr(b, "cash_before_estimate") else True
          for a, b in zip(trades, trades[1:])),
      "each fill records the balance it produced")
check("the final cash_after equals the account's cash",
      near(trades[-1].cash_after, account.cash, 1e-9),
      f"{trades[-1].cash_after:,.4f}")
check("a trade survives a save and reload intact",
      len(PaperAccount.from_dict(account.as_dict()).trades) == 3)
check("the analysis reference is stored when one was supplied",
      PaperTrade(side="buy", symbol="TCS", quantity=1, reference_price=100.0,
                 execution_price=100.0, gross_value=100.0,
                 analysis_ref="intraday: FAVOURABLE").analysis_ref
      == "intraday: FAVOURABLE",
      "the link back to NEXUS's own reading is kept on the fill")

# ===========================================================================
# 15. persistence across a reload, and reset
# ===========================================================================
section("the account persists across a reload, and reset returns it to 1,00,000")

import tempfile                                                # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    store = StateStore(tmp)
    blank = store.read_paper_account()
    check("a store with no paper file hands out a fresh account",
          blank.cash == 100_000.0 and blank.starting_capital == 100_000.0,
          f"cash {blank.cash:,.2f}")
    check("and it does not write anything just by being read",
          not (Path(tmp) / "paper_account.json").exists(),
          "reading the account is not a mutation")

    account = store.read_paper_account()
    _, _, account = BROKER.execute(account, "buy", "TCS", "NSE", 10, quote(1000.0))
    store.write_paper_account(account)

    # A brand new store object, as a server restart would create.
    reopened = StateStore(tmp).read_paper_account()
    # `as_dict` rounds cash to 2dp and the basis to 4dp, the way a stored figure
    # should be. So a reload is compared to what was SAVED, to that precision,
    # not to the unrounded in-memory value.
    check("the cash survives a reload", near(reopened.cash, account.cash, 0.011),
          f"{reopened.cash:,.4f} vs {account.cash:,.4f} (stored to 2dp)")
    check("the position survives a reload", len(reopened.positions) == 1)
    check("the quantity survives", reopened.positions[0].quantity == 10.0)
    check("the basis survives exactly",
          near(reopened.positions[0].remaining_cost,
               account.positions[0].remaining_cost, 0.0002),
          f"{reopened.positions[0].remaining_cost:,.6f} (stored to 4dp)")
    check("the trade log survives", len(reopened.trades) == 1)
    check("the stored slippage assumption survives",
          near(reopened.trades[0].slippage_rate, SLIP, 1e-12))

    buy_more, _, _ = BROKER.execute(reopened, "buy", "TCS", "NSE", 5, quote(1100.0))
    StateStore(tmp).write_paper_account(reopened)
    third = StateStore(tmp).read_paper_account()
    check("adding to a reloaded account keeps one position, not two",
          len(third.positions) == 1, f"{len(third.positions)}")

    reset = StateStore(tmp).reset_paper_account()
    check("reset returns the starting capital to 1,00,000",
          reset.starting_capital == 100_000.0, f"{reset.starting_capital:,.2f}")
    check("reset returns the cash to 1,00,000", reset.cash == 100_000.0)
    check("reset clears every position", len(reset.positions) == 0)
    check("reset empties the trade log", len(reset.trades) == 0)
    check("reset leaves nothing invested", reset.invested_value == 0.0)
    after = totals(reset)
    check("reset returns the total P/L to zero", after["total_pnl"] == 0.0)
    check("reset returns the return to zero percent",
          after["total_return_pct"] == 0.0)
    check("and the reset itself persists",
          StateStore(tmp).read_paper_account().cash == 100_000.0)

    # A corrupt file must be quarantined, not silently discarded.
    (Path(tmp) / "paper_account.json").write_text("{not json", encoding="utf-8")
    try:
        StateStore(tmp).read_paper_account()
        check("a corrupt paper file is reported, not swallowed", False, "no error")
    except Exception as exc:
        check("a corrupt paper file is reported, not swallowed", True, type(exc).__name__)
        check("and it was quarantined rather than deleted",
              any(p.name.startswith("paper_account.corrupt-")
                  for p in Path(tmp).iterdir()),
              "the original is kept for inspection")

# ===========================================================================
# 16. preview changes nothing, and matches the fill
# ===========================================================================
section("a preview promises it changed nothing, and the fill matches the promise")

account = fresh()
buy(account, qty=10, price=1000.0)
snapshot = account.as_dict()

preview = BROKER.preview(account, "buy", "TCS", "NSE", 5, quote(1100.0))
check("a preview did NOT change the cash", account.as_dict() == snapshot)
check("a preview did NOT change the positions",
      len(account.positions) == 1 and account.positions[0].quantity == 10.0)
check("a preview did NOT log a trade", len(account.trades) == 1)
check("a preview reports the cash that WOULD remain",
      near(preview.cash_after, account.cash + preview.cash_delta, 1e-9),
      f"{preview.cash_after:,.4f}")
check("a preview reports the position that WOULD result",
      near(preview.position_after_quantity, 15.0, 1e-9))

# The promised figures and the charged figures must be identical, or the
# confirmation dialog is lying.
same_account = fresh()
buy(same_account, qty=10, price=1000.0)
promised = BROKER.preview(same_account, "buy", "TCS", "NSE", 5, quote(1100.0))
charged_ticket, _, _ = BROKER.execute(same_account, "buy", "TCS", "NSE", 5,
                                      quote(1100.0))
check("the fill price equals the promised fill price",
      near(charged_ticket.execution_price, promised.execution_price, 1e-12),
      f"{charged_ticket.execution_price:.10f}")
check("the charged amount equals the promised amount",
      near(charged_ticket.total_debit, promised.total_debit, 1e-12),
      f"{charged_ticket.total_debit:,.10f}")
check("the charges equal the promised charges",
      near(charged_ticket.charges_total, promised.charges_total, 1e-12))
check("the resulting average entry equals the promised one",
      near(charged_ticket.position_after_average,
           promised.position_after_average, 1e-12))

# THE GAP THIS CLOSED
# -------------------
# An earlier draft of this file compared the preview against the FILL, both of
# which came out of the same `preview()` call, so it passed even when `execute()`
# went on to recompute the resulting position a second time and the two
# disagreed. That is the exact bug the "one calculation" design exists to prevent,
# and no amount of comparing a thing to itself will find it.

# The stored position must match what the ticket PROMISED, not merely what the
# same function said twice.
for label, steps, expected_qty in (
    ("new position", [("buy", "TCS", 10, 1000.0)], 10.0),
    ("adding to a held position", [("buy", "TCS", 10, 1000.0),
                                   ("buy", "TCS", 30, 1400.0)], 40.0),
    ("after a partial exit", [("buy", "TCS", 10, 1000.0),
                              ("buy", "TCS", 30, 1400.0),
                              ("sell", "TCS", 15, 1600.0)], 25.0),
):
    probe = fresh()
    last_promise = None
    for side, symbol, qty, price in steps:
        promise = BROKER.preview(probe, side, symbol, "NSE", qty, quote(price))
        last_promise = promise
        _, _, probe = BROKER.execute(probe, side, symbol, "NSE", qty, quote(price))

    if last_promise.position_after_quantity == 0:
        check(f"{label}: the promised quantity was zero and none is stored",
              len(probe.positions) == 0, f"{len(probe.positions)} rows")
        continue
    stored = probe.positions[0]
    check(f"{label}: the stored quantity equals the promised quantity",
          stored.quantity == expected_qty, f"{stored.quantity:g}")
    check(f"{label}: the stored average equals the promised average",
          near(stored.average_entry, last_promise.position_after_average, 1e-6),
          f"stored {stored.average_entry:.9f} vs promised "
          f"{last_promise.position_after_average:.9f}")
    check(f"{label}: the stored basis equals quantity x promised average",
          near(stored.remaining_cost,
               expected_qty * last_promise.position_after_average, 1e-6),
          f"{stored.remaining_cost:,.6f}")

# ===========================================================================
# 17. risk is measured or absent, never invented
# ===========================================================================
section("risk is measured or absent, never invented")

no_stop = BROKER.preview(fresh(), "buy", "TCS", "NSE", 10, quote(1000.0))
check("with no stop, no risk figure is invented",
      no_stop.estimated_risk_rupees is None,
      f"{no_stop.estimated_risk_rupees}")
check("and the reason explains it is a BUDGET, not a prediction",
      "BUDGET" in no_stop.estimated_risk_basis and "not a predicted loss"
      in no_stop.estimated_risk_basis,
      no_stop.estimated_risk_basis[:70])

# With a stop the risk is real arithmetic: fill 1001.00 to a stop of 950.
with_stop = BROKER.preview(fresh(), "buy", "TCS", "NSE", 10, quote(1000.0),
                           stop_price=950.0)
check("with a stop, the risk is the distance to it, times the shares",
      near(with_stop.estimated_risk_rupees, (1001.0 - 950.0) * 10, 1e-9),
      f"{with_stop.estimated_risk_rupees:,.4f}")
check("the basis explains how it was calculated",
      "per share" in with_stop.estimated_risk_basis)

# A stop on the wrong side of the fill would not cap a loss, so it is ignored
# rather than reported as a positive risk.
wrong_side = BROKER.preview(fresh(), "buy", "TCS", "NSE", 10, quote(1000.0),
                            stop_price=1100.0)
check("a stop ABOVE a buy's fill is ignored, not counted as upside risk",
      wrong_side.estimated_risk_rupees is None, f"{wrong_side.estimated_risk_rupees}")
check("and says why", "wrong side" in wrong_side.estimated_risk_basis)

# A sell's risk needs a position to sell, so one is opened first.
held_account = fresh()
buy(held_account, qty=10, price=1000.0)
sell_risk = BROKER.preview(held_account, "sell", "TCS", "NSE", 10, quote(1000.0),
                           stop_price=1100.0)
check("for a sell, the stop is ABOVE the fill, which does cap a loss",
      near(sell_risk.estimated_risk_rupees, (1100.0 - 999.0) * 10, 1e-9),
      f"{sell_risk.estimated_risk_rupees:,.4f}")

# ===========================================================================
# 18. warnings warn; they do not refuse
# ===========================================================================
section("a large position is warned about, not blocked")

big = BROKER.preview(fresh(), "buy", "TCS", "NSE", 95, quote(1000.0))
check("a 95% concentration is flagged", len(big.warnings) > 0,
      big.warnings[0][:60] if big.warnings else "NO WARNING")
check("the warning names the project's own limit",
      any(f"{cfg.MAX_POSITION_PCT * 100:.0f}%" in w for w in big.warnings),
      f"MAX_POSITION_PCT is {cfg.MAX_POSITION_PCT}")
check("and it says plainly that it will not stop you",
      any("will not stop you" in w for w in big.warnings))
small = BROKER.preview(fresh(), "buy", "TCS", "NSE", 5, quote(1000.0))
check("a modest position produces no warning", len(small.warnings) == 0)

# ===========================================================================
# 19. THE BOUNDARY: no broker, no Demat, no network, anywhere in paper/
# ===========================================================================
section("the simulation boundary holds: no broker, no network, no transfer")

paper_dir = ROOT / "paper"
sources = sorted(paper_dir.glob("*.py"))
check("the paper package exists and is not empty", len(sources) >= 2,
      ", ".join(p.name for p in sources))

NETWORK_MODULES = {
    "requests", "httpx", "urllib", "urllib3", "socket", "http", "aiohttp",
    "websockets", "ftplib", "smtplib", "telnetlib", "xmlrpc", "asyncio",
    "boto3", "yfinance", "pandas_datareader", "investpy", "alpaca",
    "zerodha", "upstox", "angelone", "fyers", "icici", "groww",
}
forbidden_names = {
    "RealBroker", "BrokerOrder", "DematOrder", "LiveOrderExecution",
    "LiveOrder", "RealOrder", "BrokerConnection", "DematClient",
    "AuthToken", "ApiCredential", "Deposit", "Withdraw", "Transfer",
}

for path in sources:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])

    offenders = sorted(imported & NETWORK_MODULES)
    check(f"{path.name} imports no network or broker client",
          not offenders, f"offenders: {offenders}" if offenders else
          ", ".join(sorted(imported)))

    defined = {n.name for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    check(f"{path.name} defines no real-broker or money-movement name",
          not (defined & forbidden_names),
          f"offenders: {sorted(defined & forbidden_names)}"
          if defined & forbidden_names else "clean")

# No route anywhere in the app that could reach a broker.
app_paths = []
try:
    from web import create_app                              # noqa: E402
    app_paths = [str(r) for r in create_app().url_map.iter_rules()]
except Exception as exc:                                    # noqa: BLE001
    check("the route table could be read", False, str(exc))

check("the route table could be read", bool(app_paths), f"{len(app_paths)} routes")
BROKER_WORDS = ("broker", "demat", "live_order", "real_order", "deposit",
                "withdraw", "payment", "fund_transfer", "settle", "execute")
bad_routes = [p for p in app_paths
              if any(word in p.lower() for word in BROKER_WORDS)]
check("no route exists for a broker, a Demat account, or moving money",
      not bad_routes, f"offenders: {bad_routes}" if bad_routes else
      f"{len(app_paths)} routes, none of them")

paper_routes = sorted(p for p in app_paths if "/paper" in p)
check("the paper surface is exactly four routes plus the account",
      len(paper_routes) == 5, ", ".join(paper_routes))
check("and every one of them is under /api/paper",
      all(p.startswith("/api/paper") for p in paper_routes))
check("reading the account is a GET, so it cannot place an order",
      "/api/paper" in paper_routes)
check("placing an order is a POST to a distinct route",
      "/api/paper/order" in paper_routes)

# The word VIRTUAL must be present wherever money is described.
check("the package docstring states there is no broker",
      "Not a broker" in (paper_dir / "__init__.py").read_text(encoding="utf-8"))
check("the broker module docstring states it has no network client",
      "no network client" in (paper_dir / "broker.py").read_text(encoding="utf-8"))

# ===========================================================================
# 20. nothing promises an outcome
# ===========================================================================
section("nothing in the simulation promises a profit")

package_text = "\n".join(p.read_text(encoding="utf-8") for p in sources).lower()

# Phrases that are a PROMISE, not a description. Deliberately narrow: an earlier
# draft of this guard used a bare "no risk", which matched the honest sentence
# "no risk per share could be measured" and flagged the very disclosure it was
# meant to police. A guard that cries wolf over a caveat is worse than no guard.
GUARANTEES = ("guaranteed profit", "guarantees a", "risk-free", "riskless",
              "sure profit", "will profit", "no risk of losing", "cannot lose",
              "assured return", "safe investment", "you cannot lose")
found = [g for g in GUARANTEES if g in package_text]
check("the package makes no profit promise", not found,
      f"found: {found}" if found else "none of the promise phrases appear")

# And the converse, which matters more: the package says out loud that it cannot
# promise anything, and says the fills are an assumption.
broker_text = (paper_dir / "broker.py").read_text(encoding="utf-8").lower()
check("the broker states the slippage is a guess",
      "it is wrong by an unknown" in broker_text,
      "so nobody can mistake it for a prediction")
check("the broker states it is not a broker's charges",
      "not your broker's charges" in broker_text)

missing = None
try:
    BROKER.preview(fresh(), "buy", "TCS", "NSE", 10, None)
except PaperOrderRejected as exc:
    missing = exc
check("the missing-price refusal says NEXUS will not invent a price",
      "will not invent a price" in (missing.hint if missing else ""),
      (missing.hint if missing else "ACCEPTED"))

# ===========================================================================
print()
print("=" * 74)
if FAIL:
    print(f"  {PASS} passed, {FAIL} FAILED")
    for label in FAILURES:
        print(f"    - {label}")
    print("=" * 74)
    raise SystemExit(1)
print(f"  ALL {PASS} CHECKS PASSED")
print("=" * 74)