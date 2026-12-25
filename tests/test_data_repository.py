import pandas as pd
import pytest

from data.repository import DataNotAvailableError, MarketRepository, normalize_symbol
from data.tushare_client import TushareClient, TushareError


def _bars(symbol="510300.SH", dates=("2024-01-02", "2024-01-03")):
    return pd.DataFrame({
        "date": pd.to_datetime(list(dates)), "symbol": symbol,
        "open": 3.0, "high": 3.2, "low": 2.9, "close": 3.1,
        "volume": 1_000, "amount": 3_100, "adj_factor": 1.0,
    })


def test_parquet_round_trip_and_date_filter(tmp_path):
    repo = MarketRepository(tmp_path)
    assert repo.load_prices().empty
    repo.write_prices("510300.SH", _bars())
    repo.write_prices("000852.SH", _bars("000852.SH"), benchmark=True)
    assert repo.available_symbols() == ["510300.SH"]
    assert repo.load_benchmark("CSI1000")["symbol"].unique().tolist() == ["000852.SH"]
    assert len(repo.load_prices("510300.SH", start="2024-01-03")) == 1
    with pytest.raises(DataNotAvailableError):
        repo.load_prices(["510500.SH"])


def test_incremental_merge_preserves_factors(tmp_path):
    repo = MarketRepository(tmp_path)
    repo.write_prices("510300.SH", _bars())
    new = _bars(dates=("2024-01-03", "2024-01-04"))
    new["close"] = 3.2
    new["adj_factor"] = float("nan")
    repo.write_prices("510300.SH", new)
    hist = repo.load_prices("510300.SH")
    assert len(hist) == 3
    assert hist.iloc[1]["close"] == 3.2
    assert hist.iloc[1]["adj_factor"] == 1.0
    assert pd.isna(hist.iloc[2]["adj_factor"])
    assert repo.cached_quotes("510300.SH").iloc[0]["source"] == "local_eod"


def test_point_in_time_listing_dates(tmp_path):
    repo = MarketRepository(tmp_path)
    repo.write_prices("510300.SH", _bars())
    repo.write_prices("510500.SH", _bars("510500.SH", ("2024-01-03", "2024-01-04")))
    repo.write_metadata(pd.DataFrame({"symbol": ["510300.SH", "510500.SH"], "name": ["a", "b"],
                                      "list_date": ["2023-01-01", "2024-01-03"],
                                      "delist_date": ["2024-01-04", None]}))
    assert repo.load_universe("2024-01-02") == ["510300.SH"]
    assert repo.load_universe("2024-01-03") == ["510300.SH", "510500.SH"]
    assert repo.load_universe("2024-01-04") == ["510500.SH"]


def test_normalize_tushare_and_optional_factor(monkeypatch):
    client = TushareClient("test_token")
    raw = pd.DataFrame({"ts_code": ["510300.SH"], "trade_date": ["20240102"], "open": [3.0],
                        "high": [3.2], "low": [2.9], "close": [3.1], "vol": [100], "amount": [300]})

    def call(endpoint, **kwargs):
        if endpoint == "fund_daily":
            return raw
        raise TushareError("permissions required")

    monkeypatch.setattr(client, "_call", call)
    out = client.etf_history("510300.SH", "2024-01-01", "2024-02-01")
    assert out.iloc[0]["volume"] == 10000
    assert out.iloc[0]["amount"] == 300000
    assert pd.isna(out.iloc[0]["adj_factor"])


def test_symbol_validation_and_rt_no_silent_fallback():
    with pytest.raises(ValueError):
        normalize_symbol("../../.env")
    with pytest.raises(TushareError):
        TushareClient("")


def test_exchange_catalog_excludes_off_exchange(monkeypatch):
    from data.tushare_client import TushareClient
    client = TushareClient("test")
    monkeypatch.setattr(client, "_call", lambda endpoint, **kwargs: pd.DataFrame({
        "ts_code": ["159070.OF", "510300.SH"],
        "csname" if endpoint == "etf_basic" else "name": ["基金", "沪深300ETF"],
    }))
    assert client.etf_metadata().symbol.tolist() == ["510300.SH"]
