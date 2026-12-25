"""Pure portfolio rules. No dependencies on Qlib, UI, or the data provider."""
from collections.abc import Mapping, Callable

import numpy as np
import pandas as pd

from .models import BacktestConfig


def select_weights(scores: pd.Series, top_k: int) -> dict[str, float]:
    """Equal-weight top K; NaN/inf excludes a symbol. Stable tie-break by code."""
    valid = scores.replace([np.inf, -np.inf], np.nan).dropna()
    valid = valid.sort_index().sort_values(ascending=False, kind="stable").head(top_k)
    return {str(s): 1.0 / len(valid) for s in valid.index} if len(valid) else {}


def validated_allocation(scores: pd.Series, top_k: int, allocator: Callable | None = None) -> dict[str, float]:
    """Validate user-defined allocations at the boundary of the portfolio domain."""
    raw = (allocator or select_weights)(scores.copy(), top_k)
    if not isinstance(raw, Mapping):
        raise TypeError("Strategy.allocate must return a mapping of symbol to weight")
    result = {str(symbol): float(weight) for symbol, weight in raw.items()}
    if any(not np.isfinite(weight) or weight < 0 for weight in result.values()):
        raise ValueError("Strategy.allocate requires finite, nonnegative weights")
    result = {symbol: weight for symbol, weight in result.items() if weight > 0}
    eligible = set(scores.replace([np.inf, -np.inf], np.nan).dropna().index)
    if not set(result).issubset(eligible) or len(result) > top_k or sum(result.values()) > 1 + 1e-10:
        raise ValueError("Strategy.allocate must select eligible assets, at most top_k, with total weight <= 1")
    return result


def is_rebalance_day(day: pd.Timestamp, previous: pd.Timestamp | None, frequency: str) -> bool:
    """First exchange session of each week/month; daily always. No future calendar used."""
    if previous is None:
        return False  # no prior completed bar
    if frequency == "daily":
        return True
    period = "W-FRI" if frequency == "weekly" else "M"
    return day.to_period(period) != previous.to_period(period)


def target_schedule(scores: pd.DataFrame, calendar: pd.DatetimeIndex, config: BacktestConfig, allocator: Callable | None = None) -> dict[pd.Timestamp, dict[str, float]]:
    """Prior completed session score -> next session open; force initial allocation."""
    calendar = pd.DatetimeIndex(calendar).sort_values().unique()
    schedule: dict[pd.Timestamp, dict[str, float]] = {}
    first = True
    for i, day in enumerate(calendar):
        if i == 0 or day < pd.Timestamp(config.start) or day > pd.Timestamp(config.end):
            continue
        prev = calendar[i - 1]
        if prev not in scores.index:
            continue
        if first or is_rebalance_day(day, prev, config.rebalance):
            schedule[day] = validated_allocation(scores.loc[prev], config.top_k, allocator)
            first = False
    return schedule


def build_universe(prices: pd.DataFrame, metadata: pd.DataFrame, config: BacktestConfig) -> list[str] | Mapping[pd.Timestamp, list[str]]:
    """Dynamic means point-in-time listing status and optional trailing liquidity.
    Static uses the fixed, user-chosen code set. Unobserved prices remain ineligible.
    """
    symbols = sorted(set(map(str, prices["symbol"])))
    if config.universe_mode == "static":
        return symbols
    close = prices.pivot(index="date", columns="symbol", values="close").sort_index()
    allowed = close.notna() & (close > 0)
    if not metadata.empty and "symbol" in metadata:
        metadata = metadata.drop_duplicates("symbol").set_index("symbol")
        for symbol in allowed.columns.intersection(metadata.index):
            listed = pd.to_datetime(metadata.loc[symbol].get("list_date"), errors="coerce")
            delisted = pd.to_datetime(metadata.loc[symbol].get("delist_date"), errors="coerce")
            if pd.notna(listed):
                allowed.loc[allowed.index < listed, symbol] = False
            if pd.notna(delisted):
                allowed.loc[allowed.index >= delisted, symbol] = False
    if config.dynamic_min_amount > 0:
        amounts = prices.pivot(index="date", columns="symbol", values="amount").reindex_like(close)
        allowed &= amounts.rolling(config.dynamic_lookback, min_periods=config.dynamic_lookback).mean() >= config.dynamic_min_amount
    return {day: allowed.columns[row.to_numpy()].tolist() for day, row in allowed.iterrows()}


def adjusted_prices(prices: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Normalize complete cumulative factors to first observation; never mix partial series."""
    frame = prices.copy()
    frame["factor"] = 1.0
    warnings = []
    missing = []
    for symbol, group in frame.groupby("symbol", sort=False):
        valid = group["close"].notna() & (group["close"] > 0)
        factor = pd.to_numeric(group.get("adj_factor", pd.Series(np.nan, index=group.index)), errors="coerce")
        if valid.any() and (factor[valid].notna() & (factor[valid] > 0) & np.isfinite(factor[valid])).all():
            frame.loc[group.index, "factor"] = factor / factor[valid].iloc[0]
        else:
            missing.append(symbol)
    if missing:
        warnings.append("部分 ETF 缺少完整复权因子，整只基金按原始价格模拟（分红可能失真）: " + ", ".join(missing))
    for col in ("open", "high", "low", "close"):
        frame[col] = frame[col] * frame["factor"]
    frame["volume"] = frame["volume"] / frame["factor"]
    return frame, warnings
