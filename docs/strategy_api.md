# 策略开发接口

策略层只负责由**收盘后已知信息**生成信号，不直接操作资金、账户或 Qlib 撮合。回测和交易信号模块遵循统一的 `BaseStrategy` 接口，策略开发者可以独立进行截面选股、时序择时、因子或机器学习预测研究。

## 策略最小示例

在 `strategy/` 下新建 `my_strategy.py`：

```python
import pandas as pd
from strategy import BaseStrategy, Parameter, StrategyContext
from strategy.operators import returns, ma


class MyStrategy(BaseStrategy):
    key = "my_strategy"  # 唯一的小写英文标识
    name = "自定义策略"  # Dashboard 展示名称
    description = "基于回报率和趋势均线的多头策略"
    default_top_k = 3
    default_rebalance = "weekly"

    parameters = {
        "window": Parameter("收益率窗口", int, 20, 2, 250, 1),
        "trend": Parameter("均线窗口", int, 60, 2, 250, 1),
    }

    def compute_scores(self, context: StrategyContext) -> pd.DataFrame:
        close = context.field("close", adjusted=True)
        score = returns(close, self.params["window"])
        return score.where(close > ma(close, self.params["trend"]))
```

系统会自动发现 `strategy/` 内具体的 `BaseStrategy` 子类，加载其参数并生成 Dashboard 配置项；文件名无需与 `key` 完全一致。避免重复的 `key`。编辑已加载的策略模块后需重启服务；只放入受信任的 Python 代码。

## 策略类契约

| 属性或方法 | 用途 |
| --- | --- |
| `key` | 唯一标识（以小写字母开头，可含数字、下划线） |
| `name`, `description` | Dashboard 名称和说明 |
| `parameters` | 参数名到 `Parameter` 对象的映射 |
| `default_top_k` | 默认持仓标的数量，由执行模块应用 |
| `default_rebalance` | `daily`、`weekly`、`monthly` 之一，由执行模块应用 |
| `self.params` | 构造策略时合并用户值和默认值并校验后的字典 |
| `validate_params()` | 可选，校验多个参数组合的关系 |
| `compute_scores(context)` | 实现信号计算，返回宽表 |
| `generate_scores(context)` | 外部调用入口；校验输出、对齐日期/标的并应用股票池 |

### `Parameter`

```python
Parameter(
    label="窗口长度",
    type=int,            # int、float、bool、str
    default=20,
    min_value=2,         # 可省略
    max_value=250,       # 可省略
    step=1,              # Dashboard 控件步长，可省略
    choices=None,        # 可设为固定选项元组
    description="以交易日为单位",
)
```

所有未知参数或不符合类型、范围、选项的值都会报错。多个参数之间的限制在 `validate_params()` 中定义，例如要求快均线窗口小于慢均线窗口。

## `StrategyContext` 与数据结构

`StrategyContext(prices=prices, universe=universe)` 的 `prices` 是长表，至少包含 `date`（日频交易日）、`symbol`（ETF 代码）和 `close`。其余常用字段为 `open`、`high`、`low`、`volume`、`amount`、`adj_factor`。每个（交易日，标的）组合只能存在一行，同一天的不同标的无需全部有数据。

- `context.field("close", adjusted=True)`：返回日期 × 标的的价格宽表。若某标的各个有效收盘日的正复权因子均完整，则使用该标的累计复权因子计算乘法调整价；缺失或不完整时整条序列保持原始价格，避免把部分数据复权引起跳变。复权因子数据质量会影响收益和策略信号，应先检查完整性。缺失行情保留为 `NaN`。
- `context.field("open")`：原始开盘价（默认不复权）。可以读取数据表的其他数值字段。
- `context.eligibility()`：返回同维度布尔宽表，表示信号日存在有效收盘价且处于当时生效的股票池。
- `context.dates`、`context.symbols`：日期与代码索引。

股票池参数 `universe` 有三种形式：

```python
# 全部具有当日有效行情的标的
context = StrategyContext(prices, universe=None)

# 静态股票池
context = StrategyContext(prices, universe=["510300.SH", "510500.SH"])

# 动态股票池：仅从给定生效日开始使用对应名单
context = StrategyContext(prices, universe={
    "2024-01-02": ["510300.SH"],
    "2024-07-01": ["510300.SH", "510500.SH"],
})
```

动态股票池中的每个日期表示生效时点，而非固定整体样本；下一条生效前一直使用最近名单。首个生效日之前不持有任何标的。新增 ETF 可使用此前真实存在的历史行情作为指标预热输入，但不得提前变成交易候选。**截面排名或标准化前应使用 `context.eligibility()` 掩码**，避免股票池之外的标的影响截面分数。

## 算子

`strategy.operators` 内函数均接收 pandas 宽表，输出保持相同轴：

| 函数 | 含义 |
| --- | --- |
| `shift(x, periods=1)` | 向后滞后，禁止负数期（未来数据） |
| `ma(x, window)` / `MA` | 简单移动平均 |
| `ema(x, window)` / `EMA` | 指数移动平均 |
| `returns(x, window=1)` | 滚动收益率 `x / shift(x, window) - 1` |
| `volatility(x, window)` | 滚动样本标准差 |
| `zscore(x, window)` | 时间序列滚动标准化 |
| `rank(x, ascending=True, pct=True)` | 每日截面排名，默认输出分位数 |
| `cs_zscore(x)` | 每日截面标准化 |

所有滚动算子只使用当前及过去数据，需要足够历史窗口，不应使用 `bfill`（未来数据填充）；零波动窗口的 z-score 未定义，用 `NaN` 表示。

## 内置策略

| Key | 信号逻辑 | 默认频率 |
| --- | --- | --- |
| `rotation` | 20/60 日收益率截面分位排名，权重合成并经过长期均线过滤 | weekly |
| `momentum` | 绝对动量收益率，按最低动量阈值和 EMA 趋势过滤 | weekly |
| `reversal` | 短期收益率取负数，优先近期下跌标的 | weekly |
| `dual_ma` | 快均线高于慢均线时成为多头候选，按均线相对差值排序 | daily |

双均线采用持仓状态，而非只在金叉日产生单日信号，以避免金叉后的第二天因分数缺失而意外退出。

## 独立测试和 ML 扩展

```python
from strategy import StrategyContext, get_strategy, list_strategies

print(list_strategies().keys())
strategy = get_strategy("rotation")({"short_window": 15})
scores = strategy.generate_scores(StrategyContext(prices))
print(scores.tail())
```

输出示意：

| date | 510300.SH | 510500.SH | 159915.SZ |
| --- | ---: | ---: | ---: |
| 2024-01-03 | 0.67 | NaN | 1.00 |
| 2024-01-04 | 1.00 | 0.33 | 0.67 |

分数越高越优先；`NaN` 表示主动排除或历史数据不足，**0 是合法分数**。评分时点位于该交易日收盘后，因此不能以当日收盘价假设已成交。所有自定义模型也必须遵循此时点约束，训练数据、标签结束时点及特征标准化需防止前视偏差；系统不会自动验证用户的模型是否有未来泄漏。未来接入机器学习时，可将模型逐日预测值直接转成该评分矩阵，无需更改回测执行层。

运行纯策略单测（无需 Tushare Token）：

```bash
python -m pytest tests/test_strategy.py -q
```


## 自定义组合权重

默认使用等权 Top K。若需要非等权配置或现金仓位，可在策略中覆盖
`allocate(self, scores: pd.Series, top_k: int) -> dict[str, float]`。
传入的 scores 仅是上一完整交易日的已验证截面分数；NaN 表示不可选。

```python
def allocate(self, scores, top_k):
    candidates = scores.dropna().loc[lambda s: s > 0].nlargest(top_k)
    if candidates.empty:
        return {}
    # 80% 资金按分数配置，20% 留作现金
    return (0.8 * candidates / candidates.sum()).to_dict()
```

应用服务会检查每个标的的资格、非负有限权重、Top K 数量及总权重不超过 1；
因此该接口目前支持长仓和留现金，但不支持杠杆或做空。回测与模拟交易共用同一配置逻辑。
