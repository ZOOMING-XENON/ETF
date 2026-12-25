# 行情数据与 Tushare

## 下载与配置

先复制 `.env_example` 为 `.env`，在 `TUSHARE_TOKEN` 填入自己的 Token；不要提交 `.env`。
在项目根目录和已经安装所需依赖的 Python 3.11 环境中运行：

```powershell
python -m script.download
```

默认拉取最近 3 年的 21 只种子 ETF、沪深300、中证500、中证1000。下载线程数默认为 6；所有线程共享限流器（默认每分钟 60 次请求）。并发用于覆盖网络等待，而非绕过接口限制。重试后仍失败的标的会记录错误；成功文件与之前已经存在的历史数据仍然保留，命令返回非零退出码。

```powershell
# 增加自选标的（基准指数仍会同步下载）
python -m script.download --symbols 510300.SH 510500.SH 518880.SH

# 日期窗口、线程数和全局限流
python -m script.download --start 2023-01-01 --end 2026-01-01 --workers 6 --requests-per-minute 60

# 需要大量网络请求；应确认权限、配额和耗时
python -m script.download --all-etfs

# 复权接口没有权限时可以明确跳过；回测结果将不包含相应复权影响
python -m script.download --skip-adjustment
```

下载命令可重复运行，重叠交易日更新、不重叠交易日保留。长历史按最多约 3 年的下载窗口切分，避免接口返回上限造成截断。默认无需任何实盘交易账户。

## 接口与权限

| Tushare 接口 | 用途 |
|---|---|
| [`fund_daily`](https://tushare.pro/document/2?doc_id=127) | 场内 ETF 历史日线 |
| [`fund_adj`](https://tushare.pro/document/2?doc_id=199) | ETF 复权因子（可选；缺失时明确保留空值） |
| [`etf_basic`](https://tushare.pro/document/2?doc_id=385) | ETF 名称、上市状态、上市时间 |
| [`fund_basic`](https://tushare.pro/document/2?doc_id=19) | 基金上市、退市日期等补充信息 |
| [`index_daily`](https://tushare.pro/document/2?doc_id=95) | 基准指数日线 |
| [`rt_etf_k`](https://tushare.pro/document/2?doc_id=400) | ETF 实时日 K，需在权限中心额外开通 |

接口权限可能调整，以当前官方权限中心为准。ETF 日线接口目前的单独官方页面标明至少 5000 积分，指数日线页面标明至少 2000 积分。ETF 实时日 K 并不包含在普通日线权限中。此项目不负责购买积分、开通权限。

## 文件结构

```text
data/
  market/510300.SH.parquet
  market/...
  benchmarks/000300.SH.parquet  # HS300
  benchmarks/000905.SH.parquet  # CSI500
  benchmarks/000852.SH.parquet  # CSI1000
  etf_universe.parquet
```

每个标的独立保存，采用原子替换而不是原地直接写入。行情表主键为 `symbol, date`，字段：

| 字段 | 单位与含义 |
| --- | --- |
| `date` | 交易日（datetime） |
| `symbol` | 带交易所后缀的 Tushare 代码 |
| `open`, `high`, `low`, `close` | 原始日 K 价格，不是自动复权后的价格 |
| `volume` | 股；历史接口原始“手”已乘以 100 |
| `amount` | 元；历史接口原始“千元”已乘以 1000 |
| `adj_factor` | ETF 复权因子，未知则为 NaN，指数不提供基金复权因子 |

## 数据访问 API

```python
from data import MarketRepository

repo = MarketRepository('data')
symbols = repo.available_symbols()
universe = repo.list_symbols()  # 已下载标的 + 上市/退市日期等元数据
prices = repo.load_prices(['510300.SH', '510500.SH'], start='2024-01-01')
benchmark = repo.load_benchmark('CSI1000', start='2024-01-01')
eligible = repo.load_universe(as_of='2024-01-01')
cached = repo.cached_quotes(symbols)  # source=local_eod
```

指定的标的缺少历史文件会抛出 `DataNotAvailableError`，不会静默忽略。`load_universe(as_of=...)` 利用已下载标的的上市/退市日期和最早真实行情检查时间可用性。种子池是当下选定的研究池，即使使用动态上市筛选，也不能保证不存在幸存者偏差；历史全市场研究应扩展至包含已退市 ETF 的可回溯股票池，并验证历史元数据覆盖情况。

读实时数据：

```python
from data.tushare_client import TushareClient

client = TushareClient.from_env()
live = client.realtime_quotes(['510300.SH'])
```

`rt_etf_k` 不可用时抛出 `TushareError`，不会自动假装成实时数据。显式调用 `repo.cached_quotes(...)` 才能选择使用缓存收盘日线。实时响应记录 `source`、`retrieved_at` 和接口返回的 `trade_time`；非交易时段的报价可能并非新成交，执行信号前应检查报价日期和时间。
