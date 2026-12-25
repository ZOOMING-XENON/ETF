"""Qlib data adapter: Parquet is source of truth, binary provider is ephemeral.
Qlib's Exchange and SimulatorExecutor own fills, fees, cash and accounting.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock

import numpy as np
import pandas as pd

from .models import BacktestConfig

_QLIB_LOCK = RLock()  # Qlib init/provider is process-global.
TRADE_COLUMNS = ["date", "symbol", "side", "quantity", "price", "cost", "value"]
HOLDING_COLUMNS = ["date", "symbol", "weight", "quantity", "price", "value"]


def qlib_code(symbol: str) -> str:
    code, exchange = symbol.split(".")
    return exchange.upper() + code


def write_provider(path: Path, market: pd.DataFrame, calendar: pd.DatetimeIndex, slippage: float) -> dict[str, str]:
    """Build a Qlib local provider with official day.bin format (start offset + floats)."""
    path = Path(path)
    (path / "calendars").mkdir(parents=True, exist_ok=True)
    (path / "instruments").mkdir(exist_ok=True)
    (path / "features").mkdir(exist_ok=True)
    calendar = pd.DatetimeIndex(calendar).sort_values().unique()
    # Qlib's final daily step may need a following date to form its interval.
    extended = calendar.append(pd.DatetimeIndex([calendar[-1] + pd.offsets.BDay(1)]))
    lines = "\n".join(extended.strftime("%Y-%m-%d")) + "\n"
    (path / "calendars" / "day.txt").write_text(lines, encoding="utf-8")
    (path / "calendars" / "day_future.txt").write_text(lines, encoding="utf-8")
    instruments, codes = [], {}
    for symbol, group in market.groupby("symbol", sort=True):
        code = qlib_code(symbol)
        frame = group.set_index("date").sort_index().reindex(calendar)
        observed = frame["close"].notna() & (frame["close"] > 0)
        if not observed.any():
            continue
        first, last = int(np.flatnonzero(observed)[0]), int(np.flatnonzero(observed)[-1])
        frame = frame.iloc[first:last + 1].copy()
        # Missing rows are intentionally NaN (suspended/no quote).
        frame["change"] = frame["close"].pct_change(fill_method=None)
        frame["buyopen"] = frame["open"] * (1 + slippage)
        frame["sellopen"] = frame["open"] * (1 - slippage)
        folder = path / "features" / code.lower()
        folder.mkdir(exist_ok=True)
        for field in ("open", "high", "low", "close", "volume", "factor", "change", "buyopen", "sellopen"):
            np.r_[first, frame[field].to_numpy(dtype=float)].astype("<f4").tofile(folder / f"{field}.day.bin")
        instruments.append(f"{code}\t{calendar[first]:%Y-%m-%d}\t{calendar[last]:%Y-%m-%d}")
        codes[code] = symbol
    if not codes:
        raise ValueError("没有可供 Qlib 使用的 ETF 行情")
    (path / "instruments" / "all.txt").write_text("\n".join(instruments) + "\n", encoding="utf-8")
    return codes


class QlibBackend:
    """Infrastructure adapter, lazy-imported to keep factor research independent."""
    def run(self, market: pd.DataFrame, calendar: pd.DatetimeIndex,
            schedule: dict[pd.Timestamp, dict[str, float]], config: BacktestConfig,
            benchmark_returns: pd.Series, sessions: pd.DatetimeIndex):
        try:
            import qlib
            from qlib.backtest import backtest
            from qlib.backtest.decision import Order, TradeDecisionWO
            from qlib.constant import REG_CN
            from qlib.strategy.base import BaseStrategy
        except ImportError as exc:
            raise RuntimeError("Qlib 尚未安装或依赖不完整，请通过 start.bat 安装 requirements.txt。") from exc

        with _QLIB_LOCK, TemporaryDirectory(prefix="etf-qlib-") as directory:
            codes = write_provider(Path(directory), market, calendar, config.slippage)
            symbol_codes = {symbol: code for code, symbol in codes.items()}
            bars = market.set_index(["date", "symbol"]).sort_index()
            factor_series = market.pivot(index="date", columns="symbol", values="factor").reindex(calendar).ffill()
            qlib.init(provider_uri=directory, region=REG_CN, kernels=1,
                      expression_cache=None, dataset_cache=None, clear_mem_cache=True)

            class ScheduledETFStrategy(BaseStrategy):
                """Only reads scores from precomputed previous-close targets.
                Qlib receives ordinary orders and handles all actual executions.
                """
                def __init__(self):
                    super().__init__()
                    self.fills = []
                    self.day = None

                def generate_trade_decision(self, execute_result=None):
                    start, end = self.trade_calendar.get_step_time()
                    day = pd.Timestamp(start).normalize()
                    self.day = day
                    if day not in schedule:
                        return TradeDecisionWO([], self)
                    target = schedule[day]
                    current = self.trade_position.get_stock_amount_dict()
                    quotes = bars.loc[day] if day in bars.index.get_level_values(0) else pd.DataFrame()
                    # A position without an opening quote stays frozen until tradable.
                    open_prices = {}
                    for code, symbol in codes.items():
                        if symbol in quotes.index:
                            row = quotes.loc[symbol]
                            if np.isfinite(row["open"]) and row["open"] > 0 and np.isfinite(row["close"]):
                                open_prices[code] = float(row["open"])
                    cash = float(self.trade_position.get_cash())
                    frozen = sum(amount * self.trade_position.get_stock_price(code)
                                 for code, amount in current.items() if code not in open_prices)
                    total = cash + frozen + sum(amount * open_prices[code] for code, amount in current.items()
                                                if code in open_prices)
                    usable = max(0, total - frozen - config.min_commission * (len(current) + len(target)))
                    usable /= 1 + config.commission + config.slippage
                    # Preserve cash for untradable target assets; do not redistribute their weights.
                    desired = {}
                    for symbol, weight in target.items():
                        code = symbol_codes.get(symbol)
                        if code in open_prices:
                            desired[code] = usable * weight / open_prices[code]

                    sells, buys = [], []
                    for code in sorted(set(current) | set(desired)):
                        if code not in open_prices:
                            continue
                        old = float(current.get(code, 0.0))
                        new = float(desired.get(code, 0.0))
                        difference = new - old
                        if abs(difference) < 1e-8:
                            continue
                        symbol = codes[code]
                        factor = float(quotes.loc[symbol, "factor"])
                        # Full liquidation may include an odd lot. Other orders use 100 shares.
                        amount = old if new == 0 and difference < 0 else self.trade_exchange.round_amount_by_trade_unit(abs(difference), factor)
                        if amount <= 0:
                            continue
                        side = Order.SELL if difference < 0 else Order.BUY
                        order = Order(stock_id=code, amount=amount, direction=side, start_time=start, end_time=end)
                        (sells if side == Order.SELL else buys).append(order)
                    return TradeDecisionWO(sells + buys, self)

                def post_exe_step(self, execute_result):
                    for order, trade_value, cost, adjusted_price in execute_result or []:
                        if order.deal_amount <= 0 or not np.isfinite(adjusted_price):
                            continue
                        symbol = codes[order.stock_id]
                        factor = factor_series.loc[self.day, symbol]
                        self.fills.append({
                            "date": self.day, "symbol": symbol,
                            "side": "BUY" if order.direction == Order.BUY else "SELL",
                            "quantity": float(order.deal_amount * factor),
                            "price": float(adjusted_price / factor), "cost": float(cost),
                            "value": float(trade_value),
                        })

            strategy = ScheduledETFStrategy()
            portfolio, _ = backtest(
                start_time=sessions[0],
                end_time=sessions[-1],
                strategy=strategy,
                executor={"class": "SimulatorExecutor", "module_path": "qlib.backtest.executor",
                          "kwargs": {"time_per_step": "day", "generate_portfolio_metrics": True}},
                benchmark=benchmark_returns,
                account=float(config.initial_cash),
                exchange_kwargs={
                    "freq": "day", "codes": list(codes), "deal_price": ("$buyopen", "$sellopen"),
                    "limit_threshold": float("inf"), "trade_unit": 100,
                    "open_cost": config.commission, "close_cost": config.commission,
                    "min_cost": config.min_commission, "impact_cost": 0.0,
                },
            )
            report, positions = portfolio["1day"]
            report = report.copy()
            report.index = pd.DatetimeIndex(report.index).normalize()
            # Historical Qlib position objects are copied by the account at end of bar.
            holdings = []
            for date, position in positions.items():
                day = pd.Timestamp(date).normalize()
                if day not in report.index:
                    continue
                for code, quantity in position.get_stock_amount_dict().items():
                    symbol = codes[code]
                    factor = factor_series.loc[day, symbol]
                    price = float(position.get_stock_price(code))
                    value = quantity * price
                    holdings.append({
                        "date": day, "symbol": symbol, "quantity": float(quantity * factor),
                        "price": float(price / factor), "value": float(value),
                        "weight": float(value / report.loc[day, "account"]),
                    })
            return report, pd.DataFrame(strategy.fills, columns=TRADE_COLUMNS), pd.DataFrame(holdings, columns=HOLDING_COLUMNS)
