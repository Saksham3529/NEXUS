"""
STRATEGIES
==========
The five market horizons as backtestable signal generators.

EACH STRATEGY HAS A CLEAR JOB
-----------------------------
    name            what it is trying to capture
    interval        the bar size it is meaningful on
    warmup          bars it must sit out before its first valid signal

WHY THE HORIZON EXISTS TWICE OVER
---------------------------------
There are two distinct things called "a strategy" in NEXUS, and conflating them
would be a mistake:

  1. `analysis/horizons.py` - WHICH ANALYSIS RUNS. It chooses the modules, the
     bar interval, the fundamental sections, and states what the horizon cannot
     do. This is what the UI selector changes, and it produces the readable
     analysis.

  2. This package - A BACKTESTABLE SIGNAL. Each strategy turns bars into +1/0
     per bar for `engine/backtest.py`, which fills on the NEXT bar's open.

The first is a lens. The second is a testable claim. A user may well read a
horizon's analysis and then backtest a strategy - but the analysis must never
be driven by a backtest result, and a strategy must never be presented as an
analysis.

WHY FUNDAMENTALS ARE NOT IN ANY SIGNAL
--------------------------------------
A backtest walks forward through history one bar at a time. Historical
fundamentals for every past bar do not exist in the data layer. Putting them in
a signal would mean either using information from the future - which the engine
correctly forbids and which would make every result meaningless - or applying
today's figures to a decision made two years ago.

So fundamentals are reported as horizon CONTEXT, alongside the price analysis,
and never inside a signal. This is a deliberate limitation, not an oversight.

LOADING
-------
`engine.strategy` uses a name registry populated by the `@register` decorator,
which only runs when a module is imported. Nothing imports these by themselves,
so call `load_all()` first:

    from strategies import load_all
    load_all()
    from engine.strategy import get_strategy
    strategy = get_strategy("swing_pullback")
"""

from __future__ import annotations

import importlib
from types import ModuleType

_STRATEGY_MODULES = (
    "jobbing",
    "intraday",
    "swing",
    "positional",
    "long_term",
)

#: Horizon key -> strategy name. Kept beside the modules so the mapping is
#: visible in one place rather than being implied by naming conventions.
HORIZON_STRATEGIES = {
    "jobbing": "jobbing_momentum",
    "intraday": "intraday_trend",
    "swing": "swing_pullback",
    "positional": "positional_trend",
    "long_term": "long_term_trend",
}

_loaded = False


def load_all() -> list[str]:
    """
    Import every strategy module so each registers itself.

    Returns:
        The names now in the `engine.strategy` registry.

    A module that fails to import is skipped rather than raising. One broken
    strategy should cost you that strategy, not the whole application - and the
    name simply will not appear in the list, which is an honest signal.
    """
    global _loaded
    _loaded = True
    for name in _STRATEGY_MODULES:
        try:
            importlib.import_module(f"strategies.{name}")
        except ImportError:
            continue

    from engine.strategy import available_strategies
    return available_strategies()


def loaded() -> bool:
    return _loaded


def strategy_for_horizon(horizon_key: str):
    """
    Build the strategy registered for a horizon.

    Args:
        horizon_key: e.g. "swing".

    Returns:
        A Strategy instance.

    Raises:
        KeyError: if the horizon has no registered strategy, or the registry has
                  not been loaded. Both are programming errors worth surfacing
                  rather than silently falling back to a default strategy -
                  quietly backtesting the wrong thing would be worse.
    """
    if not _loaded:
        load_all()

    name = HORIZON_STRATEGIES.get(str(horizon_key or "").strip().lower())
    if name is None:
        raise KeyError(
            f"No strategy is registered for horizon {horizon_key!r}. "
            f"Known horizons: {', '.join(HORIZON_STRATEGIES)}."
        )

    from engine.strategy import available_strategies, get_strategy
    if name not in available_strategies():
        raise KeyError(
            f"Strategy {name!r} is not registered. Available: "
            f"{', '.join(available_strategies()) or '(none)'}. "
            "Call strategies.load_all() first."
        )
    return get_strategy(name)


__all__ = [
    "HORIZON_STRATEGIES",
    "load_all",
    "loaded",
    "strategy_for_horizon",
]