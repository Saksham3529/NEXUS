"""
PROVIDERS
=========
Concrete MarketDataProvider implementations, and the factory that selects one.

THE ONLY PLACE IN NEXUS THAT KNOWS WHICH PROVIDER IS IN USE
----------------------------------------------------------
Everything else - the analysis engine, the web layer, the UI - asks for "a
market data provider" and receives one. This module reads
`config.DEFAULT_PROVIDER` and returns it.

Swapping data sources is therefore a one-line config change plus one new file
here. No analysis code is touched. That is the entire point of the abstraction,
and it is worth preserving: if analysis code ever imports a concrete provider
directly, the abstraction has leaked and a swap will break things quietly.

ADDING A PROVIDER
-----------------
    1. Subclass `data.provider.MarketDataProvider`.
    2. Implement get_quote / get_history / get_fundamentals / get_market_context.
    3. Raise only `data.errors` subclasses. Never let a third-party exception
       escape - the rest of the application cannot handle one.
    4. Set `capabilities` honestly. Downgrading a capability is safe; claiming
       one you cannot deliver produces confident wrong answers.
    5. Register it in `_REGISTRY` below.
"""

from __future__ import annotations

from typing import Type

import config as cfg
from data.errors import ProviderUnavailable
from data.provider import MarketDataProvider

_REGISTRY: dict[str, Type[MarketDataProvider]] = {}


def register_provider(cls: Type[MarketDataProvider]) -> Type[MarketDataProvider]:
    """Class decorator: make a provider discoverable by name."""
    if not issubclass(cls, MarketDataProvider):
        raise TypeError(f"{cls.__name__} must subclass MarketDataProvider")
    if not getattr(cls, "name", ""):
        raise ValueError(f"{cls.__name__} must define a non-empty `name`")
    _REGISTRY[cls.name] = cls
    return cls


def available_providers() -> list[str]:
    """Names that can be passed to `get_provider`."""
    _ensure_loaded()
    return sorted(_REGISTRY)


def get_provider(name: str | None = None, **kwargs) -> MarketDataProvider:
    """
    Build the configured provider.

    Args:
        name: provider name. Defaults to `config.DEFAULT_PROVIDER`.
        kwargs: passed to the provider's constructor.

    Raises:
        ProviderUnavailable: the name is unknown, or the provider's library is
            not installed. Never raises an ImportError for the caller to trip
            over.
    """
    _ensure_loaded()
    wanted = (name or cfg.DEFAULT_PROVIDER or "yfinance").strip().lower()

    cls = _REGISTRY.get(wanted)
    if cls is None:
        known = ", ".join(sorted(_REGISTRY)) or "(none registered)"
        raise ProviderUnavailable(
            f"Unknown market data provider {wanted!r}.",
            hint=f"Available providers: {known}. Set DEFAULT_PROVIDER in config.py.",
        )

    try:
        return cls(**kwargs)
    except ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - constructor faults become typed
        raise ProviderUnavailable(
            f"Could not start the {wanted!r} provider ({type(exc).__name__}: {exc}).",
            hint="Check that the provider's dependencies are installed.",
        ) from exc


_loaded = False


def _ensure_loaded() -> None:
    """
    Import the bundled provider modules once.

    Deferred so that importing `data.providers` stays cheap, and so a missing
    optional dependency in one provider does not break the others.
    """
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        from data.providers import yfinance_provider as _yf_provider  # noqa: F401, PLC0415
    except ImportError:
        # A provider module that will not import must not take the factory with
        # it. The registry simply stays smaller, and get_provider reports it.
        pass


# Resolve the re-export so `from data.providers import MarketDataProvider`
# works for callers that want the base class from the same place.
__all__ = [
    "MarketDataProvider",
    "register_provider",
    "get_provider",
    "available_providers",
]