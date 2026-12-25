# 调仓信号服务

此模块只计算目标仓位和模拟调仓差额，不连接券商账户也不发送订单。

```python
from backtest import BacktestConfig
from trading import TradingService
from data import MarketRepository

config = BacktestConfig(strategy_key="rotation", rebalance="weekly", top_k=3)
signals = TradingService(MarketRepository("data")).latest_signal(
    config, as_of="2026-12-25", execution_time="09:30", realtime=False
)
```

- as_of：指定中国交易日期。
- execution_time：中国交易所当地时间（09:30 至 15:00，排除午间休市），用于计划和记录。
- realtime：如果为 True，必须是今天；使用 Tushare rt_etf_k，需要相应权限。输出的是实际获取时刻的报价，不是指定历史时刻的快照。若接口失败，明确报错。
- current_positions：可选，真实已有份额的映射，例如 {"510300.SH": 1000}。不传则显示目标数量，不会伪装成已知的买卖指令。
- portfolio_value：可选，组合当前总资产；未提供则用配置的初始资金估算目标数量。

计算采用上一完整交易日收盘数据并遵循回测的固定/动态池和日、周、月调仓规则，实时价格仅用来估算下单数量。节假日及最新交易日以本地基准日历判断；最新行情未包含当天时，明确标注交易日尚未确认，应先检查交易日历。真实现有仓位和实时行情时间戳需要执行者核实。

命令行：

```powershell
# 读取 Dashboard 导出的策略配置
python -m trading --config examples/rotation.json --date 2026-12-25 --at 09:30
# 在今日指定时间打印信号并保存 Parquet
python -m trading --config examples/rotation.json --at 09:30 --wait --realtime --output data/results/signal.parquet
# 带实际持仓、总资产参数
python -m trading --config examples/rotation.json --at 09:30 --positions positions.json --portfolio-value 1000000
```

可在 Windows 任务计划程序中安排上述命令，工作目录为项目根目录，解释器选择项目隔离环境。建议在执行前刷新历史行情。--wait 只等待当日时刻，不会自行设置系统后台任务。
