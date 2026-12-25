"""Generate executable-time paper signals using a saved BacktestConfig JSON."""
import argparse
import json
from pathlib import Path
from datetime import datetime
import time

from backtest.models import BacktestConfig
from data.repository import MarketRepository
from trading.service import CHINA_TZ, TradingService


def main():
    parser = argparse.ArgumentParser(description="ETF research rebalance signal (no real orders)")
    parser.add_argument("--config", required=True, help="JSON containing BacktestConfig parameters")
    parser.add_argument("--date", help="Execution session, YYYY-MM-DD (default today in China)")
    parser.add_argument("--at", default="09:30", help="Execution time in China, HH:MM")
    parser.add_argument("--wait", action="store_true", help="Wait until --at today")
    parser.add_argument("--realtime", action="store_true", help="Query Tushare real-time ETF quotes")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--positions", help="Optional JSON mapping actual ETF symbols to shares")
    parser.add_argument("--portfolio-value", type=float)
    parser.add_argument("--output", help="Optional output .parquet path")
    args = parser.parse_args()
    config = BacktestConfig(**json.loads(Path(args.config).read_text(encoding="utf-8-sig")))
    if args.wait:
        now = datetime.now(CHINA_TZ)
        if args.date and args.date != now.date().isoformat():
            parser.error("--wait can only be used for today")
        hour, minute = map(int, args.at.split(":"))
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        delay = (target - now).total_seconds()
        if delay > 0:
            print(f"Waiting until {target.isoformat()}")
            time.sleep(delay)
    positions = json.loads(Path(args.positions).read_text(encoding="utf-8-sig")) if args.positions else None
    signal = TradingService(MarketRepository(args.data_dir)).latest_signal(
        config, as_of=args.date, realtime=args.realtime, execution_time=args.at,
        current_positions=positions, portfolio_value=args.portfolio_value)
    print(signal.to_string(index=False))
    if args.output:
        path = Path(args.output)
        if path.suffix != ".parquet":
            parser.error("--output must end with .parquet")
        path.parent.mkdir(parents=True, exist_ok=True)
        signal.to_parquet(path, index=False)


if __name__ == "__main__":
    main()
