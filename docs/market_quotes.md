# 实时行情模块

`market/quotes.py` 是独立的基础设施/应用服务，仅用于行情导航页，不参与回测或历史 Parquet 的写入。

## 数据源

行情页使用 Tushare `realtime_quote(src="sina")`，每批最多 80 只，展示源端行情时间和本地抓取时间。

调仓信号可选的 Tushare 官方 [ETF 实时日线 rt_etf_k](https://tushare.pro/document/2?doc_id=400) 接口支持代码通配符（如 5*.SH、15*.SZ）。它需要单独开通“ETF日线RT”，不意味着开通 ETF 基础信息、历史行情权限后自动拥有实时权限。

实时接口成交量以股、成交额以元计，不做历史 `fund_daily` 的手/千元换算。涨跌幅计算为 (最新价/昨收价-1)×100，单位为百分比。缺少昨收时不推断涨跌幅；若交易时间未提供日期，明确标记为推断日期。实时行情是否最新必须结合供应商交易时间和市场状态核验。

## 线程与缓存

- Streamlit 主线程只负责 UI、参数、快照读取和同步启动研究回测。
- 独立 QuoteService 使用单个 ThreadPoolExecutor I/O 工作线程。一次按所选代码批量请求，避免逐标的发 API。
- 单个在途请求、不重复排队；缓存 TTL 默认 20 秒，手动刷新也受最短 10 秒请求间隔约束。
- 备用 rt_etf_k 通配符客户端的独立 RT 限流默认每分钟 12 次，可通过 `TUSHARE_RT_REQUESTS_PER_MINUTE` 调整；仍须遵循用户自身 Tushare 权限限额。后台 HTTP 超时 8 秒，实时查询不重试。
- 页面离开后不会主动发起刷新；一笔已经开始的请求允许结束。
- 缓存只在内存，线程间通过锁保护，snapshot 返回 DataFrame 副本。
- 请求失败保留上次成功的缓存，并展示错误和数据时间；没有成功快照时不展示报价。
- Qlib 及历史数据文件不在实时 I/O 线程中读写，避免影响主研究任务。

## API

```python
from market.quotes import get_quote_service

service = get_quote_service()
service.request(["510300.SH", "159915.SZ"])  # 非阻塞；True 表示接受请求
snapshot = service.snapshot(["510300.SH", "159915.SZ"])  # 仅内存读取
print(snapshot.pending, snapshot.updated_at, snapshot.error)
print(snapshot.frame)
```

复用缓存时不请求网络。若必须立即重新拉取并已超过最低间隔，可使用 `request(symbols, force=True)`。行情服务避免在用户未选择行情视图时被自动调度。

## 限制

不提供逐笔行情、订单簿、券商实盘交易。实时价格缓存与每日历史行情严格分离，不作为当日已收盘的数据写入回测数据源。
