"""Cross-sectional ETF rotation based on blended momentum and trend."""

from __future__ import annotations

import pandas as pd

from .base import BaseStrategy, Parameter
from .context import StrategyContext
from .operators import ma, rank, returns


class RotationStrategy(BaseStrategy):
    key = "rotation"
    name = "ETF 轮动"
    description = "对短、长周期涨幅进行截面排名，按权重合成，筛选趋势向上的 ETF。"
    parameters = {
        "short_window": Parameter("短期动量窗口", int, 20, 2, 120, 1, description="交易日数"),
        "long_window": Parameter("长期动量窗口", int, 60, 3, 250, 1, description="交易日数"),
        "short_weight": Parameter("短期动量权重", float, 0.6, 0.0, 1.0, 0.05),
        "trend_window": Parameter("趋势均线窗口", int, 60, 2, 250, 1),
        "trend_filter": Parameter("仅保留均线上方标的", bool, True),
    }
    default_top_k = 3
    default_rebalance = "weekly"

    def validate_params(self) -> None:
        if self.params["short_window"] >= self.params["long_window"]:
            raise ValueError("Rotation short_window must be less than long_window")

    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        close = context.field("close", adjusted=True)
        eligible = context.eligibility()
        short = returns(close, self.params["short_window"]).where(eligible)
        long = returns(close, self.params["long_window"]).where(eligible)
        # Use the same eligible sample for the two rank calculations.
        common = short.notna() & long.notna()
        weight = self.params["short_weight"]
        score = weight * rank(short.where(common)) + (1 - weight) * rank(long.where(common))
        if self.params["trend_filter"]:
            score = score.where(close > ma(close, self.params["trend_window"]))
        return score

