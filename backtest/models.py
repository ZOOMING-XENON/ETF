"""Configuration and results shared by the research, dashboard and execution domains."""
from dataclasses import dataclass, field
from typing import Any
from numbers import Integral

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class BacktestConfig:
    strategy_key: str = "rotation"
    strategy_params: dict[str, Any] = field(default_factory=dict)
    symbols: list[str] = field(default_factory=list)
    universe_mode: str = "static"
    start: str = "2024-01-01"
    end: str = "2026-12-25"
    benchmark: str = "HS300"
    top_k: int = 3
    rebalance: str = "weekly"
    initial_cash: float = 1_000_000.0
    commission: float = 0.0003
    min_commission: float = 5.0
    slippage: float = 0.0005
    dynamic_min_amount: float = 0.0
    dynamic_lookback: int = 20

    def __post_init__(self):
        if pd.isna(pd.Timestamp(self.start)) or pd.isna(pd.Timestamp(self.end)):
            raise ValueError("回测日期不能为空")
        if pd.Timestamp(self.start) > pd.Timestamp(self.end):
            raise ValueError("开始日期必须早于或等于结束日期")
        if self.universe_mode not in {"static", "dynamic"}:
            raise ValueError("universe_mode 必须为 static 或 dynamic")
        if self.rebalance not in {"daily", "weekly", "monthly"}:
            raise ValueError("调仓频率必须为 daily / weekly / monthly")
        if self.benchmark.upper() not in {"CSI1000", "CSI500", "HS300"}:
            raise ValueError("不支持的基准")
        if (not isinstance(self.top_k, Integral) or isinstance(self.top_k, bool) or
                not isinstance(self.dynamic_lookback, Integral) or isinstance(self.dynamic_lookback, bool) or
                self.top_k < 1 or self.dynamic_lookback < 1):
            raise ValueError("top_k 和 dynamic_lookback 必须为正数")
        values = (self.initial_cash, self.commission, self.min_commission, self.slippage, self.dynamic_min_amount)
        if not all(np.isfinite(x) for x in values):
            raise ValueError("参数必须为有限数值")
        if self.initial_cash <= 0 or not 0 <= self.commission < 1 or not 0 <= self.slippage < 1:
            raise ValueError("初始资金必须为正，费率和滑点必须在 [0, 1) 内")
        if self.min_commission < 0 or self.dynamic_min_amount < 0:
            raise ValueError("最低佣金和流动性门槛不得为负数")


@dataclass
class BacktestResult:
    metrics: dict[str, float]
    equity: pd.DataFrame
    trades: pd.DataFrame
    holdings: pd.DataFrame
    ic: pd.Series
    scores: pd.DataFrame
    warnings: list[str] = field(default_factory=list)
    config: BacktestConfig | None = None
    targets: pd.DataFrame = field(default_factory=pd.DataFrame)
    report: pd.DataFrame = field(default_factory=pd.DataFrame)
