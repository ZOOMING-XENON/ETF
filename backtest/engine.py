"""Application service: market repository -> strategy -> Qlib -> research report."""
import numpy as np
import pandas as pd

from data.repository import MarketRepository
from strategy import StrategyContext, get_strategy
from .metrics import calculate_metrics, rank_ic
from .models import BacktestConfig, BacktestResult
from .portfolio import adjusted_prices, build_universe, target_schedule
from .qlib_backend import QlibBackend


class BacktestEngine:
    def __init__(self, repo: MarketRepository | None = None, backend=None):
        self.repo = repo if repo is not None else MarketRepository()
        self.backend = backend if backend is not None else QlibBackend()

    def run(self, config: BacktestConfig) -> BacktestResult:
        # Read all cached history before the requested start to warm up past-only operators.
        prices = self.repo.load_prices(config.symbols or None, end=config.end)
        if prices.empty:
            raise ValueError("没有 ETF 历史行情，请先填写 .env 并下载数据。")
        prices = prices.copy()
        prices["date"] = pd.to_datetime(prices["date"]).dt.normalize()
        prices = prices.sort_values(["date", "symbol"]).reset_index(drop=True)
        bench = self.repo.load_benchmark(config.benchmark, end=config.end)
        if bench.empty:
            raise ValueError("缺少所选基准的历史行情，请运行下载脚本。")
        benchmark_close = bench.assign(date=pd.to_datetime(bench["date"])).set_index("date")["close"].sort_index()
        benchmark_close = benchmark_close.loc[benchmark_close.notna() & (benchmark_close > 0)]
        calendar = pd.DatetimeIndex(benchmark_close.index).sort_values().unique()
        if calendar.empty:
            raise ValueError("基准行情为空或无有效收盘价")
        sessions = calendar[(calendar >= pd.Timestamp(config.start)) & (calendar <= pd.Timestamp(config.end))]
        if len(sessions) < 2:
            raise ValueError("回测区间内有效交易日不足 2 天")
        warnings = []
        if calendar[-1] < pd.Timestamp(config.end) - pd.Timedelta(days=4):
            warnings.append(f"基准最新交易日为 {calendar[-1]:%Y-%m-%d}，早于请求结束日。")
        if prices["date"].max() < sessions[-1]:
            raise ValueError("ETF 行情早于基准最后交易日，请同步更新数据后再回测。")
        if prices["date"].min() > sessions[0]:
            warnings.append("ETF 最早行情晚于回测开始日，首次可用信号前保持现金；请核对上市日期和历史覆盖。")
        if calendar[0] > pd.Timestamp(config.start) + pd.Timedelta(days=7):
            warnings.append(f"基准历史最早日期为 {calendar[0]:%Y-%m-%d}，回测有效期间已按可用交易日缩短。")
        prices = prices.loc[prices["date"].isin(calendar)].copy().reset_index(drop=True)
        if prices.empty:
            raise ValueError("ETF 与基准交易日无重叠")
        for symbol, last_day in prices.groupby("symbol")["date"].max().items():
            if last_day < sessions[-1]:
                warnings.append(f"{symbol} 最后有效行情为 {last_day:%Y-%m-%d}（可能退市、停牌或数据不全）。")
        universe = build_universe(prices, self.repo.list_symbols(), config)
        strategy = get_strategy(config.strategy_key)(config.strategy_params)
        scores = strategy.generate_scores(StrategyContext(prices=prices, universe=universe)).reindex(calendar)
        if config.universe_mode == "dynamic":
            warnings.append("动态股票池根据本地已下载样本的历史上市状态、有效行情及流动性门槛构建；不保证消除幸存者偏差。")
        schedule = target_schedule(scores, calendar, config, strategy.allocate)
        if not any(schedule.values()):
            warnings.append("该区间无有效目标仓位，可能是预热期不足或信号筛选条件较严。")
        market, adjustment_warnings = adjusted_prices(prices)
        warnings.extend(adjustment_warnings)
        warnings.append("日线模拟不建模逐笔成交、涨跌停队列、T+1 细分限制及市场冲击；滑点为固定比例。")
        benchmark_returns = benchmark_close.pct_change(fill_method=None).fillna(0)
        report, trades, holdings = self.backend.run(market, calendar, schedule, config, benchmark_returns, sessions)
        if report.empty or report["account"].isna().any():
            raise RuntimeError("Qlib 未生成完整的有效账户报告")
        equity = pd.DataFrame(index=report.index)
        equity["strategy"] = report["account"] / config.initial_cash
        equity["benchmark"] = (1 + benchmark_returns.reindex(report.index)).cumprod()
        if equity["benchmark"].isna().any():
            raise RuntimeError("基准与回测交易日未对齐")
        equity["excess"] = equity["strategy"] / equity["benchmark"]
        equity["drawdown"] = equity["strategy"] / equity["strategy"].cummax().clip(lower=1.0) - 1
        equity["cash"] = report["cash"]
        equity["daily_return"] = equity["strategy"].pct_change().fillna(equity["strategy"].iloc[0] - 1)
        adjusted_close = market.pivot(index="date", columns="symbol", values="close").reindex(calendar)
        ic = rank_ic(scores, adjusted_close).reindex(report.index)
        targets = pd.DataFrame([
            {"date": date, "symbol": symbol, "weight": weight}
            for date, weights in schedule.items() for symbol, weight in weights.items()
        ], columns=["date", "symbol", "weight"])
        return BacktestResult(metrics=calculate_metrics(equity, report, ic),
                              equity=equity, trades=trades, holdings=holdings, ic=ic,
                              scores=scores.loc[report.index], warnings=warnings,
                              config=config, targets=targets, report=report)
