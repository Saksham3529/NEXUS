"""
TRADE SETUP
===========
Entry zone, stop zone, targets, risk/reward and validity conditions.

WHAT THIS IS, AND WHAT IT IS NOT
--------------------------------
This is an ANALYTICAL SCENARIO: "if you were treating this symbol at this
horizon, here is the structure that would have to hold, here is where the
thesis is wrong, and here is what the arithmetic works out to."

It is not a recommendation, not a prediction, and not a probability. Nothing in
this module knows what happens next. The words "guaranteed", "sure" and "risk
free" appear nowhere in NEXUS, and there are tests asserting that.

The three things most trade-setup calculators get wrong, and how this avoids them:

1. **A STOP IS NOT A GUARANTEE.**
   A stop-loss is an instruction to exit at a price IF the market trades there.
   A stock that gaps down opens below the stop and fills below it. Every setup
   here carries that warning, and `gap_behaviour` from the risk module is used
   to size it for the specific symbol rather than stated as boilerplate.

2. **RISK/REWARD AGAINST AN OPTIMISTIC TARGET IS MISLEADING.**
   "3:1" sounds compelling until you notice the 3R target is somewhere the
   price has never been. The headline risk/reward here is measured to the FIRST
   STRUCTURAL TARGET - a level price has actually reacted at - and the R-multiple
   ladder is shown separately as the optimistic case. Two rules follow:

     * when the first target is below 1R, that is stated plainly;
     * when there is NO structural target, the measured ratio is reported as
       absent rather than falling back to the 1R line, which is 1R by
       definition and would be a tautology wearing the authority of a
       measurement. RELIANCE currently has zero support levels, so this is a
       live case rather than a hypothetical one.

3. **SIZE WITH A REALISTIC STOP.**
   Position size is derived from the stop distance, which means a wide stop
   produces a small position. That is the correct behaviour and it is the whole
   point - sizing as though every stop can be executed exactly is how accounts
   are closed out.

BANDS, AND WHY THE RISK FIGURE IS THE WORST CASE
-----------------------------------------------
Both the entry and the stop are ranges, not points. The stated risk is the WORST
case across them - entry at the top of the entry zone, exit at the bottom of the
stop zone. Measuring to the midpoint looks tidier and is wrong in the expensive
direction, because a position sized on the best end of the range is roughly twice
the size the stop can absorb.

INSUFFICIENT DATA IS A REAL ANSWER
----------------------------------
A setup needs a trend direction, a price, a volatility measure, and at least one
structural level ON THE CORRECT SIDE OF PRICE. If any of those is missing, this
returns INSUFFICIENT DATA with the reason. It never produces a level from a
default, and it never resolves a mixed trend by picking a side.

NO SHORT SETUPS WITHOUT SAYING WHY SHORTING IS RESTRICTED
-----------------------------------------------------------
Bearish evidence produces a short scenario, but the note attached is not
decoration: delivery shorting in Indian equities is restricted, and intraday
shorts require a margin product. A "short TCS" line with no mention of that
would be misleading to the user this is built for.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    MIXED,
    NEUTRAL,
    DataQuality,
    Evidence,
)

# How far beyond a structural level the stop sits. A stop placed exactly AT a
# level gets triggered by ordinary noise around it, which is the most common way
# a correct setup fails.
_STOP_BUFFER_ATR = 0.35

# Half-width of an entry zone, as a fraction of ATR. Wide enough that the zone
# is a zone rather than a point, narrow enough to be actionable.
_ENTRY_ZONE_ATR = 0.25

# Minimum stop distance, as a fraction of price. A stop closer than this is
# inside the noise band of almost any intraday move.
_MIN_STOP_PCT = 0.004

# R multiples offered as the optimistic ladder.
_R_LADDER = (1.0, 2.0, 3.0)

DISCLAIMER = (
    "An analytical scenario, not a recommendation. A stop-loss is an instruction "
    "to exit IF the market trades there - a gap down fills below the stop. "
    "Targets are price levels, not forecasts. Historical structure does not "
    "predict future prices. Verify everything independently."
)


@dataclass(frozen=True)
class Zone:
    """A price band, not a point."""

    label: str
    low: float
    high: float
    rationale: str

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2.0

    def as_dict(self) -> dict:
        return {"label": self.label, "low": round(self.low, 2), "high": round(self.high, 2),
                "mid": round(self.mid, 2), "rationale": self.rationale}


@dataclass(frozen=True)
class Target:
    """One target level, with how it relates to the risk taken."""

    label: str
    price: float
    r_multiple: Optional[float]
    rationale: str

    def as_dict(self) -> dict:
        return {"label": self.label, "price": round(self.price, 2),
                "r_multiple": round(self.r_multiple, 2) if self.r_multiple is not None else None,
                "rationale": self.rationale}


@dataclass(frozen=True)
class Setup:
    """A complete analytical scenario, or a documented refusal to produce one."""

    symbol: str
    exchange: str
    horizon: str
    direction: str
    state: str
    entry: Optional[Zone] = None
    stop: Optional[Zone] = None
    targets: tuple[Target, ...] = ()
    risk_per_share: Optional[float] = None
    risk_reward_first_target: Optional[float] = None
    risk_reward_to_extreme: Optional[float] = None
    stop_pct: Optional[float] = None
    position_sizing: dict = field(default_factory=dict)
    validity: tuple[str, ...] = ()
    invalidation: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    quality: DataQuality = field(default_factory=DataQuality)
    disclaimer: str = DISCLAIMER

    @property
    def sufficient(self) -> bool:
        return self.state != INSUFFICIENT_DATA

    def as_dict(self) -> dict:
        # `is not None` rather than truthiness throughout: a legitimate 0.0
        # risk/reward is a finding, and treating it as missing would hide a
        # setup that pays nothing for its risk.
        def num(value, places):
            return round(value, places) if value is not None else None

        return {
            "symbol": self.symbol, "exchange": self.exchange,
            "horizon": self.horizon, "direction": self.direction,
            "state": self.state,
            "available": self.sufficient,
            "entry": self.entry.as_dict() if self.entry else None,
            "stop": self.stop.as_dict() if self.stop else None,
            "targets": [t.as_dict() for t in self.targets],
            "risk_per_share": num(self.risk_per_share, 2),
            "risk_reward_first_target": num(self.risk_reward_first_target, 2),
            "risk_reward_to_extreme": num(self.risk_reward_to_extreme, 2),
            "stop_pct": num(self.stop_pct, 4),
            "position_sizing": self.position_sizing,
            "validity": list(self.validity),
            "invalidation": list(self.invalidation),
            "warnings": list(self.warnings),
            "notes": list(self.notes),
            "quality": self.quality.as_dict(),
            "disclaimer": self.disclaimer,
        }


# ---------------------------------------------------------------------------
# Input extraction
# ---------------------------------------------------------------------------
def _require(results: dict[str, Evidence], module: str) -> Evidence | None:
    """A module's result, or None if it did not run or had no data."""
    module_result = results.get(module)
    if module_result is None or not module_result.sufficient:
        return None
    return module_result


def _insufficient(symbol, exchange, horizon, direction, reason, warnings=(), notes=()) -> Setup:
    return Setup(symbol=symbol, exchange=exchange, horizon=horizon,
                 direction=direction, state=INSUFFICIENT_DATA,
                 warnings=tuple(warnings), notes=tuple([reason, *notes]))


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def build_setup(
    results: dict[str, Evidence],
    symbol: str,
    exchange: str,
    horizon,
    account_size: float = 100_000.0,
    risk_pct: Optional[float] = None,
) -> Setup:
    """
    Build the scenario for one symbol at one horizon.

    Args:
        results:      module results from `analysis.report.run_modules`.
        symbol:       for labelling.
        exchange:     for labelling.
        horizon:      a Horizon, for its risk-per-trade default.
        account_size: capital to size against. Only used for the quantity
                      arithmetic - NEXUS does not hold or move money.
        risk_pct:     override the horizon's risk per trade.

    Returns:
        A Setup. `sufficient` is False, with the reason in `notes`, whenever the
        inputs cannot support a defensible scenario.
    """
    risk_fraction = risk_pct if risk_pct is not None else horizon.risk_per_trade_pct
    horizon_key = horizon.key

    # ---- direction ---------------------------------------------------
    trend = _require(results, "trend")
    trend_direction = trend.data.get("direction") if trend else None
    direction = _direction_from(trend_direction)
    if direction is None:
        return _insufficient(
            symbol, exchange, horizon_key, INSUFFICIENT_DATA,
            "No trend direction is available, so there is no direction to set up.",
            notes=["The trend module did not produce a reading for this horizon."],
        )
    if direction == MIXED:
        return _insufficient(
            symbol, exchange, horizon_key, MIXED,
            "The trend is unresolved - price, moving averages and structure disagree.",
            notes=["A scenario needs a direction. Forcing one off a mixed reading "
                   "would be a guess dressed as analysis."],
        )

    long_side = direction == BULLISH

    # ---- price and volatility ------------------------------------------
    technical = _require(results, "technical")
    price = (technical.data.get("price") if technical else None) or \
            (trend.data.get("price") if trend else None)
    if not price:
        return _insufficient(symbol, exchange, horizon_key, direction,
                             "No usable price was available.")
    atr = _atr(technical, results)
    if not atr or atr <= 0:
        return _insufficient(
            symbol, exchange, horizon_key, direction,
            "No volatility measure (ATR) was available, so no stop distance can be "
            "justified.",
            notes=["A stop is a volatility multiple. Without ATR it would be an "
                   "invented number."],
        )

    # ---- structural levels ---------------------------------------------
    # `_require` returns None both when the module is absent and when it ran but
    # had no usable data. Either way there is no structure, so the check is on
    # None rather than on `.sufficient` - which would itself be the crash.
    levels = _require(results, "support_resistance")
    levels_data = levels.data if levels else {}
    if levels is None:
        return _insufficient(
            symbol, exchange, horizon_key, direction,
            "No support/resistance levels were found, so there is no structure to "
            "anchor an entry or a stop to.",
        )

    support_levels = [lvl["price"] for lvl in levels_data.get("support", []) if lvl.get("price")]
    resistance_levels = [lvl["price"] for lvl in levels_data.get("resistance", []) if lvl.get("price")]
    nearest_support = levels_data.get("nearest_support")
    nearest_resistance = levels_data.get("nearest_resistance")

    entry, stop = _build_entry_and_stop(
        price=price, atr=atr, direction=direction,
        supports=support_levels, resistances=resistance_levels,
    )
    if entry is None or stop is None:
        return _insufficient(
            symbol, exchange, horizon_key, direction,
            "No suitable level exists on the required side of price for this "
            "direction.",
            notes=[f"Supports found: {len(support_levels)}, resistances found: "
                   f"{len(resistance_levels)}. Price {price:,.2f}."],
        )

    # Risk is measured across the WHOLE setup, worst case: entry at the top
    # of the entry zone, exit at the bottom of the stop zone.
    #
    # Sizing on the midpoint would look tidier and would be wrong in the
    # expensive direction. Both zones are bands, so the loss is a range; a
    # position sized on the best end of that range is roughly twice the size the
    # stop can absorb, and that is precisely how a correct-looking plan meets a
    # correct stop and still loses more than intended. Sizing on the worst end
    # under-uses capital slightly and cannot be surprised.
    #
    # It does NOT account for a gap, which can fill far outside both zones. That
    # is stated in the warnings rather than pretended away here.
    if direction == BULLISH:
        risk_per_share = entry.high - stop.low
    else:
        risk_per_share = stop.high - entry.low
    if risk_per_share <= 0:
        return _insufficient(
            symbol, exchange, horizon_key, direction,
            "The computed stop zone does not sit away from the entry zone.",
            notes=["The entry and stop overlap, which means the scenario can be "
                   "entered and stopped out on the same level."],
        )

    stop_pct = risk_per_share / entry.mid
    if stop_pct < _MIN_STOP_PCT:
        return _insufficient(
            symbol, exchange, horizon_key, direction,
            f"The nearest level is only {stop_pct:.2%} away, inside the noise band.",
            notes=[f"Stops closer than {_MIN_STOP_PCT:.1%} of price are triggered by "
                   "ordinary movement. Widening this to fit would be inventing a stop."],
        )

    targets = _finish_targets(
        _build_targets(entry.mid, direction, resistance_levels, support_levels),
        entry.mid, direction, risk_per_share,
    )
    structural = [t for t in targets if t.r_multiple is None]

# ---- risk/reward -----------------------------------------------------
    # The headline figure is measured to the FIRST STRUCTURAL target - a level
    # price has actually reacted at - and never to the R ladder.
    #
    # Falling back to the ladder when no structural target exists would report a
    # tidy "1.00R" that is pure arithmetic: the 1R line is defined as one unit of
    # risk, so it is 1R by definition and says nothing about this stock. Presenting
    # it next to a computed figure would give a made-up number the authority of a
    # measurement. Absent is the honest answer.
    rr_first = None
    if structural:
        reward = abs(structural[0].price - entry.mid)
        rr_first = reward / risk_per_share if risk_per_share else None
    rr_extreme = None
    # The FURTHEST target, not the last one. Structural targets are listed
    # nearest-first and the R ladder is appended after them, so `targets[-1]` is
    # whichever 3R price happened to be appended last - usually closer than the
    # structural levels above it. Taking the maximum over all targets is what
    # "if it runs" actually means.
    if targets and risk_per_share:
        rr_extreme = max(abs(t.price - entry.mid) for t in targets) / risk_per_share

    warnings = list(_stop_warnings(results, atr, price))
    if rr_first is None:
        warnings.append(
            "No structural target could be identified in this direction, so there is "
            "no measured risk/reward. The levels below are R multiples of the stop, "
            "which is arithmetic rather than anything the price action supports."
        )
    elif rr_first < 1.0:
        warnings.append(
            f"The first structural target is only {rr_first:.2f}R away. The setup does "
            f"not pay for its own risk before reaching a level price has reacted at."
        )
    if direction == BEARISH:
        warnings.append(
            "Short scenario. Delivery shorting in Indian equities is restricted, and "
            "intraday shorts need a margin product - confirm your broker allows this "
            "before treating it as actionable."
        )

    validity = _validity_conditions(results, direction, entry, stop)
    invalidation = _invalidation_conditions(direction, stop, levels_data)
    notes = list(_notes(results, horizon, direction))

    sizing = _position_sizing(account_size, risk_fraction, risk_per_share, atr)

    return Setup(
        symbol=symbol, exchange=exchange, horizon=horizon_key, direction=direction,
        state="available",
        entry=entry, stop=stop, targets=tuple(targets),
        risk_per_share=risk_per_share,
        risk_reward_first_target=rr_first,
        risk_reward_to_extreme=rr_extreme,
        stop_pct=stop_pct,
        position_sizing=sizing,
        validity=tuple(validity),
        invalidation=tuple(invalidation),
        warnings=tuple(warnings),
        notes=tuple(notes),
        quality=DataQuality(
            bars=technical.quality.bars if technical else 0,
            usable_bars=technical.quality.usable_bars if technical else 0,
            required_bars=technical.quality.required_bars if technical else 0,
            interval=horizon.interval,
        ),
    )


# ---------------------------------------------------------------------------
# Pieces
# ---------------------------------------------------------------------------
def _direction_from(trend_direction: Optional[str]) -> Optional[str]:
    if trend_direction in (BULLISH, BEARISH):
        return trend_direction
    if trend_direction in (MIXED, "sideways", NEUTRAL):
        return MIXED
    return None


def _atr(technical: Evidence | None, results: dict) -> Optional[float]:
    """ATR, falling back to a percentage if only that is available."""
    if technical:
        value = technical.data.get("atr_14")
        if value and value > 0:
            return float(value)
        pct = technical.data.get("atr_pct")
        price = technical.data.get("price")
        if pct and price:
            return float(price) * float(pct) / 100.0
    return None


def _build_entry_and_stop(price, atr, direction, supports, resistances):
    """
    Entry at a level worth buying (or selling) at; stop beyond the structure.

    A pullback to support is preferred over a breakout entry for a long, because
    the stop sits at a defined invalidation point rather than being invented.
    Where no support exists below price - a stock at its lows - there is no
    structure to anchor to and the setup is refused rather than fudged.

    THE STOP ZONE IS BUILT OUTWARD FROM THE ENTRY ZONE, NOT INWARD
    --------------------------------------------------------------
    An earlier version hung the stop off the anchor level itself, which let the
    stop band overlap the entry band. That is not a cosmetic problem: a long
    whose stop overlaps its entry can be filled and stopped out on the same
    price, and the resulting "risk/reward" is arithmetic fiction.

    Both zones are therefore built outward from the shared anchor, which makes
    them disjoint by construction. It also makes the worst-case risk a CONSTANT
    of 1.1 x ATR - entry.high - stop.low spans the entry half-width, the buffer
    and the stop half-width. Stated here so the number is not mistaken for
    something measured from this stock's behaviour. It is a volatility-scaled
    assumption, not an observation.
    """
    buffer = atr * _STOP_BUFFER_ATR
    zone_half = atr * _ENTRY_ZONE_ATR

    if direction == BULLISH:
        anchor = supports[0] if supports else None
        # The anchor must be BELOW price. A "support" above the current price is
        # not support - price has already broken through it, which is a bearish
        # reading wearing a support label. Anchoring a long there would put the
        # entry above the market.
        if anchor is None or anchor >= price:
            return None, None
        entry = Zone(
            label="Pullback to support",
            low=anchor - zone_half,
            high=anchor + zone_half,
            rationale=("Price has to pull back to a level it has reacted at before the "
                       "long thesis is priced in."),
        )
        stop = Zone(
            label="Below support",
            low=anchor - buffer - zone_half * 2.0,
            high=anchor - buffer - zone_half,
            rationale=("Placed clear of the support level, not on it. A stop sitting "
                       "exactly on a level is taken out by ordinary noise around it."),
        )
        return entry, stop

    # Bearish: mirror image, anchoring on resistance above.
    anchor = resistances[0] if resistances else None
    if anchor is None or anchor <= price:
        return None, None
    entry = Zone(
        label="Rally into resistance",
        low=anchor - zone_half,
        high=anchor + zone_half,
        rationale="Price has to rally into a level it has failed at before the short thesis is priced in.",
    )
    stop = Zone(
        label="Above resistance",
        low=anchor + zone_half + buffer,
        high=anchor + zone_half + buffer + zone_half,
        rationale="Placed clear of the resistance level, not on it.",
    )
    return entry, stop


def _build_targets(entry_mid, direction, resistances, supports) -> list[Target]:
    """
    Structural targets first, then R multiples.

    Levels are filtered against the ENTRY, not against the current price. That
    distinction decides whether a scenario is sensible at all: a pullback long
    entered at 90 while price sits at 100 will face the 93 that price already
    traded through as genuine overhead resistance on the way back up. Discarding
    it because it is "below current price" throws away the nearest real target
    and inflates the risk/reward of everything left over.

    Structural targets carry no R multiple when they are simply the next level
    price has reacted at - assigning an R to them would imply a risk/reward the
    market has not offered.
    """
    targets: list[Target] = []

    if direction == BULLISH:
        for level in resistances[:3]:
            if level <= entry_mid:
                continue
            targets.append(Target(
                label="Structural resistance",
                price=level,
                r_multiple=None,
                rationale="A level price has previously reacted at.",
            ))
    else:
        for level in reversed(supports[-3:]):
            if level >= entry_mid:
                continue
            targets.append(Target(
                label="Structural support",
                price=level,
                r_multiple=None,
                rationale="A level price has previously reacted at.",
            ))

    # The R ladder is the optimistic case and is labelled as such. Prices are
    # filled in by `_finish_targets`, once the risk is known.
    for multiple in _R_LADDER:
        targets.append(Target(
            label=f"{multiple:g}R",
            price=None,
            r_multiple=multiple,
            rationale="A multiple of the risk taken. Plausible as a plan; not a forecast.",
        ))

    return targets


def _finish_targets(targets, entry_mid, direction, risk_per_share) -> list[Target]:
    finished = []
    for target in targets:
        if target.price is None and target.r_multiple is not None:
            price = entry_mid + target.r_multiple * risk_per_share * (1 if direction == BULLISH else -1)
            finished.append(Target(target.label, price, target.r_multiple, target.rationale))
        else:
            finished.append(target)
    return finished


def _validity_conditions(results, direction, entry, stop) -> list[str]:
    """
    What must hold for the scenario to remain coherent.

    These are conditions, not instructions. Each is derived from a module that
    actually ran, so nothing is asserted about a market state nobody checked.
    """
    conditions: list[str] = []
    trend = _require(results, "trend")
    if trend:
        structure = trend.data.get("structure")
        if isinstance(structure, dict) and structure.get("pattern") not in (None, INSUFFICIENT_DATA):
            conditions.append(f"Trend structure remains: {structure['pattern']}.")
    volume = _require(results, "volume")
    if volume:
        ratio = volume.data.get("relative_volume")
        if ratio is not None:
            conditions.append(
                f"Volume stays near its recent average (currently {ratio:.2f}x). "
                "A move on collapsing participation is a warning."
            )
    context = _require(results, "market_context")
    if context:
        market = context.data.get("direction")
        if market and market != INSUFFICIENT_DATA:
            alignment = context.data.get("alignment_with_stock")
            if alignment == "against":
                conditions.append(
                    f"Note: this is COUNTER-TREND to a {market} market. That is a "
                    "higher-risk scenario, not an invalid one."
                )
            elif alignment == "aligned":
                conditions.append(f"Market remains {market}, aligned with this direction.")
    conditions.append(
        f"Price enters the {entry.label.lower()} zone ({entry.low:,.2f} - {entry.high:,.2f}) "
        "rather than jumping straight through it."
    )
    return conditions


def _invalidation_conditions(direction, stop, levels_data) -> list[str]:
    conditions = [
        f"Price closes beyond the stop zone ({stop.low:,.2f} - {stop.high:,.2f}). "
        "That is where the thesis is wrong."
    ]
    if direction == BULLISH:
        conditions.append(
            "A gap opens below the stop: the exit fills below the level, at a worse "
            "price than planned. This is the main way a correct stop still loses more "
            "than the risk taken."
        )
    else:
        conditions.append(
            "A gap opens above the stop: the exit fills above the level, at a worse "
            "price than planned."
        )
    conditions.append("Liquidity drying up, which makes an exit at the level unrealistic.")
    return conditions


def _stop_warnings(results, atr, price) -> list[str]:
    """
    Stop-specific caveats, drawn from measured behaviour where available.

    A boilerplate "stops are not guaranteed" helps nobody. The gap warning is
    sized from this symbol's own observed overnight gaps.
    """
    warnings = []
    risk = _require(results, "risk")
    if risk:
        gaps = risk.data.get("gap_behaviour") or {}
        if gaps.get("available") and gaps.get("max_down_gap_pct") is not None:
            worst = abs(gaps["max_down_gap_pct"])
            atr_pct = atr / price * 100.0 if price else 0.0
            if worst > atr_pct:
                warnings.append(
                    f"This stock has gapped down as much as {worst:.2f}%, which is larger "
                    f"than its average daily range of {atr_pct:.2f}%. A stop is therefore "
                    "more likely to be jumped than reached."
                )
            else:
                warnings.append(
                    f"Worst recent overnight gap: {worst:.2f}%, against an average daily "
                    f"range of {atr_pct:.2f}%. A gap of that size would move the exit "
                    "price away from the stop."
                )
        if risk.data.get("liquidity") == "thin":
            warnings.append(
                "Thin liquidity: exiting near the stop may not be possible at the "
                "quoted price."
            )
        regime = risk.data.get("volatility_regime")
        if regime in ("high", "very high"):
            warnings.append(
                f"Volatility is {regime}. A stop placed at a normal distance will be hit "
                "by ordinary movement."
            )
    return warnings


def _notes(results, horizon, direction) -> list[str]:
    notes = [horizon.description]
    if not horizon.uses("fundamentals"):
        notes.append(
            "Fundamentals are not part of this horizon's analysis, so nothing here "
            "reflects the company's financial position."
        )
    if direction == BEARISH:
        notes.append(
            "This is a short scenario. Confirm your broker permits shorting this "
            "instrument before treating it as actionable."
        )
    return notes


def _position_sizing(account_size, risk_fraction, risk_per_share, atr) -> dict:
    """
    Quantity implied by the risk budget and the stop distance.

    Arithmetic, not advice. It assumes the stop is filled exactly at the level,
    which the warnings elsewhere say it may not be.
    """
    if not account_size or account_size <= 0 or not risk_per_share:
        return {"available": False,
                "reason": "Account size or stop distance is unknown."}
    budget = account_size * risk_fraction
    quantity = math.floor(budget / risk_per_share)
    if quantity <= 0:
        return {
            "available": False,
            "reason": (f"The risk budget of Rs {budget:,.0f} does not cover one share at "
                       f"a stop distance of Rs {risk_per_share:,.2f}."),
            "risk_budget": budget,
        }
    return {
        "available": True,
        "account_size": round(account_size, 2),
        "risk_pct": round(risk_fraction * 100.0, 2),
        "risk_budget": round(budget, 2),
        "quantity": int(quantity),
        "capital_required": round(quantity * risk_per_share + quantity * _entry_estimate(
            quantity, risk_per_share, atr), 2),
        "caveat": ("Assumes the stop fills exactly at its level. It will not, on a gap. "
                   "Brokerage, STT, GST and stamp duty are not included."),
    }


def _entry_estimate(quantity: int, risk_per_share: float, atr: float) -> float:
    """Rough capital, using the stop plus one ATR as a working entry."""
    return quantity * (risk_per_share + atr)