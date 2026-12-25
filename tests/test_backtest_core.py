"""Core tests that can run with pandas/NumPy alone (no network or Qlib)."""
from dataclasses import replace
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from backtest.engine import BacktestConfig, BacktestEngine
from backtest.metrics import rank_ic
from backtest.portfolio import select_weights, target_schedule, build_universe, adjusted_prices, validated_allocation
from backtest.qlib_backend import write_provider, TRADE_COLUMNS, HOLDING_COLUMNS
from trading.service import TradingService


def synthetic():
    dates = pd.bdate_range("2024-01-02", periods=115)
    symbols = ["510300.SH", "510500.SH", "512100.SH"]
    frames = []
    for i, symbol in enumerate(symbols):
        close = 2.0 + np.arange(len(dates)) * (i + 1) * .005
        frames.append(pd.DataFrame({"date": dates, "symbol": symbol,
                                    "open": close * .998, "high": close * 1.01, "low": close * .99,
                                    "close": close, "volume": 1e7, "amount": 2e7,
                                    "adj_factor": 1.0}))
    bars = pd.concat(frames, ignore_index=True)
    benchmark = pd.DataFrame({"date": dates, "close": 3000 + np.arange(len(dates))})
    metadata = pd.DataFrame({"symbol": symbols, "list_date": [dates[0], dates[0], dates[20]],
                             "delist_date": [pd.NaT, pd.NaT, pd.NaT]})
    return bars, benchmark, metadata


class FakeRepository:
    def __init__(self):
        self.prices, self.benchmark, self.metadata = synthetic()

    def load_prices(self, symbols=None, start=None, end=None):
        out = self.prices.copy()
        if symbols:
            out = out[out["symbol"].isin(symbols)]
        if start is not None:
            out = out[out["date"] >= pd.Timestamp(start)]
        if end is not None:
            out = out[out["date"] <= pd.Timestamp(end)]
        return out.reset_index(drop=True)

    def load_benchmark(self, symbol, start=None, end=None):
        return self.benchmark[self.benchmark["date"] <= pd.Timestamp(end)].copy() if end else self.benchmark.copy()

    def list_symbols(self):
        return self.metadata.copy()


class FakeBackend:
    def run(self, market, calendar, schedule, config, benchmark_returns, sessions):
        self.schedule = schedule
        report = pd.DataFrame({"account": config.initial_cash * (1 + np.arange(len(sessions)) / 10000),
                               "cash": config.initial_cash, "turnover": 0.0}, index=sessions)
        return report, pd.DataFrame(columns=TRADE_COLUMNS), pd.DataFrame(columns=HOLDING_COLUMNS)


class BacktestCoreTests(unittest.TestCase):
    def test_weights_ties_and_cash(self):
        self.assertEqual(select_weights(pd.Series([1, np.nan, 1], index=["B", "C", "A"]), 1), {"A": 1})
        self.assertEqual(select_weights(pd.Series([np.nan]), 1), {})

    def test_schedule_uses_prior_close(self):
        days = pd.bdate_range("2024-01-01", periods=5)
        scores = pd.DataFrame({"A": [10, 0, 0, 0, 0], "B": [0, 10, 10, 10, 10]}, index=days)
        config = BacktestConfig(start=str(days[1].date()), end=str(days[-1].date()), rebalance="daily", top_k=1)
        schedule = target_schedule(scores, days, config)
        self.assertEqual(schedule[days[1]], {"A": 1})
        self.assertEqual(schedule[days[2]], {"B": 1})

    def test_dynamic_listing(self):
        bars, _, meta = synthetic()
        config = BacktestConfig(universe_mode="dynamic")
        universe = build_universe(bars, meta, config)
        self.assertNotIn("512100.SH", universe[min(universe)])
        self.assertIn("512100.SH", universe[max(universe)])

    def test_adjustment_and_binary_provider(self):
        bars, _, _ = synthetic()
        bars.loc[(bars["symbol"] == "510300.SH") & (bars["date"] == bars["date"].max()), "adj_factor"] = np.nan
        adjusted, warnings = adjusted_prices(bars)
        self.assertTrue(warnings)
        self.assertTrue((adjusted.loc[adjusted["symbol"] == "510300.SH", "factor"] == 1).all())
        days = pd.DatetimeIndex(sorted(bars["date"].unique()))
        with tempfile.TemporaryDirectory() as tmp:
            codes = write_provider(Path(tmp), adjusted, days, .001)
            self.assertIn("SH510300", codes)
            raw = np.fromfile(Path(tmp) / "features" / "sh510300" / "close.day.bin", dtype="<f4")
            self.assertEqual(raw[0], 0)
            self.assertEqual(len(raw), len(days) + 1)

    def test_rank_ic_no_future_last(self):
        dates = pd.bdate_range("2024-01-01", periods=2)
        scores = pd.DataFrame([[1, 2, 3], [3, 2, 1]], index=dates, columns=list("ABC"))
        close = pd.DataFrame([[1, 1, 1], [1.01, 1.02, 1.03]], index=dates, columns=list("ABC"))
        ic = rank_ic(scores, close)
        self.assertAlmostEqual(ic.iloc[0], 1.0)
        self.assertTrue(np.isnan(ic.iloc[1]))

    def test_engine_and_trade_signal(self):
        repo = FakeRepository()
        config = BacktestConfig(start="2024-04-01", end="2024-06-03", strategy_key="momentum", rebalance="daily")
        backend = FakeBackend()
        results = BacktestEngine(repo, backend).run(config)
        self.assertGreater(len(results.equity), 2)
        self.assertTrue(backend.schedule)
        self.assertIn("sharpe", results.metrics)
        self.assertEqual(results.equity["strategy"].iloc[0], 1.0)
        signal = TradingService(repo).latest_signal(config, as_of="2024-06-03")
        self.assertFalse(signal.empty)
        self.assertTrue((signal["score_date"] == "2024-05-31").all())

    def test_custom_allocation(self):
        scores = pd.Series({"A": 1.0, "B": 2.0, "C": np.nan})
        self.assertEqual(validated_allocation(scores, 2, lambda row, k: {"B": 0.8}), {"B": 0.8})
        with self.assertRaises(ValueError):
            validated_allocation(scores, 2, lambda row, k: {"C": 1.0})
        with self.assertRaises(ValueError):
            validated_allocation(scores, 2, lambda row, k: {"B": 1.1})

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            replace(BacktestConfig(), slippage=-1)


if __name__ == "__main__":
    unittest.main()
