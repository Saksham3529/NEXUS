"""
USER STATE
==========
The watchlist and the open-portfolio book: the only state NEXUS keeps.

WHY A SEPARATE PACKAGE FROM `data/`
-----------------------------------
`storage/` is the on-disk directory for this state and `data/` is the market-data
layer. Putting code in `storage/` would recreate precisely the collision Phase 1
removed - user JSON sitting beside importable modules - so the code lives here
and the files live there.

WHAT IS DELIBERATELY NOT HERE
-----------------------------
No broker connection, and no order entry of any kind. This is a record of what
the user says they hold, kept so analysis can be read in the context of existing
positions. Nothing in NEXUS can place, modify or close a trade.

THE CORRUPT-FILE RULE
---------------------
If a state file cannot be parsed, it is MOVED ASIDE and the failure is reported.
It is never treated as an empty list.

That distinction matters more than it looks. A watchlist that silently resets to
empty looks like the user's watchlist was cleared; positions that silently reset
to empty look like their holdings were deleted. Renaming the bad file preserves
the evidence and lets the user recover it, and the error message says where the
file went.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import config as cfg
from data.symbols import describe_symbol, normalize_exchange

# Bumped when the on-disk shape changes. A file from an older version is
# migrated or rejected explicitly, never parsed on a guess.
SCHEMA_VERSION = 1

# Bounds, so one bad request cannot grow a file without limit or produce a
# watchlist the interface has to page through.
MAX_WATCHLIST = 50
MAX_POSITIONS = 200

WATCHLIST_FILE = "watchlist.json"
POSITIONS_FILE = "portfolio.json"

# The paper-trading account is ONE document, not a list of rows - cash, positions
# and trades belong together or not at all. It is stored as a single-item list so
# `_read`, `_write`, `_path` and `_quarantine` work on it unchanged, which means the
# paper account inherits the atomic write and the corrupt-file quarantine that the
# watchlist and portfolio already have, rather than needing a second persistence
# path with its own, weaker, guarantees.
PAPER_FILE = "paper_account.json"


class StateError(Exception):
    """A state file could not be read, written or validated."""

    def __init__(self, message: str, *, hint: str = "", backup: Optional[str] = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        #: Where a corrupt file was moved to, if that happened.
        self.backup = backup


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _coerce_number(value: Any, field_name: str) -> float:
    """Strict numeric coercion. A string 'abc' is an error, not a zero."""
    if isinstance(value, bool):
        raise StateError(f"{field_name} must be a number, got a boolean.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise StateError(f"{field_name} must be a number, got {value!r}.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise StateError(f"{field_name} must be a finite number.")
    return number


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
# INVARIANTS LIVE IN __post_init__, NOT IN from_dict
# ----------------------------------------------------
# These are frozen dataclasses, and `from_dict` is only ONE way to build them -
# the API constructs `WatchItem(...)` directly. Validating in `from_dict` alone
# therefore meant every directly-constructed record skipped validation entirely:
# `WatchItem(symbol="not a ticker!")` was accepted and stored verbatim, and a
# lowercase symbol stayed lowercase so it would never match a later removal.
#
# The invariant is now enforced at construction, so there is exactly one door
# into a valid record and no way around it. `__post_init__` runs on both paths.
#
# `object.__setattr__` is required because the dataclass is frozen - normal
# assignment raises.


@dataclass(frozen=True)
class WatchItem:
    """One symbol the user is tracking, and the horizon they care about."""

    symbol: str
    exchange: str = "NSE"
    horizon: str = "swing"
    added_at: str = field(default_factory=_now)

    def __post_init__(self):
        described = describe_symbol(self.symbol, self.exchange)
        object.__setattr__(self, "symbol", described["ticker"])
        object.__setattr__(self, "exchange", described["exchange"])
        object.__setattr__(self, "horizon", str(self.horizon or "swing").strip().lower() or "swing")

    def as_dict(self) -> dict:
        return {"symbol": self.symbol, "exchange": self.exchange,
                "horizon": self.horizon, "added_at": self.added_at}

    @classmethod
    def from_dict(cls, raw: dict) -> "WatchItem":
        if not isinstance(raw, dict):
            raise StateError(f"A watchlist entry must be an object, got {type(raw).__name__}.")
        symbol = str(raw.get("symbol", "")).strip()
        if not symbol:
            raise StateError("A watchlist entry is missing its symbol.")
        # The constructor does the validation and canonicalisation.
        return cls(symbol=symbol, exchange=raw.get("exchange", "NSE"),
                   horizon=raw.get("horizon", "swing"),
                   added_at=str(raw.get("added_at") or _now()))


@dataclass(frozen=True)
class Position:
    """
    One open position the user has recorded.

    This is a note the user keeps, not a broker statement. `quantity` and
    `average_price` are whatever they say they are; NEXUS computes P/L from
    them and from a price it fetched, and labels the result accordingly.
    """

    symbol: str
    exchange: str = "NSE"
    quantity: float = 0.0
    average_price: float = 0.0
    timeframe: str = ""
    note: str = ""
    added_at: str = field(default_factory=_now)

    def __post_init__(self):
        symbol = str(self.symbol or "").strip()
        if not symbol:
            raise StateError("A position is missing its symbol.")
        described = describe_symbol(symbol, self.exchange)
        object.__setattr__(self, "symbol", described["ticker"])
        object.__setattr__(self, "exchange", described["exchange"])

        quantity = _coerce_number(self.quantity, "quantity")
        if quantity <= 0:
            raise StateError(
                f"quantity must be greater than zero, got {quantity}.",
                hint="To record a closed position, remove it instead.",
            )
        object.__setattr__(self, "quantity", quantity)

        average_price = _coerce_number(self.average_price, "average_price")
        if average_price <= 0:
            raise StateError(
                f"average_price must be greater than zero, got {average_price}.",
                hint="A position bought at zero has no cost basis to compute P/L from.",
            )
        object.__setattr__(self, "average_price", average_price)

        object.__setattr__(self, "timeframe", str(self.timeframe or "").strip())
        object.__setattr__(self, "note", str(self.note or "").strip()[:280])

    @property
    def cost_basis(self) -> float:
        return self.quantity * self.average_price

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol, "exchange": self.exchange,
            "quantity": self.quantity, "average_price": self.average_price,
            "timeframe": self.timeframe, "note": self.note,
            "added_at": self.added_at,
            "cost_basis": round(self.cost_basis, 2),
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Position":
        if not isinstance(raw, dict):
            raise StateError(f"A position must be an object, got {type(raw).__name__}.")
        return cls(
            symbol=str(raw.get("symbol", "")).strip(),
            exchange=raw.get("exchange", "NSE"),
            quantity=raw.get("quantity", 0),
            average_price=raw.get("average_price", 0),
            timeframe=raw.get("timeframe", "") or "",
            note=raw.get("note", "") or "",
            added_at=str(raw.get("added_at") or _now()),
        )


# ---------------------------------------------------------------------------
# Paper trading
# ---------------------------------------------------------------------------
# EVERYTHING BELOW THIS LINE IS VIRTUAL MONEY.
#
# There is no broker connection, no Demat connection and no order route to an
# exchange anywhere in NEXUS. A "position" here is a record in this file that a
# simulation wrote and that a simulation reads back. Nothing here settles, nothing
# here can be withdrawn, and nothing here is reported to anybody but this machine.
#
# What IS real: the arithmetic. Cash, cost basis, weighted average entry, realised
# and unrealised P/L are computed exactly, and a loss is accounted for by exactly
# the same code path as a gain. The realism comes from honest bookkeeping against a
# real market price, not from a friendly outcome.


@dataclass
class PaperPosition:
    """
    One open virtual position.

    The cost basis INCLUDES the buy-side charges that were actually charged, which
    is why `average_entry` is higher than the fill price. That matches how a
    broker's average-price figure behaves, and it is why an unrealised P/L on an
    untouched position is already slightly negative: the charges were real money
    out of virtual cash.
    """

    symbol: str
    exchange: str = "NSE"
    quantity: float = 0.0
    #: Cost of the shares still held, in rupees, INCLUDING buy charges already paid.
    remaining_cost: float = 0.0
    product: str = "delivery"
    opened_at: str = field(default_factory=_now)

    def __post_init__(self):
        symbol = str(self.symbol or "").strip()
        if not symbol:
            raise StateError("A paper position is missing its symbol.")
        described = describe_symbol(symbol, self.exchange)
        object.__setattr__(self, "symbol", described["ticker"])
        object.__setattr__(self, "exchange", described["exchange"])

        quantity = _coerce_number(self.quantity, "quantity")
        if quantity <= 0:
            raise StateError(
                f"A paper position's quantity must be greater than zero, got {quantity}.",
                hint="A fully sold position is removed, not stored at zero.",
            )
        object.__setattr__(self, "quantity", quantity)

        cost = _coerce_number(self.remaining_cost, "remaining_cost")
        if cost < 0:
            raise StateError(
                f"remaining_cost cannot be negative, got {cost}.",
                hint="That would mean the shares were sold for more than they cost, "
                     "which is a profit, not a negative basis.",
            )
        object.__setattr__(self, "remaining_cost", cost)

        product = str(self.product or "").strip().lower() or "delivery"
        if product not in ("intraday", "delivery"):
            raise StateError(
                f"product must be 'intraday' or 'delivery', got {product!r}.")
        object.__setattr__(self, "product", product)

    @property
    def average_entry(self) -> float:
        """Cost per share held, charges included."""
        if self.quantity <= 0:
            return 0.0
        return self.remaining_cost / self.quantity

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol, "exchange": self.exchange,
            "quantity": self.quantity,
            "remaining_cost": round(self.remaining_cost, 4),
            "average_entry": round(self.average_entry, 4),
            "product": self.product, "opened_at": self.opened_at,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "PaperPosition":
        if not isinstance(raw, dict):
            raise StateError(
                f"A paper position must be an object, got {type(raw).__name__}.")
        return cls(
            symbol=str(raw.get("symbol", "")).strip(),
            exchange=raw.get("exchange", "NSE"),
            quantity=raw.get("quantity", 0),
            remaining_cost=raw.get("remaining_cost", 0),
            product=raw.get("product", "delivery"),
            opened_at=str(raw.get("opened_at") or _now()),
        )


@dataclass
class PaperTrade:
    """
    One completed simulated fill, exactly as the simulation priced it.

    Every assumption that produced this fill is stored on the trade, not on some
    global setting. If the slippage rate or the charge model changes tomorrow, a
    trade from last week still shows the numbers it was actually executed under,
    because the numbers are on the record.
    """

    side: str                       # "buy" or "sell"
    symbol: str
    exchange: str = "NSE"
    quantity: float = 0.0
    #: The price the market showed when the ticket was priced.
    reference_price: float = 0.0
    #: The price the simulation assumes it actually filled at, slippage included.
    execution_price: float = 0.0
    #: Price x quantity at the EXECUTION price.
    gross_value: float = 0.0
    slippage_rate: float = 0.0
    slippage_rupees: float = 0.0
    charges: float = 0.0            # brokerage + statutory taxes, this side only
    #: What left (buy) or arrived (sell) the virtual cash balance, charges included.
    cash_delta: float = 0.0
    cost_basis_removed: float = 0.0  # sell only: the slice of basis sold
    realised_pnl: float = 0.0         # sell only
    cash_after: float = 0.0
    position_after: float = 0.0
    product: str = "delivery"
    data_status: str = "data unavailable"
    data_status_note: str = ""
    #: A link back to whatever NEXUS said about this stock at the time, if any.
    analysis_ref: str = ""
    filled_at: str = field(default_factory=_now)

    def __post_init__(self):
        side = str(self.side or "").strip().lower()
        if side not in ("buy", "sell"):
            raise StateError(f"side must be 'buy' or 'sell', got {side!r}.")
        object.__setattr__(self, "side", side)

        symbol = str(self.symbol or "").strip()
        if not symbol:
            raise StateError("A paper trade is missing its symbol.")
        described = describe_symbol(symbol, self.exchange)
        object.__setattr__(self, "symbol", described["ticker"])
        object.__setattr__(self, "exchange", described["exchange"])

        quantity = _coerce_number(self.quantity, "quantity")
        if quantity <= 0:
            raise StateError(f"A paper trade's quantity must be greater than zero, got {quantity}.")
        object.__setattr__(self, "quantity", quantity)

        for name in ("reference_price", "execution_price", "gross_value"):
            value = _coerce_number(getattr(self, name), name)
            if value <= 0:
                raise StateError(f"{name} must be greater than zero, got {value}.")
            object.__setattr__(self, name, value)

        product = str(self.product or "").strip().lower() or "delivery"
        if product not in ("intraday", "delivery"):
            raise StateError(f"product must be 'intraday' or 'delivery', got {product!r}.")
        object.__setattr__(self, "product", product)

        object.__setattr__(self, "analysis_ref", str(self.analysis_ref or "")[:200])

    @property
    def total(self) -> float:
        """Turnover at the fill price, before charges."""
        return self.gross_value

    def as_dict(self) -> dict:
        return {
            "side": self.side, "symbol": self.symbol, "exchange": self.exchange,
            "quantity": round(self.quantity, 4),
            "reference_price": round(self.reference_price, 4),
            "execution_price": round(self.execution_price, 4),
            "gross_value": round(self.gross_value, 2),
            "slippage_rate": round(self.slippage_rate, 8),
            "slippage_rupees": round(self.slippage_rupees, 2),
            "charges": round(self.charges, 2),
            "cash_delta": round(self.cash_delta, 2),
            "cost_basis_removed": round(self.cost_basis_removed, 2),
            "realised_pnl": round(self.realised_pnl, 2),
            "cash_after": round(self.cash_after, 2),
            "position_after": round(self.position_after, 4),
            "product": self.product,
            "data_status": self.data_status,
            "data_status_note": self.data_status_note,
            "analysis_ref": self.analysis_ref,
            "filled_at": self.filled_at,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "PaperTrade":
        if not isinstance(raw, dict):
            raise StateError(f"A paper trade must be an object, got {type(raw).__name__}.")
        defaults = {
            "slippage_rate": 0.0, "slippage_rupees": 0.0, "charges": 0.0,
            "cash_delta": 0.0, "cost_basis_removed": 0.0, "realised_pnl": 0.0,
            "cash_after": 0.0, "position_after": 0.0,
            "product": "delivery", "data_status": "data unavailable",
            "data_status_note": "", "analysis_ref": "",
        }
        kwargs = {"side": raw.get("side"), "symbol": raw.get("symbol"),
                  "exchange": raw.get("exchange", "NSE"),
                  "quantity": raw.get("quantity", 0),
                  "reference_price": raw.get("reference_price", 0),
                  "execution_price": raw.get("execution_price", 0),
                  "gross_value": raw.get("gross_value", 0),
                  "filled_at": str(raw.get("filled_at") or _now())}
        for name, fallback in defaults.items():
            kwargs[name] = raw.get(name, fallback)
        return cls(**kwargs)


@dataclass
class PaperAccount:
    """
    The whole virtual account: cash, open positions and the trade log.

    `starting_capital` is written once, at creation, and a reset puts it back to
    `cfg.INITIAL_CAPITAL`. Nothing else may change it - a P/L can never rewrite the
    starting figure, because then a losing run would quietly shrink the base the
    return percentage is measured against.
    """

    starting_capital: float = cfg.INITIAL_CAPITAL
    cash: float = cfg.INITIAL_CAPITAL
    positions: list = field(default_factory=list)
    trades: list = field(default_factory=list)
    created_at: str = field(default_factory=_now)

    def __post_init__(self):
        capital = _coerce_number(self.starting_capital, "starting_capital")
        if capital <= 0:
            raise StateError(f"starting_capital must be greater than zero, got {capital}.")
        object.__setattr__(self, "starting_capital", capital)

        cash = _coerce_number(self.cash, "cash")
        if cash < 0:
            raise StateError(
                f"Virtual cash cannot be negative, got {cash}.",
                hint="An order is refused when it would cost more than the cash on hand.",
            )
        object.__setattr__(self, "cash", cash)

        # Set rather than sorted: the trade log is append-only and must stay in the
        # order it happened. Re-sorting by timestamp would silently rewrite history
        # if two fills landed in the same millisecond.
        object.__setattr__(self, "positions", list(self.positions or []))
        object.__setattr__(self, "trades", list(self.trades or []))

    def find(self, symbol: str, exchange: str = "NSE") -> Optional[PaperPosition]:
        """The open position for this symbol, or None."""
        described = describe_symbol(symbol, exchange)
        for position in self.positions:
            if (position.symbol == described["ticker"]
                    and position.exchange == described["exchange"]):
                return position
        return None

    @property
    def invested_value(self) -> float:
        """Cost basis of everything still open, buy charges included."""
        return sum(p.remaining_cost for p in self.positions)

    def as_dict(self) -> dict:
        return {
            "starting_capital": round(self.starting_capital, 2),
            "cash": round(self.cash, 2),
            "invested_value": round(self.invested_value, 2),
            "created_at": self.created_at,
            "positions": [p.as_dict() for p in self.positions],
            "trades": [t.as_dict() for t in self.trades],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "PaperAccount":
        if not isinstance(raw, dict):
            raise StateError(
                f"The paper account must be an object, got {type(raw).__name__}.")
        positions = []
        for index, item in enumerate(raw.get("positions") or []):
            try:
                positions.append(PaperPosition.from_dict(item))
            except StateError as exc:
                raise StateError(
                    f"Paper position {index + 1} is invalid: {exc.message}",
                    hint=exc.hint) from exc
        trades = []
        for index, item in enumerate(raw.get("trades") or []):
            try:
                trades.append(PaperTrade.from_dict(item))
            except StateError as exc:
                raise StateError(
                    f"Paper trade {index + 1} is invalid: {exc.message}",
                    hint=exc.hint) from exc
        return cls(
            starting_capital=raw.get("starting_capital", cfg.INITIAL_CAPITAL),
            cash=raw.get("cash", cfg.INITIAL_CAPITAL),
            positions=positions,
            trades=trades,
            created_at=str(raw.get("created_at") or _now()),
        )


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------
class StateStore:
    """
    JSON-backed list store, one file per list.

    Thread-safe, atomic on write, and honest about corruption. One lock guards
    both files; operations are sub-millisecond, so contention is irrelevant and
    correctness is worth more than the microseconds.

    Not a database, deliberately. These are two small lists of a few dozen rows
    that a human edits by hand and wants to be able to read, back up or correct
    in any text editor. SQLite would add a file format and a lock model to
    manage two arrays of dicts.
    """

    def __init__(self, directory: Path | str = cfg.DATA_DIR):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # -- raw I/O ---------------------------------------------------------
    def _path(self, name: str) -> Path:
        return self.directory / name

    def _read(self, name: str) -> list[dict]:
        """
        Read a list file.

        A missing file is an empty list - that is a first run, not an error.
        A malformed one is moved aside and raises, because silently returning
        empty would make the user's watchlist or positions look deleted.
        """
        path = self._path(name)
        if not path.exists():
            return []

        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StateError(
                f"Could not read {path.name}: {exc}",
                hint="Check the file is readable, or restore it from a backup.",
            ) from exc

        if not raw.strip():
            return []

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            backup = self._quarantine(path)
            raise StateError(
                f"{path.name} is not valid JSON ({exc.msg}, line {exc.lineno}).",
                hint=f"It has been moved to {backup.name} rather than discarded. "
                     "Fix or restore it, then reload.",
                backup=str(backup),
            ) from exc

        version = payload.get("version") if isinstance(payload, dict) else None
        if version != SCHEMA_VERSION:
            backup = self._quarantine(path)
            raise StateError(
                f"{path.name} was written by a different version of NEXUS "
                f"(found version {version!r}, expected {SCHEMA_VERSION}).",
                hint=f"It has been moved to {backup.name}. Start NEXUS on the "
                     "version that wrote it, or remove the file to begin fresh.",
                backup=str(backup),
            )

        items = payload.get("items")
        if not isinstance(items, list):
            backup = self._quarantine(path)
            raise StateError(
                f"{path.name} does not contain a list of items.",
                hint=f"It has been moved to {backup.name}.",
                backup=str(backup),
            )
        return items

    def _quarantine(self, path: Path) -> Path:
        """Move a bad file aside so nothing is lost, and return its new path."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = path.with_name(f"{path.stem}.corrupt-{stamp}{path.suffix}")
        try:
            os.replace(path, target)
        except OSError:
            # If it cannot even be moved, do not delete it either.
            return path
        return target

    def _write(self, name: str, items: list[dict]) -> None:
        """
        Write atomically.

        The handle is closed before the rename. On Windows a file cannot be
        replaced while any handle is open, and leaving the close to garbage
        collection has been observed to hold the file briefly - long enough for
        the next write to fail.
        """
        path = self._path(name)
        tmp = path.with_suffix(".tmp")
        payload = json.dumps(
            {"version": SCHEMA_VERSION, "updated_at": _now(), "items": items},
            indent=2, ensure_ascii=False,
        )
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
        os.replace(tmp, path)

    # -- typed access ----------------------------------------------------
    @staticmethod
    def _decode(raw_items: list[dict], record, label: str) -> list:
        """
        Turn stored dicts into records.

        A single bad row invalidates the whole file. That is harsh, and it is
        the right call: skipping rows would quietly show an incomplete
        portfolio, and a portfolio that looks complete while missing a position
        is worse than one that visibly failed to load.
        """
        out = []
        for index, raw in enumerate(raw_items):
            try:
                out.append(record.from_dict(raw))
            except StateError as exc:
                raise StateError(
                    f"Entry {index + 1} of the {label} is invalid: {exc.message}",
                    hint=exc.hint,
                ) from exc
        return out

    # -- watchlist -------------------------------------------------------
    def list_watchlist(self) -> list[WatchItem]:
        with self._lock:
            return self._decode(self._read(WATCHLIST_FILE), WatchItem, "watchlist")

    def add_to_watchlist(self, item: WatchItem) -> list[WatchItem]:
        with self._lock:
            current = self._decode(self._read(WATCHLIST_FILE), WatchItem, "watchlist")
            # Re-adding updates the entry rather than duplicating it. A
            # duplicate row would render twice and double-count nothing useful.
            replaced = False
            for index, existing in enumerate(current):
                if existing.symbol == item.symbol and existing.exchange == item.exchange:
                    current[index] = item
                    replaced = True
                    break
            if not replaced and len(current) >= MAX_WATCHLIST:
                raise StateError(
                    f"The watchlist already holds {MAX_WATCHLIST} symbols.",
                    hint=f"Remove one before adding another. The limit keeps the "
                         "page fast on this machine.",
                )
            if not replaced:
                current.append(item)
            self._write(WATCHLIST_FILE, [entry.as_dict() for entry in current])
            return current

    def remove_from_watchlist(self, symbol: str, exchange: str = "NSE") -> list[WatchItem]:
        described = describe_symbol(symbol, exchange)
        with self._lock:
            current = self._decode(self._read(WATCHLIST_FILE), WatchItem, "watchlist")
            kept = [e for e in current
                    if not (e.symbol == described["ticker"] and e.exchange == described["exchange"])]
            if len(kept) == len(current):
                raise StateError(
                    f"{described['ticker']} is not in the watchlist.",
                    hint="It may have already been removed.",
                )
            self._write(WATCHLIST_FILE, [entry.as_dict() for entry in kept])
            return kept

    # -- positions -------------------------------------------------------
    def list_positions(self) -> list[Position]:
        with self._lock:
            return self._decode(self._read(POSITIONS_FILE), Position, "portfolio")

    def upsert_position(self, position: Position) -> list[Position]:
        """Add a position, or add to an existing one for the same symbol."""
        with self._lock:
            current = self._decode(self._read(POSITIONS_FILE), Position, "portfolio")
            for index, existing in enumerate(current):
                if existing.symbol == position.symbol and existing.exchange == position.exchange:
                    # Weighted average, so buying more does not lose the basis.
                    merged_qty = existing.quantity + position.quantity
                    if merged_qty <= 0:
                        raise StateError("Merging would leave a zero-quantity position.")
                    merged_avg = (
                        (existing.cost_basis + position.cost_basis) / merged_qty
                    )
                    current[index] = Position(
                        symbol=position.symbol, exchange=position.exchange,
                        quantity=merged_qty, average_price=merged_avg,
                        timeframe=position.timeframe or existing.timeframe,
                        note=position.note or existing.note,
                    )
                    self._write(POSITIONS_FILE, [p.as_dict() for p in current])
                    return current

            if len(current) >= MAX_POSITIONS:
                raise StateError(
                    f"The portfolio already holds {MAX_POSITIONS} positions.",
                    hint="Remove a closed position before adding another.",
                )
            current.append(position)
            self._write(POSITIONS_FILE, [p.as_dict() for p in current])
            return current

    def remove_position(self, symbol: str, exchange: str = "NSE") -> list[Position]:
        described = describe_symbol(symbol, exchange)
        with self._lock:
            current = self._decode(self._read(POSITIONS_FILE), Position, "portfolio")
            kept = [p for p in current
                    if not (p.symbol == described["ticker"] and p.exchange == described["exchange"])]
            if len(kept) == len(current):
                raise StateError(
                    f"{described['ticker']} is not in the portfolio.",
                    hint="It may have already been removed.",
                )
            self._write(POSITIONS_FILE, [p.as_dict() for p in kept])
            return kept


# -- paper trading ----------------------------------------------------
    # All virtual. See the banner above the paper records.
    def read_paper_account(self) -> PaperAccount:
        """
        The virtual account, or a fresh one.

        A missing file is NOT an error. It is what a first visit looks like, and
        the user gets their Rs 1,00,000 with no ceremony.
        """
        with self._lock:
            rows = self._read(PAPER_FILE)
            if not rows:
                return PaperAccount()
            if len(rows) > 1:
                # The paper account is one document. More than one means something
                # wrote a list where it should not have, and guessing which is
                # current could resurrect a deleted account.
                raise StateError(
                    f"{PAPER_FILE} contains {len(rows)} accounts; exactly one is expected.",
                    hint="It has been moved aside rather than discarded, so no "
                         "virtual money is lost. Restore or remove it, then reload.",
                    backup=str(self._quarantine(self._path(PAPER_FILE))),
                )
            return PaperAccount.from_dict(rows[0])

    def write_paper_account(self, account: PaperAccount) -> PaperAccount:
        """Persist the account through the same atomic write as everything else."""
        with self._lock:
            self._write(PAPER_FILE, [account.as_dict()])
            return account

    def reset_paper_account(self) -> PaperAccount:
        """
        Delete the virtual portfolio and trade log, and start again.

        Only ever called after an explicit confirmation. It is never called
        implicitly - a view reload, a restart or a failed order must not wipe it.
        """
        with self._lock:
            fresh = PaperAccount()
            self._write(PAPER_FILE, [fresh.as_dict()])
            return fresh


_default: Optional[StateStore] = None


def get_store() -> StateStore:
    """The shared store instance."""
    global _default
    if _default is None:
        _default = StateStore()
    return _default


def reset_store() -> None:
    """Drop the shared instance. For tests."""
    global _default
    _default = None