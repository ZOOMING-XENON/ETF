# ETF Research Terminal

一个本地部署、可扩展的 ETF 策略研究工作台。以 Python、Microsoft Qlib、Tushare、Parquet、Streamlit 和 Plotly 构建。聚焦策略开发、截面与时序研究、历史回测和模拟调仓信号，不依赖第三方回测网页，不提交券商实盘订单。

## 1. 快速启动（Windows）

推荐 64 位 Python 3.11。项目的 bat 会自动选择兼容的解释器、建立隔离环境并安装依赖（第一次需要访问 PyPI）。Qlib 0.9.7 不使用 Python 3.14。

1. 将根目录的 `.env_example` 复制为 `.env`（首次启动也会自动复制）。
2. 打开 `.env`，填写自己的 Tushare Token：

   ```dotenv
   TUSHARE_TOKEN=your_token_here
   TUSHARE_REQUESTS_PER_MINUTE=60
   ```

3. 双击 `start.bat`。第一次没有本地 ETF 行情时，若 Token 已填写，会并发下载默认八类代表性 ETF 的三年历史数据。浏览器通过 [http://localhost:8501](http://localhost:8501) 打开。
4. 通过顶部导航进入策略配置，选择策略、参数、股票池类别、时间区间、调仓频率、交易费用与基准，运行回测。结果、研究明细与调仓信号分别独立展示。

已有旧版 21 只 ETF 数据时，双击 `download.bat` 更新为八类代表性 ETF（默认 62 只），也可使用 `start.bat --update` 更新后启动。

如果数据下载失败，可运行 `download.bat` 重试；下载不会清空已成功写入的历史文件。部分 Tushare 接口需要独立积分或权限，见 [数据说明](docs/data.md)。

**没有 Token 时可演示：** 在 PowerShell 或命令行执行：

```powershell
.\start.bat --demo
```

该模式创建独立的 `data/demo/` 合成数据，Dashboard 明确标识 DEMO；任何模拟结果都不代表市场历史表现。

### 手动安装（跨平台）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m script.download
python -m streamlit run dashboard/app.py
```

Linux/macOS 激活脚本为 `source .venv/bin/activate`。如要更新数据，可重复运行下载命令；自定义股票池：

```powershell
.\download.bat --symbols 510300.SH 510500.SH 512100.SH 518880.SH
.\download.bat --years 3 --workers 6
```

## 2. 项目结构及职责

```text
ETF/
├── strategy/              # 策略领域：基类、上下文、参数、算子、四种策略
├── backtest/              # 回测应用服务、Qlib 适配、组合规则、绩效、快照
├── data/                  # 行情仓储、Tushare 客户端、Parquet（本地）
│   ├── market/            # ETF 日线分标的存储
│   ├── benchmarks/       # 指数基准日线
│   └── results/          # 每轮回测独立的 Parquet 快照及 JSON 配置
├── script/download/       # 全局限流、并发下载、重试
├── trading/               # 指定时间目标持仓/调仓信号，实时行情适配
├── market/                # 独立异步实时行情服务，不依赖 Qlib
├── ploter/                # 纯 Plotly 图形函数
├── dashboard/             # 浏览器展示层
├── docs/                  # 策略、数据、回测、交易开发文档
├── tests/                 # 单元测试、图表测试、真实 Qlib 集成测试
├── examples/              # 配置示例
├── .github/workflows/     # GitHub Actions Linux/Windows CI
├── .env_example
├── start.bat
└── download.bat
```

DDD 分层原则：数据访问由 Repository 实现；策略领域只计算分数序列；组合规则将分数转化为目标仓位；Qlib 基础设施负责成交、仓位、现金及账户；回测服务编排所有步骤；Dashboard 不计算回测、不访问 Tushare Token；图表层只依赖 DataFrame。

## 3. 行情监控与 ETF 分类

数据池覆盖宽基、行业、主题、策略、跨境、债券、商品、货币八类 ETF。默认下载经过分类核验的 62 只代表性产品，保留已有标的，并支持按分类配置股票池。分类参考 Tushare 的 ETF 基础信息、跟踪指数和产品名称；不明确的标的标注未分类，研究者应核验分类口径。

顶部导航可切换研究配置、回测表现、风险与 IC、组合持仓、交易明细、调仓信号和实时行情。行情页使用 Tushare `realtime_quote` 新浪源，独立线程批量拉取，离开后停止调度。调仓信号的可选实时报价仍需 `rt_etf_k` 权限。具体说明见 [实时行情](docs/market_quotes.md)。

## 4. 内置策略

| 策略 | 注册键 | 研究逻辑 | 默认调仓 |
|---|---|---|---|
| ETF 轮动 | rotation | 加权 20/60 日动量截面排名，可选趋势过滤 | 每周 |
| 动量跟踪 | momentum | 历史收益率与绝对动量门槛，可选 EMA 确认 | 每周 |
| 短期反转 | reversal | 近期收益率的相反数，可选仅下跌标的 | 每周 |
| 双均线 | dual_ma | 快线高于慢线时持有，按相对均线差值排序 | 每日 |

默认采用长仓等权 Top K，通过 NaN 信号排除资产。无有效分数时目标为空仓。每一策略的参数可以在 Dashboard 动态修改。以上均为初始研究范例，不是经实证验证的最优参数。

### 编写自己的策略

在 `strategy/` 创建 Python 文件，继承 `BaseStrategy`，声明参数，使用 `StrategyContext`、算子库实现 `compute_scores`。Dashboard 自动发现新增策略，无需修改 UI 或 Qlib 适配器。

详见 [策略 API](docs/strategy_api.md)，包括参数、时序算子、截面算子和动态股票池示例。未来可以在策略中接入机器学习预测分数，或者替换组合构建适配器。

## 5. 回测与绩效

- 日线、日/周/月调仓。策略在 t 日收盘后计算，t+1 的实际交易日开盘成交；周/月在首个交易日执行。
- Qlib `Exchange` 和 `SimulatorExecutor` 真正负责订单执行及会计。Parquet 是持久化数据源，临时 Qlib binary provider 仅用于兼容本地 Qlib 原生接口。
- 可配置初始资金、佣金、最低佣金、固定比例滑点；以 100 股为交易单位，卖出先于买入。
- 静态池：固定选定 ETF 范围。动态池：基于已有样本的上市/退市日期、有效行情与可调历史成交金额门槛。
- 基准：HS300（000300.SH）、CSI500（000905.SH）、CSI1000（000852.SH）。
- 支持净值、几何相对净值、回撤、年化收益、Sharpe、IC/ICIR、换手等；定义与局限见 [回测说明](docs/backtest.md)。
- 回测成功自动保存独立 Parquet 快照到 `data/results/`，含配置、警告、账户报告、成交、持仓、分数和指标。

也可完全通过 Python/CLI 运行：

```powershell
python -m backtest --config examples/rotation.json
```

## 6. 模拟调仓信号

Dashboard 的交易信号区域可选日期、调仓时刻以及是否获取实时 ETF 报价。只复用上一完整交易日的策略分数；实时数据用于估算目标份额，不用尚未收盘的日 K 计算策略因子。

可以在实际执行时间由系统调度调用 CLI，或用 `--wait` 等待今天指定时间：

```powershell
python -m trading --config examples/rotation.json --at 09:30 --realtime --wait
```

明确区分目标仓位和实际买卖差额；实际持仓需要通过 `--positions` 传入，详见 [交易信号文档](docs/trading.md)。

## 7. 测试与版本管理

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

测试包括策略前视偏差检查、算子、股票池、数据仓储、调仓时序、IC、Qlib binary provider、Plotly 图表以及真实 Qlib 离线集成测试。CI 以 Python 3.11 在 Windows 与 Ubuntu 分别运行，不依赖 Token 或市场数据。

远程仓库：<https://github.com/ZOOMING-XENON/ETF.git>

采用 `main` 稳定分支与 `feature/<功能>` 开发分支。建议通过 PR 和 CI 后合并，中文 commit message。不要提交 `.env`、本地行情、回测结果或虚拟环境（已加入 .gitignore）。

## 8. 已知边界

这是一套研究系统，并未实现实时实盘撮合、券商接口、交易所涨跌停/排队、每类 ETF 的 T+0/T+1 差异、真实市场冲击或所有公司行动的独立现金处理。完整复权因子缺失时整只 ETF 使用原始价格，分红回报可能失真；默认精选股票池不等同于无幸存者偏差的全历史 ETF 市场。

Qlib 官方参考：[Qlib Backtest](https://qlib.readthedocs.io/en/latest/component/backtest.html)。
