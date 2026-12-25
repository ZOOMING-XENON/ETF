"""Headless reproducible backtest with a saved configuration."""
import argparse
import json
from pathlib import Path

from backtest.engine import BacktestConfig, BacktestEngine
from backtest.store import ResultRepository
from data.repository import MarketRepository


def main():
    parser = argparse.ArgumentParser(description="Run ETF research backtest through Qlib")
    parser.add_argument("--config", required=True)
    parser.add_argument("--data-dir", default="data")
    args = parser.parse_args()
    config = BacktestConfig(**json.loads(Path(args.config).read_text(encoding="utf-8-sig")))
    repo = MarketRepository(args.data_dir)
    result = BacktestEngine(repo).run(config)
    print(json.dumps(result.metrics, ensure_ascii=False, indent=2))
    for warning in result.warnings:
        print("WARNING:", warning)
    print("Saved:", ResultRepository(Path(args.data_dir) / "results").save(result))


if __name__ == "__main__":
    main()
