"""
Engine layer.

The backtest engine, the strategy contract and the technical indicators.

Nothing in here may import from `analysis`, `web`, or `ui`. The dependency
direction is one-way and deliberate: the engine is the oldest, most tested and
most correctness-critical code in the project, so it stays at the bottom and
everything else is built on top of it.
"""