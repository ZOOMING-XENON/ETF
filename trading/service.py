"""Reuse the research rules for a specific Asia/Shanghai execution session.

Live quotes are used only to size indicative orders, not to turn an incomplete
intraday bar into a previous-close factor signal.
"""
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backtest.models import BacktestConfig
from backtest.portfolio import build_universe, is_rebalance_day, validated_allocation
from data.repository import MarketRepository
from strategy import StrategyContext, get_strategy


CHINA_TZ = ZoneInfo("Asia/Shanghai")


class TradingService:
    def __init__(self, repo: MarketRepository | None = None):
        self.repo = repo if repo is not None else MarketRepository()

    def latest_signal(self, config: BacktestConfig, as_of=None, realtime: bool = False,
                      execution_time: str = "09:30",
                      current_positions: dict[str, float] | None = None,
                      portfolio_value: float | None = None) -> pd.DataFrame:
        """Return target portfolio and indicative share orders at a requested time.

        current_positions is an optional mapping of ETF code to actual shares.
        Without positions, only target quantities are calculated. No orders sent.
        """
        clock = time.fromisoformat(execution_time)
        if clock < time(9, 30) or clock > time(15, 0):
            raise ValueError("调仓时刻应在 09:30–15:00（中国交易所当地时间）内")
        if time(11, 30) < clock < time(13, 0):
            raise ValueError("调仓时刻不得处于午间休市")
        now = datetime.now(CHINA_TZ)
        today = pd.Timestamp(now.date())
        day = pd.Timestamp(as_of if as_of is not None else today).normalize()
        if realtime and (Path(getattr(self.repo, "root", "data")) / "SYNTHETIC_DATA.txt").exists():
            raise ValueError("合成数据演示模式不得与真实实时行情混合")
        if realtime and day != today:
            raise ValueError("实时接口仅支持今天；历史调仓使用本地数据")
        if day.day_of_week >= 5:
            raise ValueError("周末非交易日")
        bench = self.repo.load_benchmark(config.benchmark, end=day)
        calendar = pd.DatetimeIndex(pd.to_datetime(bench["date"])).sort_values().unique()
        prior = calendar[calendar < day]
        if len(prior) == 0:
            raise ValueError("本地缺少上一交易日行情")
        previous = prior[-1]
        if day not in calendar and day < today:
            raise ValueError("本地基准未确认该日期为交易日；请更新历史行情")
        if day - previous > pd.Timedelta(days=7):
            raise ValueError("上一交易日行情已超过 7 天，请先更新历史数据")
        scheduled = is_rebalance_day(day, previous, config.rebalance)
        if pd.Timestamp(config.start) <= day and previous < pd.Timestamp(config.start):
            scheduled = True
        base = {
            "execution_date": day.date().isoformat(), "execution_time": execution_time,
            "score_date": previous.date().isoformat(),
            "session_status": "已确认" if day in calendar else "未确认（需核对交易日历）",
        }
        if not scheduled:
            return pd.DataFrame([{**base, "action": "无需调仓", "source": "calendar"}])

        prices = self.repo.load_prices(config.symbols or None, end=previous)
        if prices.empty or pd.Timestamp(prices["date"].max()) < previous:
            raise ValueError("ETF 历史行情未更新到上一交易日")
        pool = build_universe(prices, self.repo.list_symbols(), config)
        model = get_strategy(config.strategy_key)(config.strategy_params)
        scores = model.generate_scores(StrategyContext(prices=prices, universe=pool))
        if previous not in scores.index:
            raise ValueError("上一交易日无有效信号数据")
        row = scores.loc[previous]
        targets = validated_allocation(row, config.top_k, model.allocate)
        current = current_positions or {}
        if any(not np.isfinite(qty) or qty < 0 for qty in current.values()):
            raise ValueError("现有仓位必须为非负有限股数")
        total = config.initial_cash if portfolio_value is None else float(portfolio_value)
        if not np.isfinite(total) or total <= 0:
            raise ValueError("组合总资产必须为正数")
        symbols = sorted(set(targets) | set(current))
        if not symbols:
            return pd.DataFrame([{**base, "action": "目标为空仓", "target_weight": 0.0,
                                  "source": "previous_close"}])
        if realtime:
            from data.tushare_client import TushareClient
            quotes = TushareClient.from_env().realtime_quotes(symbols)
        else:
            # A holding may be outside the configured candidate pool (requiring an exit).
            quotes = self.repo.load_prices(symbols, end=previous).groupby("symbol", as_index=False).tail(1)
            quotes = quotes.assign(source="previous_close")
        quotes = quotes.drop_duplicates("symbol", keep="last").set_index("symbol")
        output = []
        for symbol in symbols:
            if symbol not in quotes.index:
                raise ValueError(f"缺少 {symbol} 的报价，无法估算调仓")
            quote = quotes.loc[symbol]
            if realtime and pd.Timestamp(quote["date"]).normalize() != day:
                raise ValueError(f"{symbol} 的实时报价并非指定交易日")
            price = float(quote["close"])
            if not np.isfinite(price) or price <= 0:
                raise ValueError(f"{symbol} 的价格无效")
            weight = targets.get(symbol, 0.0)
            target_value = total * weight
            target_qty = int(max(0, target_value - config.min_commission) /
                             (price * (1 + config.commission + config.slippage)) // 100 * 100)
            delta = None if current_positions is None else target_qty - current.get(symbol, 0)
            action = "目标持仓" if delta is None else ("BUY" if delta > 0 else "SELL" if delta < 0 else "HOLD")
            output.append({
                **base, "symbol": symbol, "action": action,
                "score": float(row.get(symbol, np.nan)), "target_weight": weight,
                "target_quantity": target_qty, "delta_quantity": delta,
                "reference_price": price, "target_value": target_value,
                "quote_date": str(pd.Timestamp(quote["date"]).date()),
                "quote_time": quote.get("trade_time", quote.get("retrieved_at", "")),
                "quote_date_inferred": bool(quote.get("quote_date_inferred", False)),
                "source": quote.get("source", "unknown"),
            })
        return pd.DataFrame(output).sort_values(["target_weight", "symbol"], ascending=[False, True]).reset_index(drop=True)
