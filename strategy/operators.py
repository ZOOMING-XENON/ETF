"""Composable, causal operators for date × asset pandas matrices."""

from __future__ import annotations

import pandas as pd


def _window(window: int) -> int:
    if not isinstance(window, int) or isinstance(window, bool) or window < 1:
        raise ValueError("window must be a positive integer")
    return window


def shift(x: pd.DataFrame, periods: int = 1) -> pd.DataFrame:
    """Lag historical observations. Negative (future) shifts are prohibited."""
    if not isinstance(periods, int) or isinstance(periods, bool) or periods < 0:
        raise ValueError("periods must be a non-negative integer")
    return x.shift(periods)


def ma(x: pd.DataFrame, window: int) -> pd.DataFrame:
    """Simple trailing moving average, requiring a complete window."""
    return x.rolling(_window(window), min_periods=window).mean()


def ema(x: pd.DataFrame, window: int) -> pd.DataFrame:
    """Exponential moving average with a minimum of ``window`` observations."""
    return x.ewm(span=_window(window), adjust=False, min_periods=window).mean()


def returns(x: pd.DataFrame, window: int = 1) -> pd.DataFrame:
    """Trailing percentage return. Missing bars are not filled."""
    return x / shift(x, _window(window)) - 1


def volatility(x: pd.DataFrame, window: int) -> pd.DataFrame:
    """Trailing sample standard deviation of the supplied series."""
    return x.rolling(_window(window), min_periods=window).std(ddof=1)


def zscore(x: pd.DataFrame, window: int) -> pd.DataFrame:
    """Causal time-series z-score; constant windows have undefined scores."""
    sigma = volatility(x, window).replace(0.0, float("nan"))
    return (x - ma(x, window)) / sigma


def rank(x: pd.DataFrame, *, ascending: bool = True, pct: bool = True) -> pd.DataFrame:
    """Cross-sectional average-tie rank for each trading date, ignoring NaNs."""
    return x.rank(axis=1, ascending=ascending, pct=pct, method="average")


def cs_zscore(x: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional z-score with undefined constant rows."""
    sigma = x.std(axis=1, ddof=0).replace(0.0, float("nan"))
    return x.sub(x.mean(axis=1), axis=0).div(sigma, axis=0)


# Readable mathematical aliases, useful in custom strategies.
MA = ma
EMA = ema

