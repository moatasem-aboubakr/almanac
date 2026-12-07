"""Forecasting and replenishment engine: pure functions over pandas data frames.

See docs/architecture/ENGINE_SPEC.md for the behaviour of each module and the rules (no leakage,
determinism, graceful per-series fallback) that every part follows.
"""

ENGINE_VERSION = "1.0.0"
