"""Absolute-momentum trend following."""

from __future__ import annotations

import pandas as pd

from .base import BaseStrategy, Parameter
from .context import StrategyContext
from .operators import ema, returns


class MomentumStrategy(BaseStrategy):
    key = "momentum"
    name = "动量跟踪"
    description = "以历史收益率衡量绝对动量，过滤弱趋势，并可加入 EMA 确认。"
    parameters = {
        "lookback": Parameter("动量窗口", int, 20, 2, 250, 1),
        "min_return": Parameter("最低历史收益率", float, 0.0, -1.0, 2.0, 0.01,
                                description="小数，例如 0.02 表示 2%"),
        "ema_window": Parameter("EMA 窗口", int, 30, 2, 250, 1),
        "ema_filter": Parameter("开启 EMA 趋势确认", bool, True),
    }
    default_top_k = 3
    default_rebalance = "weekly"

    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        close = context.field("close", adjusted=True)
        score = returns(close, self.params["lookback"])
        score = score.where(score >= self.params["min_return"])
        if self.params["ema_filter"]:
            score = score.where(close > ema(close, self.params["ema_window"]))
        return score

