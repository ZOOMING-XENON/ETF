"""A real Qlib execution against deterministic local Parquet: never needs Tushare."""
import numpy as np
import pandas as pd
import pytest

from backtest import BacktestConfig, BacktestEngine
from data.repository import MarketRepository
from backtest.store import ResultRepository
from test_backtest_core import synthetic


@pytest.mark.integration
def test_actual_qlib_fill_and_result(tmp_path):
    pytest.importorskip("qlib")
    repo = MarketRepository(tmp_path / "data")
    bars, benchmark, metadata = synthetic()
    metadata = metadata.assign(name=metadata["symbol"])
    repo.write_metadata(metadata)
    for code, group in bars.groupby("symbol"):
        repo.write_prices(code, group)
    benchmark = benchmark.assign(symbol="000300.SH", open=benchmark["close"], high=benchmark["close"],
                                 low=benchmark["close"], volume=1e7, amount=3e10)
    repo.write_prices("000300.SH", benchmark, benchmark=True)
    config = BacktestConfig(strategy_key="momentum", start="2024-04-01", end="2024-06-03",
                            top_k=1, rebalance="weekly", initial_cash=100_000)
    result = BacktestEngine(repo).run(config)
    assert len(result.equity) > 10
    assert np.isfinite(result.equity["strategy"]).all()
    assert not result.trades.empty
    assert not result.holdings.empty
    assert (result.trades["quantity"] > 0).all()
    assert (result.trades["cost"] >= 0).all()
    assert (result.report["cash"] >= -1e-5).all()
    assert (result.holdings.groupby("date")["weight"].sum() <= 1.0001).all()
    run = ResultRepository(tmp_path / "results").save(result)
    assert (run / "equity.parquet").exists()
    assert (run / "config.json").exists()
