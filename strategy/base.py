"""Small, typed research strategy contract independent of Qlib and Dashboards."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import math
from numbers import Integral, Real
from typing import Any, ClassVar, Mapping

import numpy as np
import pandas as pd

from .context import StrategyContext


@dataclass(frozen=True)
class Parameter:
    """A strategy parameter's validation rules and dashboard presentation."""

    label: str
    type: type
    default: Any
    min_value: int | float | None = None
    max_value: int | float | None = None
    step: int | float | None = None
    choices: tuple[Any, ...] | None = None
    description: str = ""

    def validate(self, value: Any) -> Any:
        if self.type is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{self.label} must be a boolean")
        elif self.type is int:
            # JSON-based UIs may produce an integral floating-point value.
            if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
                raise ValueError(f"{self.label} must be an integer")
            if not isinstance(value, Integral) and not float(value).is_integer():
                raise ValueError(f"{self.label} must be an integer")
            value = int(value)
        elif self.type is float:
            if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
                raise ValueError(f"{self.label} must be a finite number")
            value = float(value)
        elif not isinstance(value, self.type):
            raise ValueError(f"{self.label} must be {self.type.__name__}")

        if self.min_value is not None and value < self.min_value:
            raise ValueError(f"{self.label} must be >= {self.min_value}")
        if self.max_value is not None and value > self.max_value:
            raise ValueError(f"{self.label} must be <= {self.max_value}")
        if self.choices is not None and value not in self.choices:
            raise ValueError(f"{self.label} must be one of {self.choices}")
        return value


class BaseStrategy(ABC):
    """Implement ``compute_scores``; keep execution and portfolio size separate.

    A score at date t is based exclusively on information available at the
    close of t, and may only be used for subsequent execution. Higher scores
    are preferred. A NaN explicitly excludes an asset; zero is a valid score.
    """

    key: ClassVar[str] = ""
    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    parameters: ClassVar[Mapping[str, Parameter]] = {}
    default_top_k: ClassVar[int] = 3
    default_rebalance: ClassVar[str] = "weekly"

    def __init__(self, params: Mapping[str, Any] | None = None) -> None:
        supplied = dict(params or {})
        unknown = set(supplied) - set(self.parameters)
        if unknown:
            raise ValueError(f"Unknown strategy parameters: {sorted(unknown)}")
        self.params = {
            key: spec.validate(supplied.get(key, spec.default))
            for key, spec in self.parameters.items()
        }
        self.validate_params()

    def validate_params(self) -> None:
        """Override to enforce constraints between multiple parameters."""

    @abstractmethod
    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        """Return a matrix of scores indexed by trading date and ETF code."""

    def generate_scores(self, context: StrategyContext) -> pd.DataFrame:
        """Validate, align, and mask subclass scores for the active universe."""
        result = self.compute_scores(context)
        if not isinstance(result, pd.DataFrame):
            raise TypeError("Strategy.compute_scores must return a pandas DataFrame")
        if not result.index.is_unique or not result.columns.is_unique:
            raise ValueError("Score matrix axes must be unique")
        if not result.index.isin(context.dates).all() or not result.columns.isin(context.symbols).all():
            raise ValueError("Score dates and symbols must originate from StrategyContext")
        aligned = result.reindex(index=context.dates, columns=context.symbols).astype(float)
        return aligned.replace([np.inf, -np.inf], np.nan).where(context.eligibility())


    def allocate(self, scores: pd.Series, top_k: int) -> dict[str, float]:
        """Override to customize long-only target weights using this signal row only.

        The application validates that weights are finite, nonnegative, eligible,
        no more than top_k assets, and sum to at most one. Remaining weight is cash.
        """
        valid = scores.replace([np.inf, -np.inf], np.nan).dropna()
        valid = valid.sort_index().sort_values(ascending=False, kind="stable").head(top_k)
        return {str(symbol): 1.0 / len(valid) for symbol in valid.index} if len(valid) else {}
