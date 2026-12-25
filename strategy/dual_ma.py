"""Long-only dual moving-average state signal."""

from __future__ import annotations

import pandas as pd

from .base import BaseStrategy, Parameter
from .context import StrategyContext
from .operators import ma


class DualMovingAverageStrategy(BaseStrategy):
    key = "dual_ma"
    name = "双均线"
    description = "快均线高于慢均线时维持多头候选，以相对均线差值排序，反之退出。"
    parameters = {
        "fast_window": Parameter("快均线窗口", int, 10, 2, 120, 1),
        "slow_window": Parameter("慢均线窗口", int, 30, 3, 250, 1),
    }
    default_top_k = 3
    default_rebalance = "daily"

    def validate_params(self) -> None:
        if self.params["fast_window"] >= self.params["slow_window"]:
            raise ValueError("Dual MA fast_window must be less than slow_window")

    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        close = context.field("close", adjusted=True)
        fast = ma(close, self.params["fast_window"])
        slow = ma(close, self.params["slow_window"])
        score = fast / slow - 1.0
        return score.where(score > 0)

