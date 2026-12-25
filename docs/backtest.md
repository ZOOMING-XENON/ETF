# 回测模块设计

## 入口

`BacktestEngine(repo).run(BacktestConfig(...)) -> BacktestResult`。此应用服务不依赖 Streamlit；可通过构造函数注入另一个具有 run 方法的基础设施适配器进行测试，默认只使用真实 Qlib。

## 数据流

1. Repository 加载截至 end 的全部本地历史，开始日之前的数据仅用于预热。
2. 指数交易日作为统一日历；数据按 date、symbol 排序。动态池通过上市、退市、行情观测及历史均值成交额构造，静态池则固定。
3. 策略获得上下文，返回日期 × ETF 的分数；可选资产由 NaN 排除。
4. 组合调度器使用上一交易日分数，在下一个调仓日构建等权 Top K，平分目标资金。首次回测可提前初始化；之后按日、周首日或月首日调仓。
5. `QlibBackend` 从 Parquet 收到数据，构建临时 calendars、instruments、features 的 Qlib binary provider。Qlib 的 Exchange、SimulatorExecutor 执行普通订单、费用和账户估值。
6. 从 Qlib 账户报告提取实际成交、持仓和扣费净值，计算诊断指标。

## 定价与费用

累计复权因子按标的首个有效观测归一；调整后的价格与对应调整后的数量用于 Qlib 记账，实际成交价格及股数再换算回原始单位。因子必须完整且正数，不完整时整只 ETF 按原始价格处理，并在报告中展示警告。

订单生成时使用执行日开盘价估算份额，交易价格为开盘价 × (1 ± 滑点)。佣金按成交额收取、有最低佣金；Qlib 处理成交现金约束、卖出后买入。无法取得当日有效开盘报价的标的不会被买卖，已有仓位继续持有。缺失收盘报价用于识别无法交易；这不代表真实交易所停牌、涨跌停和流动性约束回放。

默认假设长仓、无融资融券、无杠杆和额外税费。现金收益为 0。100 股交易单位和费用约束意味着实际权重与目标权重可能不完全一致。

## 指标口径

| 指标 | 定义 |
|---|---|
| 净值 | Qlib 每日收盘账户总资产 / 初始资产（扣除费用） |
| 基准净值 | 选定指数从起始资金时点复利累积的价格回报 |
| 相对净值 | 策略净值 / 基准净值 |
| 年化收益 | 最终净值的 252/n 次方 - 1，n 为报告交易日数 |
| 年化超额 | 策略年化收益 - 基准年化收益 |
| Sharpe | 日净收益均值 / 样本标准差 × sqrt(252)，无风险利率 0 |
| 最大回撤 | 策略净值相对历史最高值（含初始净值 1）的最大下跌，负值 |
| 年化波动 | 日净收益样本标准差 × sqrt(252) |
| 信息比率 | 日净收益减去日基准收益的均值 / 样本标准差 × sqrt(252) |
| Rank IC | t 日截面分数和 t+1 日收盘到收盘收益之间的 Spearman 相关 |
| ICIR | 有效日 Rank IC 的均值 / 样本标准差，不年化 |
| 换手 | Qlib 每日 turnover 的均值 |
| 胜率 | 正日收益占全部报告交易日的比例 |

横截面少于三个有效观测或分数/收益恒定时 IC 不定义；最后一日没有未来收益，IC 为空。IC 是诊断，不参与订单与交易决策。周/月调仓也默认展示一日 Rank IC，未来可扩展不同持有周期的标签定义。

## 研究结果

`BacktestResult` 包含 metrics、equity、trades、holdings、ic、scores、targets、report、warnings 与 config。所有 DataFrame 可在 Python 中直接分析；`ResultRepository.save()` 将结果独立保存（Parquet 数据、JSON 配置/警告）。每次 run 有唯一 ID。快照不复制原始数据，未来若重下载历史数据，其结果可能改变；重要研究应保留对应的行情版本。

## 外部接口

- Qlib Python API：https://qlib.readthedocs.io/en/latest/reference/api.html
- Qlib 回测组件：https://qlib.readthedocs.io/en/latest/component/backtest.html
