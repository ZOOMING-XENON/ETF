"""Generate deterministic synthetic OHLCV solely for offline UI/test exercises.

Artificial data are written to data/demo, never mixed with actual Tushare prices.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from data.repository import BENCHMARKS, DEFAULT_ETFS, MarketRepository


def generate(root="data/demo"):
    repo = MarketRepository(root)
    rng = np.random.default_rng(2026)
    last = pd.Timestamp.today().normalize()
    dates = pd.bdate_range(last - pd.DateOffset(years=3), last)

    def bars(symbol, drift, initial, adjustment=True):
        close = initial * np.exp(np.cumsum(rng.normal(drift, .012, len(dates))))
        open_price = np.r_[initial, close[:-1]] * (1 + rng.normal(0, .004, len(dates)))
        high = np.maximum(open_price, close) * (1 + rng.uniform(.001, .015, len(dates)))
        low = np.minimum(open_price, close) * (1 - rng.uniform(.001, .015, len(dates)))
        volume = rng.integers(100_000, 30_000_000, len(dates))
        return pd.DataFrame({"date": dates, "symbol": symbol, "open": open_price,
                             "high": high, "low": low, "close": close, "volume": volume,
                             "amount": volume * close, "adj_factor": 1.0 if adjustment else np.nan})

    for i, (symbol, name) in enumerate(DEFAULT_ETFS.items()):
        repo.write_prices(symbol, bars(symbol, .0001 + (i % 5 - 2) * .00012, 1.5 + i / 10))
    for symbol in BENCHMARKS.values():
        repo.write_prices(symbol, bars(symbol, .00012, 3000, False), benchmark=True)
    repo.write_metadata(pd.DataFrame({"symbol": list(DEFAULT_ETFS),
                                     "name": ["DEMO " + name for name in DEFAULT_ETFS.values()],
                                     "list_date": dates[0]}))
    (Path(root) / "SYNTHETIC_DATA.txt").write_text(
        "Synthetic, deterministic artificial business-day prices. Not market data.\n", encoding="utf-8")
    print(f"Generated artificial demo data in {Path(root).resolve()}")


if __name__ == "__main__":
    generate()
