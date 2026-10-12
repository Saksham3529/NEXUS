"""
STRATEGY INTERFACE
==================
The contract every strategy implements, plus a small registry so strategies
can be looked up by name from the CLI or config.

THE ONE RULE THAT MATTERS:
    A strategy may only look at data up to and including the current bar. The
    engine executes signals on the NEXT bar's open, which is what makes
    "look at the current bar" safe and "look at the next bar" cheating.

    If you find yourself wanting tomorrow's close inside generate_signals(),
    that is not a limitation to work around - it is the bug you would be
    introducing. There is a legitimate way to want that: see
    `generate_signals_ahead()`, which is only ever called for the final bar of
    a walk-forward window, and which is clearly separated on purpose.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Type

import pandas as pd


class Strategy(ABC):
    """
    Base class for all strategies.

    Attributes:
        name:        identifier used on reports and in config.
        params:      tunable parameters, surfaced on reports so a result can be
                     reproduced without reading the source.
        warmup:      bars the strategy needs before it can produce a valid
                     signal. The engine refuses to trade before this elapses,
                     which stops indicators with long lookbacks from firing on
                     partial data.
    """

    name: str = "unnamed"
    description: str = ""
    warmup: int = 0

    def __init__(self, **params):
        self.params = dict(params)
        for key, value in params.items():
            setattr(self, key, value)

    @abstractmethod
    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Compute indicators and attach them to a copy of the OHLCV frame.

        Called once per symbol before generate_signals. Must not mutate the
        input frame and must not read any row beyond the current one.

        Returns:
            The enriched frame, same index, same length.
        """

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        """
        Produce the desired position for each bar.

        Returns:
            A series aligned to df.index where:
              +1  = should be long
               0  = flat
              -1  = should be short (only used if shorting is enabled)
            NaN means "no opinion, do nothing", which lets a strategy stay
            quiet during its warm-up rather than being forced to emit a value.
        """

    def generate_signals_ahead(self, df: pd.DataFrame) -> pd.Series:
        """
        Optional: signals for bars t+1.. computed using the full frame.

        Only ever used to decide the final exit at the end of a backtest, so
        that a position is not left open purely because the data ran out. Kept
        as a separate, clearly-named method so that lookahead in the main path
        stays impossible by construction.
        """
        raise NotImplementedError

    def describe(self) -> str:
        params = ", ".join(f"{k}={v}" for k, v in sorted(self.params.items()))
        return f"{self.name}({params})" if params else self.name

    def __repr__(self) -> str:
        return f"<{self.describe()}>"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
_REGISTRY: dict[str, Type[Strategy]] = {}


def register(cls: Type[Strategy]) -> Type[Strategy]:
    """Class decorator: make a strategy discoverable by name."""
    if not issubclass(cls, Strategy):
        raise TypeError(f"{cls.__name__} must subclass Strategy")
    _REGISTRY[cls.name] = cls
    return cls


def get_strategy(name: str, **params) -> Strategy:
    """Instantiate a registered strategy by name."""
    try:
        cls = _REGISTRY[name]
    except KeyError:
        available = ", ".join(sorted(_REGISTRY)) or "(none registered)"
        raise KeyError(f"Unknown strategy {name!r}. Available: {available}") from None
    return cls(**params)


def available_strategies() -> list[str]:
    return sorted(_REGISTRY)