"""Short-horizon reversal selection using negative trailing return."""

from __future__ import annotations

import pandas as pd

from .base import BaseStrategy, Parameter
from .context import StrategyContext
from .operators import returns


class ReversalStrategy(BaseStrategy):
    key = "reversal"
    name = "短期反转"
    description = "以短期历史收益率的相反数评分，优先近期下跌的标的；不做空。"
    parameters = {
        "lookback": Parameter("反转窗口", int, 5, 1, 120, 1),
        "oversold_only": Parameter("仅保留近期下跌标的", bool, True),
    }
    default_top_k = 3
    default_rebalance = "weekly"

    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        close = context.field("close", adjusted=True)
        score = -returns(close, self.params["lookback"])
        if self.params["oversold_only"]:
            score = score.where(score > 0)
        return score

