"""Unit tests of the pure strategy API; no Qlib or data token required."""

import numpy as np
import pandas as pd
import pytest

from strategy import StrategyContext, get_strategy, list_strategies
from strategy.operators import cs_zscore, ema, ma, rank, returns, shift, zscore


@pytest.fixture
def prices():
    dates = pd.bdate_range("2024-01-01", periods=100)
    symbols_and_close = {
        "A": 100.0 * (1.005 ** np.arange(len(dates))),
        "B": 100.0 * (0.998 ** np.arange(len(dates))),
        "C": 100.0 * (1.002 ** np.arange(len(dates))),
    }
    return pd.concat(
        [pd.DataFrame({"date": dates, "symbol": symbol, "close": close})
         for symbol, close in symbols_and_close.items()], ignore_index=True,
    )


def test_operators():
    x = pd.DataFrame({"A": [1.0, 2.0, 3.0], "B": [3.0, 2.0, 1.0]})
    assert ma(x, 2).loc[2, "A"] == 2.5
    assert ema(x, 2).loc[1, "A"] > 1.0
    assert returns(x).loc[1, "A"] == 1.0
    assert np.isnan(returns(x).loc[0, "A"])
    assert zscore(x, 2).loc[2, "A"] > 0
    assert rank(x).loc[0, "B"] == 1.0
    assert cs_zscore(x).loc[0, "B"] > 0
    with pytest.raises(ValueError):
        shift(x, -1)


def test_context_universe(prices):
    dates = pd.DatetimeIndex(prices.date.unique()).sort_values()
    context = StrategyContext(prices, {dates[3]: ["A"], dates[5]: ["C"]})
    eligibility = context.eligibility()
    assert not eligibility.iloc[:3].any(axis=None)
    assert eligibility.loc[dates[4], "A"]
    assert not eligibility.loc[dates[5], "A"]
    assert eligibility.loc[dates[5], "C"]
    assert not StrategyContext(prices, ["B"]).eligibility()["A"].any()


def test_adjustment_is_consistent(prices):
    prices = prices.assign(adj_factor=2.0)
    prices.loc[(prices.symbol == "B") & (prices.date == prices.date.min()), "adj_factor"] = np.nan
    context = StrategyContext(prices)
    raw, adjusted = context.field("close"), context.field("close", adjusted=True)
    pd.testing.assert_series_equal(adjusted["A"], raw["A"] * 2)
    pd.testing.assert_series_equal(adjusted["B"], raw["B"])


def test_registry_and_validation():
    assert {"rotation", "momentum", "reversal", "dual_ma"} <= set(list_strategies())
    with pytest.raises(KeyError):
        get_strategy("does_not_exist")
    with pytest.raises(ValueError):
        get_strategy("dual_ma")({"fast_window": 30, "slow_window": 20})
    with pytest.raises(ValueError):
        get_strategy("reversal")({"lookback": 0})
    with pytest.raises(ValueError):
        get_strategy("reversal")({"unknown": 2})
    with pytest.raises(ValueError):
        get_strategy("momentum")({"min_return": np.nan})


def test_signals(prices):
    context = StrategyContext(prices)
    for key in ("rotation", "momentum", "dual_ma"):
        scores = get_strategy(key)().generate_scores(context)
        assert scores.iloc[-1]["A"] > 0
        assert scores.iloc[-1]["A"] > scores.iloc[-1]["C"]
        assert np.isnan(scores.iloc[-1]["B"])
    reversal = get_strategy("reversal")().generate_scores(context)
    assert reversal.iloc[-1]["B"] > 0
    assert np.isnan(reversal.iloc[-1]["A"])


def test_pool_applies_to_cross_sectional_ranking(prices):
    rotation = get_strategy("rotation")()
    scores = rotation.generate_scores(StrategyContext(prices, ["C"]))
    assert scores["A"].isna().all()
    assert scores.iloc[-1]["C"] == pytest.approx(1.0)


@pytest.mark.parametrize("key", ["rotation", "momentum", "reversal", "dual_ma"])
def test_builtin_scores_do_not_look_ahead(prices, key):
    strategy = get_strategy(key)()
    split = sorted(prices.date.unique())[79]
    scores_full = strategy.generate_scores(StrategyContext(prices))
    scores_prefix = strategy.generate_scores(StrategyContext(prices.loc[prices.date <= split]))
    pd.testing.assert_frame_equal(scores_prefix, scores_full.loc[:split])

