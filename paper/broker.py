"""
SIMULATION BROKER - the only place in NEXUS where a virtual order becomes a fill.

THE BOUNDARY
------------
This module is the simulation engine, and it is deliberately the *whole* of it.

    It has no network client.      No requests, urllib, httpx or socket.
    It has no broker adapter.      Nothing to connect an exchange to.
    It has no credentials.         There is nothing to authenticate against.
    It cannot settle or transfer.  It writes to one local JSON file.

The name is honest about what it is. `SimulationBroker` simulates a broker. If you
ever find yourself wanting to "just plug in a real broker here", that is the design
telling you it is not the right place: the accounting, the validation and the
pricing are all entangled with virtual cash that does not exist, so a real order
placed through this code would be priced by assumptions meant for a simulation.

HOW A PRICE BECOMES A FILL
--------------------------
Slippage is applied to the PRICE, not deducted separately afterwards, because that
is what slippage actually is: you do not get the price you were quoted.

    buy   execution = reference x (1 + slippage_rate)   -> you pay MORE
    sell  execution = reference x (1 - slippage_rate)   -> you receive LESS

Both directions are adverse, always. The rate is one number and it is applied in
one place, so a fill can never be accidentally favourable.

`calculate_costs` is called with `slippage_rate=0.0` on purpose. It would otherwise
compute its own slippage from the value, and slippage would be counted twice - once
in the price and once in the charges - quietly inflating every loss and flattering
every profit by the same amount, which is exactly the sort of quiet bias a
simulator must not have.

CHARGES ARE IN THE COST BASIS
-----------------------------
Buy-side charges are added to `remaining_cost`, so `average_entry` sits above the
fill price. That is how a broker's average-price figure behaves, and it means an
untouched position already shows a small unrealised loss: the charges were spent.
This is not a bug and it is not NEXUS being pessimistic. It is what the money did.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import config as cfg
from data.costs import calculate_costs
from store.state import PaperAccount, PaperPosition, PaperTrade

# Two decimal places is what a contract note shows, but holding the FULL value
# through every intermediate step and rounding only for display is what stops a
# long run of trades from accumulating a visible drift against the cash balance.
_DISPLAY = 2


class PaperOrderRejected(Exception):
    """
    An order the simulation refuses.

    Refusals are for things that cannot be done, not for things that look unwise.
    Selling shares you do not hold is impossible; buying a stock whose price could
    not be fetched is unknowable. A position that merely looks large is a warning
    on the ticket, not a refusal, because a simulation that argues with the person
    using it teaches them less than one that shows them what they are doing.
    """

    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


@dataclass(frozen=True)
class SimulationAssumptions:
    """
    Exactly what this fill assumed, kept so the trade can show it later.

    Stored on every PaperTrade, not held as global state, so that changing the
    model tomorrow does not silently restate what happened last week.
    """

    slippage_rate: float
    product: str
    charge_note: str
    slippage_note: str

    def as_dict(self) -> dict:
        return {
            "slippage_rate": round(self.slippage_rate, 8),
            "slippage_pct": round(self.slippage_rate * 100, 4),
            "product": self.product,
            "charge_note": self.charge_note,
            "slippage_note": self.slippage_note,
        }


@dataclass(frozen=True)
class ReferencePrice:
    """
    The price the simulation is asked to fill against, and how current it is.

    The freshness travels WITH the price and is never dropped. That is the whole
    point of passing it in rather than looking it up here: this module has no way
    to fetch anything, so it cannot accidentally present a cached price as live -
    it can only repeat the label the caller gave it, and a caller that has no
    label gets `data unavailable`.
    """

    price: float
    as_of: str = ""
    data_status: str = "data unavailable"
    data_status_note: str = ""
    previous_close: Optional[float] = None
    market_state: Optional[str] = None

    def __post_init__(self):
        price = float(self.price)
        if price != price or price in (float("inf"), float("-inf")):
            raise ValueError("A reference price must be a finite number.")
        if price <= 0:
            raise ValueError(f"A reference price must be greater than zero, got {price}.")
        object.__setattr__(self, "price", price)
        object.__setattr__(self, "as_of", str(self.as_of or ""))
        object.__setattr__(self, "data_status", str(self.data_status or "data unavailable"))
        object.__setattr__(self, "data_status_note", str(self.data_status_note or ""))
        object.__setattr__(self, "previous_close",
                           None if self.previous_close is None else float(self.previous_close))
        object.__setattr__(self, "market_state",
                           str(self.market_state or "") or None)


@dataclass(frozen=True)
class OrderTicket:
    """
    What an order would cost, priced but NOT executed.

    This is what the confirmation dialog shows. `preview()` returns it without
    touching the account, so opening a ticket and walking away changes nothing -
    and because `execute()` prices through the same function, the number you
    confirmed and the number you were charged cannot differ.
    """

    side: str
    symbol: str
    exchange: str
    quantity: float
    product: str
    reference_price: float
    reference_as_of: str
    data_status: str
    data_status_note: str
    execution_price: float
    gross_value: float
    slippage_rate: float
    slippage_rupees: float
    charges: dict
    charges_total: float
    cash_delta: float
    available_cash: float
    cash_after: float
    position_after_quantity: float
    position_after_average: float
    held_quantity: float
    cost_basis_removed: float
    expected_realised_pnl: float
    #: Rupee risk, when a stop was supplied. `None` means no stop was known, and
    #: the UI must say so rather than print a number that was never measured.
    estimated_risk_rupees: Optional[float]
    estimated_risk_basis: str
    assumptions: SimulationAssumptions
    warnings: list = field(default_factory=list)

    @property
    def total_debit(self) -> float:
        """Cash leaving the account, if this is a buy."""
        return self.gross_value + self.charges_total

    @property
    def net_proceeds(self) -> float:
        """Cash arriving in the account, if this is a sell."""
        return self.gross_value - self.charges_total

    def as_dict(self) -> dict:
        return {
            "side": self.side, "symbol": self.symbol, "exchange": self.exchange,
            "quantity": round(self.quantity, 4), "product": self.product,
            "reference_price": round(self.reference_price, 4),
            "reference_as_of": self.reference_as_of,
            "data_status": self.data_status,
            "data_status_note": self.data_status_note,
            "execution_price": round(self.execution_price, 4),
            "gross_value": round(self.gross_value, _DISPLAY),
            "order_value": round(self.gross_value, _DISPLAY),
            "slippage_rate": round(self.slippage_rate, 8),
            "slippage_rupees": round(self.slippage_rupees, _DISPLAY),
            "charges": self.charges,
            "charges_total": round(self.charges_total, _DISPLAY),
            "total_debit": round(self.total_debit, _DISPLAY),
            "net_proceeds": round(self.net_proceeds, _DISPLAY),
            "cash_delta": round(self.cash_delta, _DISPLAY),
            "available_cash": round(self.available_cash, _DISPLAY),
            "cash_after": round(self.cash_after, _DISPLAY),
            "position_after_quantity": round(self.position_after_quantity, 4),
            "position_after_average": round(self.position_after_average, 4),
            "held_quantity": round(self.held_quantity, 4),
            "cost_basis_removed": round(self.cost_basis_removed, _DISPLAY),
            "expected_realised_pnl": round(self.expected_realised_pnl, _DISPLAY),
            "estimated_risk_rupees": (None if self.estimated_risk_rupees is None
                                      else round(self.estimated_risk_rupees, _DISPLAY)),
            "estimated_risk_basis": self.estimated_risk_basis,
            "assumptions": self.assumptions.as_dict(),
            "warnings": list(self.warnings),
        }


class SimulationBroker:
    """
    Prices and applies virtual orders against a virtual account.

    Holds no state of its own beyond the slippage rate it was constructed with.
    Every method takes the account it operates on, so a caller can price a ticket
    against the account it read and execute against a freshly re-read one, and the
    two cannot silently diverge.
    """

    def __init__(self, slippage_rate: float = None):
        rate = cfg.SLIPPAGE_RATE if slippage_rate is None else float(slippage_rate)
        if rate < 0:
            raise ValueError(f"slippage_rate cannot be negative, got {rate}.")
        self.slippage_rate = rate

    # -- assumptions ------------------------------------------------------
    def assumptions(self, product: str) -> SimulationAssumptions:
        """The stated assumptions for this product, for display on every ticket."""
        product = _normalise_product(product)
        return SimulationAssumptions(
            slippage_rate=self.slippage_rate,
            product=product,
            charge_note=(
                "Modelled from published Indian rates via data.costs.py - STT, "
                "brokerage (capped at Rs 20 for intraday, as some brokers apply), "
                "exchange transaction charges, SEBI charges, stamp duty on the buy "
                "only, and 18% GST on brokerage and statutory charges but not on STT "
                "or stamp duty. This is a MODEL of what a contract note would show. "
                "It is not your broker's charges and it is not a quote from one."
            ),
            slippage_note=(
                f"Slippage is an adverse-fill ASSUMPTION of "
                f"{self.slippage_rate * 100:.4f}% applied to the price, not to the "
                f"charges: a buy fills above the quoted price and a sell fills below "
                f"it. It is a guess about the fill, and it is wrong by an unknown "
                f"amount in both directions. Real fills on liquid NSE names are often "
                f"tighter than this and sometimes far worse."
            ),
        )

    # -- pricing ----------------------------------------------------------
    def _price(self, side: str, quantity: float, quote: ReferencePrice,
               product: str) -> tuple:
        """
        The one place a quoted price becomes a fill price.

        Returns `(execution_price, gross_value, slippage_rupees, cost_object)`.
        Both `preview` and `execute` come through here, so the price you were shown
        is the price you were charged.

        `product` is a parameter, not read off `self`, on purpose. Intraday and
        delivery are charged differently, and a pricing function that depended on
        mutable instance state would be one refactor away from quietly charging the
        wrong rate to the wrong side.
        """
        # Adverse in both directions. One rate, one line, no sign to get wrong.
        if side == "buy":
            execution_price = quote.price * (1.0 + self.slippage_rate)
        else:
            execution_price = quote.price * (1.0 - self.slippage_rate)
        if execution_price <= 0:
            raise PaperOrderRejected(
                f"Slippage of {self.slippage_rate * 100:.2f}% would take the "
                f"{side} price to {execution_price:.4f}, which is not a price.",
                hint="This only happens at absurd slippage rates.",
            )
        gross_value = execution_price * quantity
        # slippage_rate=0.0 on purpose: slippage is already in execution_price, and
        # passing it again would charge it twice.
        costs = calculate_costs(
            value=gross_value, side=side, product=product, slippage_rate=0.0)
        # Slippage is a COST, so it is reported as a positive magnitude.
        #
        # A signed figure would be worse than useless here: a buy fills above the
        # quote so `gross - quote x qty` is positive, and a sell fills below it so
        # the same expression is negative - which renders as "-Rs 12.73 of
        # slippage" beside a fill that genuinely cost money. Slippage is adverse in
        # both directions by construction (see above), so its magnitude is the only
        # honest way to state what it cost.
        slippage_rupees = abs(gross_value - quote.price * quantity)
        return execution_price, gross_value, slippage_rupees, costs

    # -- the public surface ----------------------------------------------
    def preview(self, account: PaperAccount, side: str, symbol: str, exchange: str,
                quantity: Any, quote: ReferencePrice, product: str = "delivery",
                stop_price: Optional[float] = None) -> OrderTicket:
        """
        Price an order WITHOUT executing it.

        Changes nothing. This is what the confirmation dialog renders, so opening a
        ticket, reading it and closing it has no effect on the account.
        """
        side, product, quantity = self._validate(account, side, symbol, exchange,
                                                quantity, quote, product)
        symbol = _ticker(symbol, exchange)
        exchange = _exchange(symbol, exchange)
        held = account.find(symbol, exchange)
        held_qty = held.quantity if held else 0.0

        # The buy branch and the sell branch differ ONLY in the cash sign and in
        # whether a cost basis comes off. Everything else is shared, so a buy and a
        # sell of the same quantity are priced by the same code and cannot drift
        # apart in how they treat costs.
        execution_price, gross_value, slip_rupees, costs = self._price(
            side, quantity, quote, product)

        warnings: list = []
        charges_total = costs.charges

        if side == "buy":
            cash_delta = -(gross_value + charges_total)
            # Buy charges join the basis. That is what makes average_entry sit
            # above the fill price, and why an untouched position is never exactly
            # break-even.
            basis_added = -cash_delta
            if held:
                new_qty = held.quantity + quantity
                new_cost = held.remaining_cost + basis_added
                after_qty, after_avg = new_qty, new_cost / new_qty
            else:
                after_qty, after_avg = quantity, basis_added / quantity
            # A buy never removes a basis. It only adds one.
            basis_removed = 0.0
            realised = 0.0
            warnings.extend(self._concentration_warnings(account, symbol, exchange,
                                                         basis_added))
        else:
            if held is None:
                raise PaperOrderRejected(
                    f"{_describe(symbol, exchange)} is not in the virtual portfolio, "
                    f"so there is nothing to sell.",
                    hint="Sell is only possible against a position a paper buy opened.")
            basis_removed = held.remaining_cost * (quantity / held.quantity)
            net_proceeds = gross_value - charges_total
            cash_delta = net_proceeds
            realised = net_proceeds - basis_removed
            after_qty = held.quantity - quantity
            if after_qty <= 1e-9:
                after_qty = 0.0
                after_avg = 0.0
            else:
                after_avg = (held.remaining_cost - basis_removed) / after_qty

        cash_after = account.cash + cash_delta
        if cash_after < -1e-6:
            # Unreachable for a buy, which _validate already gates. Kept because a
            # silent negative balance is the one arithmetic failure a virtual account
            # must never have.
            raise PaperOrderRejected(
                f"This order would leave the virtual balance at "
                f"{cash_after:.2f}, below zero.")

        risk_rupees, risk_basis = self._risk(
            side, quantity, execution_price, stop_price, account)

        return OrderTicket(
            side=side,
            symbol=_ticker(symbol, exchange),
            exchange=exchange,
            quantity=quantity,
            product=product,
            reference_price=quote.price,
            reference_as_of=quote.as_of,
            data_status=quote.data_status,
            data_status_note=quote.data_status_note,
            execution_price=execution_price,
            gross_value=gross_value,
            slippage_rate=self.slippage_rate,
            slippage_rupees=slip_rupees,
            charges=_charge_dict(costs),
            charges_total=charges_total,
            cash_delta=cash_delta,
            available_cash=account.cash,
            cash_after=cash_after,
            position_after_quantity=after_qty,
            position_after_average=after_avg,
            held_quantity=held_qty,
            cost_basis_removed=basis_removed,
            expected_realised_pnl=realised,
            estimated_risk_rupees=risk_rupees,
            estimated_risk_basis=risk_basis,
            assumptions=self.assumptions(product),
            warnings=warnings,
        )

    def execute(self, account: PaperAccount, side: str, symbol: str, exchange: str,
                quantity: Any, quote: ReferencePrice, product: str = "delivery",
                stop_price: Optional[float] = None,
                analysis_ref: str = "") -> tuple:
        """
        Price the order, then apply it.

        Returns `(ticket, trade, account)`. The ticket is the same object the
        preview produced, so what is shown after the fill is what was confirmed
        before it.

        Mutates `account` only after every validation has passed, so a rejected
        order leaves it exactly as it was.
        """
        ticket = self.preview(account, side, symbol, exchange, quantity, quote,
                              product=product, stop_price=stop_price)

        exchange = ticket.exchange
        held = account.find(ticket.symbol, exchange)

        if ticket.side == "buy":
            # The ticket's OWN figure for the resulting position is applied, not a
            # recomputation of it. The preview and the fill therefore cannot drift
            # apart: there is one calculation, and this line consumes its result
            # rather than repeating it.
            if held:
                held.quantity = ticket.position_after_quantity
                held.remaining_cost = round(
                    ticket.position_after_average * ticket.position_after_quantity, 6)
            else:
                account.positions.append(PaperPosition(
                    symbol=ticket.symbol, exchange=exchange,
                    quantity=ticket.position_after_quantity,
                    remaining_cost=round(
                        ticket.position_after_average * ticket.position_after_quantity, 6),
                    product=ticket.product,
                ))
            realised = 0.0
            basis_removed = 0.0
        else:
            held.quantity = ticket.position_after_quantity
            if held.quantity <= 1e-9:
                # A closed position is REMOVED, not stored at zero. A zero-quantity
                # row would show up in the portfolio as an empty holding and would
                # make "open positions" count wrong.
                account.positions.remove(held)
            else:
                held.remaining_cost = round(
                    ticket.position_after_average * ticket.position_after_quantity, 6)
            realised = ticket.expected_realised_pnl
            basis_removed = ticket.cost_basis_removed

        account.cash = round(account.cash + ticket.cash_delta, 6)

        trade = PaperTrade(
            side=ticket.side,
            symbol=ticket.symbol,
            exchange=exchange,
            quantity=ticket.quantity,
            reference_price=ticket.reference_price,
            execution_price=ticket.execution_price,
            gross_value=ticket.gross_value,
            slippage_rate=ticket.slippage_rate,
            slippage_rupees=ticket.slippage_rupees,
            charges=ticket.charges_total,
            cash_delta=ticket.cash_delta,
            cost_basis_removed=basis_removed,
            realised_pnl=realised,
            cash_after=account.cash,
            position_after=(next((p.quantity for p in account.positions
                                  if p.symbol == ticket.symbol
                                  and p.exchange == exchange), 0.0)),
            product=ticket.product,
            data_status=ticket.data_status,
            data_status_note=ticket.data_status_note,
            analysis_ref=analysis_ref,
        )
        account.trades.append(trade)
        return ticket, trade, account

    # -- validation -------------------------------------------------------
    def _validate(self, account: PaperAccount, side: str, symbol: str, exchange: str,
                  quantity: Any, quote: Optional[ReferencePrice],
                  product: str) -> tuple:
        """
        Everything that must be true before a price is even looked at.

        Returns `(side, product, quantity)`. Raises `PaperOrderRejected` otherwise.
        Validation runs before any pricing so a bad order cannot half-apply.
        """
        side = str(side or "").strip().lower()
        if side not in ("buy", "sell"):
            raise PaperOrderRejected(
                f"side must be 'buy' or 'sell', got {side!r}.",
                hint="NEXUS only simulates paper orders.")

        symbol = str(symbol or "").strip()
        if not symbol:
            raise PaperOrderRejected("No stock was named on the order.",
                                     hint="Pass ?symbol=RELIANCE")

        if quote is None:
            raise PaperOrderRejected(
                f"No reference price is available for {_describe(symbol, exchange)}, "
                f"so there is nothing to simulate a fill against.",
                hint="NEXUS will not invent a price. Try again when the provider "
                     "can reach the market, or pick another stock.")

        # Rejects zero, negative, NaN, infinity, "10", 10.5 and 10.0 - and accepts
        # the int 10. Fractional shares do not exist on an Indian cash segment, and
        # allowing them would quietly produce a position you could never really hold.
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            raise PaperOrderRejected(
                f"quantity must be a whole number of shares, got {quantity!r}.")
        if quantity != quantity or quantity in (float("inf"), float("-inf")):
            raise PaperOrderRejected(f"quantity must be a finite number, got {quantity!r}.")
        if float(quantity) <= 0:
            raise PaperOrderRejected(
                f"quantity must be greater than zero, got {quantity}.",
                hint="There is no such thing as a zero or negative paper order.")
        if float(quantity) != int(quantity):
            raise PaperOrderRejected(
                f"quantity must be a whole number of shares, got {quantity}.",
                hint="Fractional shares are not traded on the Indian cash segment.")
        quantity = float(int(quantity))

        product = _normalise_product(product)

        if side == "sell":
            held = account.find(symbol, exchange)
            if held is None:
                raise PaperOrderRejected(
                    f"{_describe(symbol, exchange)} is not in the virtual portfolio, "
                    f"so there is nothing to sell.",
                    hint="Only a paper buy can open a position to sell.")
            if quantity > held.quantity + 1e-9:
                raise PaperOrderRejected(
                    f"You hold {held.quantity:g} of {_describe(symbol, exchange)} in "
                    f"the virtual portfolio, so {quantity:g} cannot be sold.",
                    hint=f"Sell at most {held.quantity:g}.")
        return side, product, quantity

    def _concentration_warnings(self, account: PaperAccount, symbol: str,
                                exchange: str, added_cost: float) -> list:
        """
        Soft flags, not refusals.

        `cfg.MAX_POSITION_PCT` and `cfg.MAX_CONCURRENT_POSITIONS` are existing
        project limits. They are surfaced here as warnings because a simulator that
        blocks a large order teaches the user to work around the simulator. The
        number is shown either way.
        """
        notes = []
        holding = account.find(symbol, exchange)
        exposure = (holding.remaining_cost if holding else 0.0) + added_cost
        if account.starting_capital > 0:
            share = exposure / account.starting_capital
            if share > cfg.MAX_POSITION_PCT:
                notes.append(
                    f"This would put {share * 100:.1f}% of virtual capital into one "
                    f"name. NEXUS's own concentration limit is "
                    f"{cfg.MAX_POSITION_PCT * 100:.0f}%, but this is a simulation and "
                    f"it will not stop you.")
        if holding is None and len(account.positions) >= cfg.MAX_CONCURRENT_POSITIONS:
            notes.append(
                f"That would be {len(account.positions) + 1} open positions at once. "
                f"NEXUS's own guideline is {cfg.MAX_CONCURRENT_POSITIONS}.")
        return notes

    def _risk(self, side: str, quantity: float, execution_price: float,
              stop_price: Optional[float],
              account: PaperAccount) -> tuple:
        """
        Rupee risk on this order, and the basis for the figure.

        With a stop, the risk is real arithmetic: the distance from the fill to the
        stop, times the shares. Without one, there is no measured risk to report, so
        the figure is `None` and the basis says why. A number is never invented to
        fill the gap - `None` reaching the UI is the honest outcome, and the UI
        shows the sizing budget instead.
        """
        if stop_price is None:
            return None, (
                "No stop was supplied, so no risk per share could be measured. "
                f"NEXUS's sizing guideline is {cfg.RISK_PER_TRADE_PCT * 100:.1f}% of "
                f"capital per trade, which is "
                f"{cfg.RISK_PER_TRADE_PCT * account.starting_capital:,.0f} on this "
                f"account. That is a BUDGET for sizing, not a predicted loss.")
        stop = float(stop_price)
        if stop <= 0:
            return None, "The stop price supplied was not positive, so it was ignored."
        if side == "buy":
            per_share = execution_price - stop
        else:
            per_share = stop - execution_price
        if per_share < 0:
            return None, (
                f"The stop at {stop:,.2f} is on the wrong side of the fill for a "
                f"{side}, so it would not cap a loss. Ignored.")
        return per_share * quantity, (
            f"{per_share:,.2f} per share between the fill at {execution_price:,.2f} "
            f"and the stop at {stop:,.2f}, times {quantity:g} shares.")


# ---------------------------------------------------------------------------
# Marking the virtual portfolio to market
# ---------------------------------------------------------------------------
def mark_to_market(account: PaperAccount, prices: dict) -> dict:
    """
    Value the open positions against whatever prices the caller managed to fetch.

    `prices` maps (symbol, exchange) -> ReferencePrice. A position with no entry
    keeps its last known value and is reported as unavailable - it is NOT valued at
    zero and NOT dropped, because either would quietly understate the portfolio.

    Returns a dict with the per-position rows and the account totals.
    """
    rows = []
    invested = 0.0
    current_total = 0.0
    unrealised_total = 0.0
    unavailable = 0

    for position in account.positions:
        quote = prices.get((position.symbol, position.exchange))
        invested += position.remaining_cost
        average = position.average_entry

        if quote is None:
            # No price is not a price of zero. Carry the basis and say so.
            unavailable += 1
            rows.append({
                "symbol": position.symbol,
                "exchange": position.exchange,
                "product": position.product,
                "quantity": round(position.quantity, 4),
                "average_entry": round(average, 4),
                "current_price": None,
                "data_status": "data unavailable",
                "data_status_note": (
                    f"NEXUS could not fetch a current price for {position.symbol} "
                    f"right now. This position is still held; only its valuation is "
                    f"missing."),
                "invested_value": round(position.remaining_cost, _DISPLAY),
                "current_value": None,
                "unrealised_pnl": None,
                "unrealised_pct": None,
                "opened_at": position.opened_at,
            })
            continue

        current_value = quote.price * position.quantity
        unrealised = current_value - position.remaining_cost
        current_total += current_value
        unrealised_total += unrealised
        rows.append({
            "symbol": position.symbol,
            "exchange": position.exchange,
            "product": position.product,
            "quantity": round(position.quantity, 4),
            "average_entry": round(average, 4),
            "current_price": round(quote.price, 4),
            "reference_as_of": quote.as_of,
            "data_status": quote.data_status,
            "data_status_note": quote.data_status_note,
            "invested_value": round(position.remaining_cost, _DISPLAY),
            "current_value": round(current_value, _DISPLAY),
            "unrealised_pnl": round(unrealised, _DISPLAY),
            "unrealised_pct": (round(unrealised / position.remaining_cost * 100, 4)
                               if position.remaining_cost > 0 else None),
            "opened_at": position.opened_at,
        })

    realised = sum(t.realised_pnl for t in account.trades)
    portfolio_value = account.cash + current_total
    total_pnl = realised + unrealised_total
    return {
        "positions": rows,
        "starting_capital": round(account.starting_capital, _DISPLAY),
        "cash": round(account.cash, _DISPLAY),
        "invested_value": round(invested, _DISPLAY),
        "current_value": (round(current_total, _DISPLAY)
                          if unavailable == 0 else None),
        "portfolio_value": (round(portfolio_value, _DISPLAY)
                            if unavailable == 0 else None),
        "realised_pnl": round(realised, _DISPLAY),
        "unrealised_pnl": (round(unrealised_total, _DISPLAY)
                           if unavailable == 0 else None),
        "total_pnl": (round(total_pnl, _DISPLAY) if unavailable == 0 else None),
        "total_return_pct": (round(total_pnl / account.starting_capital * 100, 4)
                             if unavailable == 0 and account.starting_capital > 0
                             else None),
        "open_positions": len(account.positions),
        "completed_trades": len(account.trades),
        "unpriced_positions": unavailable,
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _normalise_product(product: str) -> str:
    value = str(product or "").strip().lower() or "delivery"
    if value not in ("intraday", "delivery"):
        raise PaperOrderRejected(
            f"product must be 'intraday' or 'delivery', got {product!r}.",
            hint="Intraday charges differ meaningfully from delivery charges, so the "
                 "simulation needs to know which one you mean.")
    return value


def _ticker(symbol: str, exchange: str) -> str:
    from data.symbols import describe_symbol
    return describe_symbol(symbol, exchange)["ticker"]


def _exchange(symbol: str, exchange: str) -> str:
    from data.symbols import describe_symbol
    return describe_symbol(symbol, exchange)["exchange"]


def _describe(symbol: str, exchange: str) -> str:
    return f"{_ticker(symbol, exchange)} ({str(exchange or 'NSE').upper()})"


def _charge_dict(costs) -> dict:
    """The full charge breakdown, so nothing is hidden inside a single total."""
    return {
        "stt": round(costs.stt, 4),
        "brokerage": round(costs.brokerage, 4),
        "exchange": round(costs.exchange, 4),
        "sebi": round(costs.sebi, 4),
        "stamp_duty": round(costs.stamp_duty, 4),
        "gst": round(costs.gst, 4),
        "total": round(costs.charges, 4),
    }