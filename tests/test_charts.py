import pandas as pd

from ploter.chart import candlestick, drawdown_curve, equity_curve, holdings_chart, ic_curve


def test_candlestick_and_volume():
    prices = pd.DataFrame({
        "date": pd.date_range("2025-01-01", periods=3),
        "symbol": ["510300.SH"] * 3,
        "open": [1.0, 1.1, 1.2],
        "high": [1.2, 1.3, 1.4],
        "low": [0.9, 1.0, 1.1],
        "close": [1.1, 1.2, 1.3],
        "volume": [100, 200, 300],
    })
    fig = candlestick(prices, "510300.SH")
    assert len(fig.data) == 2
    assert fig.data[0].type == "candlestick"
    assert fig.data[1].type == "bar"
    assert fig.layout.xaxis.rangeslider.visible is False


def test_backtest_figures():
    index = pd.date_range("2025-01-01", periods=3)
    equity = pd.DataFrame({"strategy": [1, 1.1, 1.0], "benchmark": [1, 1.02, 1.03],
                           "excess": [1, 1.08, .97]}, index=index)
    assert len(equity_curve(equity).data) == 3
    assert drawdown_curve(equity).data[0].y[-1] < 0
    assert len(ic_curve(pd.Series([.1, -.2, .3], index=index), window=2).data) == 2
    assert len(holdings_chart(pd.DataFrame({"date": index, "symbol": ["a", "b", "c"],
                                            "weight": [.1, .2, .3]})).data) == 1
