"""
Data layer.

LAYOUT
------
    costs.py       Indian STT / brokerage / GST / stamp duty model
    models.py      Quote / Fundamentals / MarketContext, and the Metric type
    errors.py      Typed provider errors
    symbols.py     Symbol and exchange normalisation
    provider.py    The MarketDataProvider abstraction - the important boundary
    cache.py       TTL disk cache
    providers/     Concrete implementations. The ONLY place that may import a
                   network library.

This package is code only. Runtime state (watchlist, portfolio) lives in
`storage/`, which `config.DATA_DIR` points at. An earlier version pointed
DATA_DIR here, so user JSON would have sat beside importable modules; that is
resolved.
"""