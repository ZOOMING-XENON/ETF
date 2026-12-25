"""Daily market data supplied to strategies, with point-in-time eligibility."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field as dataclass_field
from typing import Any

import numpy as np
import pandas as pd


Universe = Iterable[str] | Mapping[Any, Iterable[str]] | None


@dataclass
class StrategyContext:
    """Provide aligned date × symbol matrices without altering the source data.

    ``universe`` may be a fixed symbol list, or a mapping from effective dates
    to eligible symbols. A dynamic pool remains in force until its next
    effective date; symbols are never made eligible before the first entry.
    All prices are assumed to be daily bars, only known after their close.
    """

    prices: pd.DataFrame
    universe: Universe = None
    _cache: dict[tuple[str, bool], pd.DataFrame] = dataclass_field(
        default_factory=dict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        required = {"date", "symbol", "close"}
        missing = required - set(self.prices.columns)
        if missing:
            raise ValueError(f"Missing required market columns: {sorted(missing)}")
        frame = self.prices.copy()
        # Strings such as 20240101 are common in Tushare data.
        frame["date"] = pd.to_datetime(frame["date"].astype(str), errors="raise").dt.normalize()
        if frame["date"].isna().any() or frame["symbol"].isna().any():
            raise ValueError("Market dates and symbols cannot be null")
        frame["symbol"] = frame["symbol"].astype(str)
        if frame.duplicated(["date", "symbol"]).any():
            raise ValueError("Market data contains duplicated (date, symbol) bars")
        self.prices = frame.sort_values(["date", "symbol"]).reset_index(drop=True)
        self.dates = pd.DatetimeIndex(self.prices["date"].unique(), name="date")
        self.symbols = pd.Index(sorted(self.prices["symbol"].unique()), name="symbol")
        if isinstance(self.universe, Mapping):
            entries = {}
            for day, symbols in self.universe.items():
                effective = pd.Timestamp(str(day)).normalize()
                if pd.isna(effective) or effective in entries:
                    raise ValueError("Dynamic universe requires unique, valid effective dates")
                entries[effective] = (symbols,) if isinstance(symbols, str) else tuple(map(str, symbols))
            self.universe = entries
        elif self.universe is not None:
            self.universe = (self.universe,) if isinstance(self.universe, str) else tuple(self.universe)

    def field(self, name: str = "close", *, adjusted: bool = False) -> pd.DataFrame:
        """Return a wide numeric matrix, indexed by trading date and ETF code.

        For adjusted OHLC, multiply the price by a supplied cumulative
        ``adj_factor`` when complete for the symbol's daily observations.
        Symbols with missing factors use raw prices consistently, avoiding an
        artificial jump at the first available factor. The default
        deliberately leaves OHLC unadjusted so execution can use actual prices.
        """
        if name not in self.prices.columns:
            raise KeyError(f"Unknown market field: {name}")
        if adjusted and name not in {"open", "high", "low", "close"}:
            raise ValueError("Adjustment is only supported for OHLC prices")
        key = (name, adjusted)
        if key not in self._cache:
            values = self.prices[["date", "symbol", name]].copy()
            values[name] = pd.to_numeric(values[name], errors="coerce")
            wide = values.pivot(index="date", columns="symbol", values=name)
            wide = wide.reindex(index=self.dates, columns=self.symbols).astype(float)
            if adjusted and "adj_factor" in self.prices.columns:
                factor = self.field("adj_factor")
                factor = factor.where((factor > 0) & np.isfinite(factor))
                close = self.field("close")
                observed = close.notna() & (close > 0)
                complete = observed.any(axis=0) & ((~observed) | factor.notna()).all(axis=0)
                wide.loc[:, complete] = wide.loc[:, complete] * factor.loc[:, complete]
            self._cache[key] = wide.replace([np.inf, -np.inf], np.nan)
        return self._cache[key].copy()

    def eligibility(self) -> pd.DataFrame:
        """Combine the selected point-in-time pool and observations at close."""
        close = self.field("close")
        observed = close.notna() & (close > 0)
        if self.universe is None:
            return observed
        if isinstance(self.universe, Mapping):
            entries = sorted(
                (pd.Timestamp(str(day)).normalize(), set(map(str, symbols)))
                for day, symbols in self.universe.items()
            )
            pool = pd.DataFrame(False, index=self.dates, columns=self.symbols)
            i = 0
            active: set[str] = set()
            for day in self.dates:
                while i < len(entries) and entries[i][0] <= day:
                    active = entries[i][1]
                    i += 1
                pool.loc[day] = pool.columns.isin(active)
            return observed & pool

        selected = self.symbols.isin(list(self.universe))
        return observed & selected

