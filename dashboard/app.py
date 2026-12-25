"""Run from the project root: python -m streamlit run dashboard/app.py."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, timedelta, time
from pathlib import Path
import sys
import os
import json

# Streamlit executes this file directly. Preserve top-level project imports.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import streamlit as st

from backtest.engine import BacktestConfig, BacktestEngine
from dashboard.layout_resizer import layout_resizer
from dashboard.ui import masthead, page_heading, plot
from data.repository import MarketRepository
from ploter.chart import candlestick, drawdown_curve, equity_curve, holdings_chart, ic_curve
from strategy.registry import list_strategies


st.set_page_config(page_title="ETF Research Terminal", layout="wide", initial_sidebar_state="collapsed")
masthead()
settings, overview, risk, portfolio, trades, signals, live = st.tabs(
    ["研究配置", "回测表现", "风险与 IC", "组合持仓", "交易明细", "调仓信号", "更多行情"],
    key="view", on_change="rerun",
)

data_root = Path(os.getenv("ETF_DATA_DIR", str(PROJECT_ROOT / "data")))
repo = MarketRepository(data_root)
demo_mode = (data_root / "SYNTHETIC_DATA.txt").exists()
if demo_mode:
    st.warning("DEMO | 当前为合成行情演示，不是真实市场数据。")

try:
    instruments = repo.list_symbols()
    if instruments is None:
        instruments = pd.DataFrame(columns=["symbol", "name"])
except Exception as exc:
    instruments = pd.DataFrame(columns=["symbol", "name"])
    st.warning(f"本地行情列表读取失败：{exc}")

if not instruments.empty and "symbol" in instruments.columns:
    instruments = instruments.drop_duplicates("symbol").copy()
    instruments["symbol"] = instruments["symbol"].astype(str)
    names = dict(zip(instruments["symbol"], instruments.get("name", instruments["symbol"])))
else:
    names = {}

symbols = sorted(names)


def symbol_label(symbol: str) -> str:
    name = names.get(symbol)
    return f"{symbol}  {name}" if name and str(name) not in ("nan", symbol) else symbol


def strategy_source(strategy_key: str) -> str:
    """Read the selected strategy module for the read-only source viewer."""
    source_path = PROJECT_ROOT / "strategy" / f"{strategy_key}.py"
    return source_path.read_text(encoding="utf-8")


def normalize_layout(value) -> tuple[float, float, float]:
    """Keep draggable panel proportions usable at every viewport width."""
    fallback = (20.0, 54.0, 26.0)
    try:
        parts = tuple(float(part) for part in value)
    except (TypeError, ValueError):
        return fallback
    if len(parts) != 3 or any(part <= 0 for part in parts):
        return fallback
    total = sum(parts)
    if total <= 0:
        return fallback
    normalized = tuple(part / total * 100 for part in parts)
    if min(normalized) < 14:
        return fallback
    return normalized


try:
    strategies = list_strategies()
except (ImportError, ValueError, TypeError) as exc:
    st.error(f"策略加载错误：{exc}")
    st.stop()
if not strategies:
    st.error("未发现可用策略，请检查 strategy 文件夹。")
    st.stop()

def _fmt(value, percentage=False):
    try:
        if pd.isna(value):
            return "N/A"
        return f"{float(value):.2%}" if percentage else f"{float(value):.3f}"
    except (ValueError, TypeError):
        return "N/A"


def _table(frame: pd.DataFrame, *, max_height=320):
    st.dataframe(frame, width="stretch", hide_index=True,
                 height=min(max_height, 38 + 35 * max(1, len(frame))))


# Keep configuration widgets mounted so switching views preserves their values.
with settings:
    # Reset widget values deliberately on strategy switches, not after each run.
    page_heading("研究配置", "选择策略、回测区间和候选 ETF。")
    layout_widths = normalize_layout(st.session_state.get("layout_widths", (20, 54, 26)))
    selected_layout = layout_resizer(layout_widths, key="layout_resizer")
    layout_widths = normalize_layout(selected_layout)
    st.session_state["layout_widths"] = layout_widths
    strategy_panel, editor, market_panel = st.columns(layout_widths, gap="medium")
    strategy_keys = list(strategies)
    with strategy_panel, st.container(border=True):
        st.markdown("#### 策略代码")
        key = st.selectbox(
            "选择策略代码", strategy_keys,
            index=strategy_keys.index("rotation") if "rotation" in strategies else 0,
        )
        strategy_cls = strategies[key]
        st.caption(strategy_cls.name)
        st.caption(strategy_cls.description)
        try:
            source = strategy_source(key)
        except OSError as exc:
            st.error(f"无法读取策略源码：{exc}")
        else:
            st.caption(f"strategy/{key}.py · 只读")
            st.code(source, language="python", line_numbers=True, height=420)

    with editor, st.container(border=True):
        st.markdown("#### 当前配置")
        cfg1, cfg2, cfg3 = st.columns([1, 1, 1])
        with cfg1:
            benchmark = st.selectbox("业绩基准", ["CSI1000", "CSI500", "HS300"],
                                     format_func=lambda b: {"CSI1000": "中证 1000",
                                                           "CSI500": "中证 500", "HS300": "沪深 300"}[b])
        with cfg2:
            universe_mode = st.selectbox("股票池模式", ["static", "dynamic"],
                                         format_func=lambda mode: "静态池" if mode == "static" else "动态池")
        with cfg3:
            frequencies = ["daily", "weekly", "monthly"]
            rebalance = st.selectbox("调仓周期", frequencies,
                                     index=frequencies.index(strategy_cls.default_rebalance),
                                     format_func=lambda f: {"daily": "每日", "weekly": "每周",
                                                           "monthly": "每月"}[f], key=f"frequency_{key}")

        cfg5, cfg6, cfg7, cfg8 = st.columns([1.1, 1.1, 1, 1])
        with cfg5:
            start = st.date_input("回测开始", value=date.today() - timedelta(days=365 * 3),
                                  max_value=date.today(), format="YYYY-MM-DD")
        with cfg6:
            end = st.date_input("回测结束", value=date.today(), max_value=date.today(), format="YYYY-MM-DD")
        with cfg7:
            top_k = st.number_input("最大持仓数量", min_value=1, max_value=1000,
                                    value=int(strategy_cls.default_top_k), step=1, key=f"top_k_{key}")
        with cfg8:
            initial_cash = st.number_input("初始资金（元）", min_value=1000.0,
                                           value=1_000_000.0, step=10_000.0, format="%.0f")

        st.divider()
        st.markdown("#### ETF 候选池")
        pool_category, pool_symbols = st.columns([1, 2])
        categories = pool_category.multiselect("ETF 类别", sorted(instruments["category"].dropna().unique()) if symbols else [],
                                    placeholder="全部类别")
        candidates = instruments.loc[instruments.category.isin(categories), "symbol"].tolist() if categories else symbols
        selected = pool_symbols.multiselect(
            "候选 ETF（留空使用所选类别全部 ETF）", candidates, format_func=symbol_label,
            help="静态池：使用指定候选 ETF；动态池：还会根据回测当日的可用上市信息筛选。任何模式均不应使用未来行情。",
        )
        if categories and not selected:
            selected = candidates
        if not symbols:
            st.info("本地尚无可用 ETF 数据。请配置 .env 中的 Tushare Token，并运行项目的数据下载脚本后刷新。")
        else:
            pool = instruments.loc[instruments["symbol"].isin(selected)] if selected else instruments
            with st.expander(f"候选池明细（{len(pool)} 个 ETF）"):
                st.dataframe(pool, width="stretch", hide_index=True, height=250)


        def parameter_widget(name, spec, strategy_key):
            widget_key = f"param_{strategy_key}_{name}"
            common = dict(label=spec.label or name, key=widget_key, help=spec.description or None)
            if spec.choices:
                options = list(spec.choices)
                return st.selectbox(**common, options=options, index=options.index(spec.default))
            if spec.type == bool:
                return st.checkbox(**common, value=bool(spec.default))
            if spec.type in (int, float):
                number_type = spec.type
                default_step = 1 if number_type == int else 0.01
                numeric = dict(value=number_type(spec.default),
                               step=number_type(spec.step if spec.step is not None else default_step))
                if spec.min_value is not None:
                    numeric["min_value"] = number_type(spec.min_value)
                if spec.max_value is not None:
                    numeric["max_value"] = number_type(spec.max_value)
                return st.number_input(**common, **numeric)
            return st.text_input(**common, value=str(spec.default))


        with st.expander("策略参数与交易成本", expanded=False):
            parameters = {}
            specs = list(strategy_cls.parameters.items())
            for offset in range(0, len(specs), 4):
                cols = st.columns(4)
                for (param_name, spec), col in zip(specs[offset:offset + 4], cols):
                    with col:
                        parameters[param_name] = parameter_widget(param_name, spec, key)
            st.divider()
            cost1, cost2, cost3 = st.columns(3)
            with cost1:
                commission_bps = st.number_input("交易佣金（基点）", min_value=0.0,
                                                 max_value=100.0, value=3.0, step=0.5)
            with cost2:
                min_commission = st.number_input("最低佣金（元/笔）", min_value=0.0,
                                                 value=5.0, step=1.0)
            with cost3:
                slippage_bps = st.number_input("滑点（基点）", min_value=0.0,
                                              max_value=500.0, value=5.0, step=0.5)
            dynamic_min_amount = 0.0
            dynamic_lookback = 20
            if universe_mode == "dynamic":
                st.divider()
                rule1, rule2 = st.columns(2)
                with rule1:
                    dynamic_min_amount = st.number_input(
                        "最低历史日均成交额（元）", min_value=0.0, value=0.0, step=1_000_000.0,
                        help="0 表示不设置流动性门槛。",
                    )
                with rule2:
                    dynamic_lookback = st.number_input(
                        "流动性观察期（交易日）", min_value=1, max_value=252, value=20, step=1,
                    )

        config = None
        try:
            config = BacktestConfig(
                strategy_key=key,
                strategy_params=parameters,
                symbols=selected,
                universe_mode=universe_mode,
                start=start.isoformat(),
                end=end.isoformat(),
                benchmark=benchmark,
                initial_cash=float(initial_cash),
                top_k=int(top_k),
                rebalance=rebalance,
                commission=float(commission_bps) / 10_000,
                min_commission=float(min_commission),
                slippage=float(slippage_bps) / 10_000,
                dynamic_min_amount=float(dynamic_min_amount),
                dynamic_lookback=int(dynamic_lookback),
            )
        except ValueError as exc:
            st.warning(f"请检查研究配置：{exc}")

        st.divider()
        st.metric("候选 ETF", f"{len(selected or symbols):,}")
        st.caption(f"{start:%Y-%m-%d} 至 {end:%Y-%m-%d} · 最多持仓 {top_k} 只")
        if start >= end:
            st.warning("开始日期必须早于结束日期。")
        run_backtest = st.button("运行回测", type="primary", width="stretch",
                                 disabled=not symbols or start >= end or config is None)
        st.caption("数据来源 · 本地 ETF 日线")

    with market_panel, st.container(border=True):
        st.markdown("#### 当前实时行情")
        market_symbols = selected or symbols
        if not market_symbols:
            st.info("暂无可查看的 ETF 行情。")
        else:
            market_symbol = st.selectbox(
                "选择 ETF 查看 K 线", market_symbols,
                format_func=symbol_label, key="settings_market_symbol",
            )
            try:
                market_price = repo.load_prices([market_symbol])
                if market_price.empty:
                    st.info("该 ETF 暂无本地日线数据。")
                else:
                    latest = market_price.iloc[-1]
                    previous = market_price.iloc[-2] if len(market_price) > 1 else None
                    change = None
                    if (previous is not None and pd.notna(previous["close"])
                            and previous["close"] != 0 and pd.notna(latest["close"])):
                        change = latest["close"] / previous["close"] - 1
                    st.metric(
                        "最新收盘价", f"{latest['close']:.3f}",
                        delta=f"{change:+.2%}" if change is not None else None,
                    )
                    plot(candlestick(market_price, market_symbol), interactive=False)
                    st.caption(f"本地 ETF 日线 · 更新至 {latest['date']:%Y-%m-%d}")
            except Exception as exc:
                st.warning(f"无法加载该 ETF 行情：{exc}")

    if run_backtest and settings.open:
        try:
            with st.spinner("计算策略信号并运行 Qlib 回测…"):
                result = BacktestEngine(repo).run(config)
            st.session_state["result"] = result
            st.success("回测完成，请在顶部选择「回测表现」查看结果。")
            st.session_state["run_config"] = config
            try:
                from backtest.store import ResultRepository
                saved = ResultRepository(data_root / "results").save(result)
                st.session_state["result_path"] = str(saved)
            except Exception as save_error:
                st.warning(f"结果已计算，但无法保存本地快照：{save_error}")
                st.session_state.pop("result_path", None)
        except Exception as exc:
            st.error(f"回测未完成：{exc}")
            # Keep the last successful result but make the error explicit.
            if "result" in st.session_state:
                st.caption("看板保留上一次成功回测的结果。")



report_views = (
    (overview, "回测表现"), (risk, "风险与 IC"), (portfolio, "组合持仓"), (trades, "交易明细"),
)
for tab, title in report_views:
    if tab.open:
        with tab:
            if "result" not in st.session_state:
                page_heading(title)
                st.info("请先在「研究配置」运行回测。")
                st.stop()
            result = st.session_state["result"]
            completed = st.session_state["run_config"]
            strategy_name = strategies[completed.strategy_key].name
            page_heading(title, f"{strategy_name} · {completed.start} 至 {completed.end} · "
                                f"{completed.benchmark} · 最多持仓 {completed.top_k} 只")
            if config is not None and config != completed:
                st.info("研究配置已修改。当前显示上一次成功回测。")
            metrics = result.metrics

if overview.open:
    with overview:
        for warning in result.warnings:
            st.warning(warning)
        metric_specs = [
            ("年化收益", "annual_return", True),
            ("夏普比率", "sharpe", False),
            ("最大回撤", "max_drawdown", True),
            ("年化超额", "excess_annual_return", True),
            ("Rank IC", "ic", False),
            ("ICIR", "icir", False),
            ("换手率", "turnover", True),
            ("总收益", "total_return", True),
        ]
        for offset in range(0, len(metric_specs), 4):
            cols = st.columns(4)
            for (label, field, percent), col in zip(metric_specs[offset:offset + 4], cols):
                col.metric(label, _fmt(metrics.get(field), percent))

        chart_l, chart_r = st.columns([1.35, 1], gap="medium")
        with chart_l, st.container(border=True):
            st.markdown("#### 策略净值与基准")
            plot(equity_curve(result.equity))
        with chart_r, st.container(border=True):
            st.markdown("#### ETF 行情")
            chart_symbols = completed.symbols or symbols
            if chart_symbols:
                chart_symbol = st.selectbox("查看标的", chart_symbols,
                                            format_func=symbol_label, key="chart_symbol")
                try:
                    price = repo.load_prices([chart_symbol], completed.start, completed.end)
                    if price.empty:
                        st.info("该区间无行情。")
                    else:
                        plot(candlestick(price, chart_symbol))
                except Exception as exc:
                    st.warning(f"无法加载该标的行情：{exc}")


if risk.open:
    with risk:
        diagnostic_l, diagnostic_r = st.columns(2, gap="medium")
        with diagnostic_l, st.container(border=True):
            st.markdown("#### 回撤分析")
            plot(drawdown_curve(result.equity))
        with diagnostic_r, st.container(border=True):
            st.markdown("#### 因子有效性")
            if result.ic is not None and not result.ic.dropna().empty:
                plot(ic_curve(result.ic))
            else:
                st.caption("该策略或股票池没有足够的有效横截面 IC 观测。")

if portfolio.open:
    with portfolio:
        hold_col, config_col = st.columns([1.2, 1], gap="medium")
        with hold_col, st.container(border=True):
            st.markdown("#### 最近持仓")
            if result.holdings.empty:
                st.caption("没有持仓记录。")
            else:
                plot(holdings_chart(result.holdings))
                latest = result.holdings
                if "date" in latest:
                    latest = latest.loc[latest["date"] == latest["date"].max()]
                _table(latest)
        with config_col, st.container(border=True):
            st.markdown("#### 本次回测配置")
            completed_dict = asdict(completed) if is_dataclass(completed) else vars(completed)
            rows = []
            for field, value in completed_dict.items():
                if field == "strategy_params":
                    rows.extend((param, str(val)) for param, val in value.items())
                elif field == "symbols":
                    rows.append(("symbols", ", ".join(value) if value else "本地全部"))
                else:
                    rows.append((str(field), str(value)))
            _table(pd.DataFrame(rows, columns=["参数", "值"]), max_height=420)
            if "result_path" in st.session_state:
                st.caption(f"本地快照：{st.session_state['result_path']}")
            st.download_button("导出策略配置 JSON", json.dumps(asdict(completed), ensure_ascii=False, indent=2).encode("utf-8"),
                               file_name="backtest_config.json", mime="application/json")
            with st.expander("完整绩效指标"):
                detail_rows = []
                extra_metric_names = {
                    "benchmark_annual_return": "基准年化收益",
                    "volatility": "年化波动率",
                    "information_ratio": "信息比率",
                    "win_rate": "胜率",
                }
                for field, value in metrics.items():
                    if field in extra_metric_names:
                        detail_rows.append((extra_metric_names[field],
                                            _fmt(value, field != "information_ratio")))
                _table(pd.DataFrame(detail_rows, columns=["指标", "值"]))


if trades.open:
    with trades, st.container(border=True):
        st.markdown("#### 成交记录")
        if result.trades.empty:
            st.caption("没有成交记录。")
        else:
            trades = result.trades.sort_values("date", ascending=False) if "date" in result.trades else result.trades
            _table(trades, max_height=440)
            st.download_button("导出成交记录 CSV", trades.to_csv(index=False).encode("utf-8-sig"),
                               file_name="trades.csv", mime="text/csv")
        with st.expander("策略评分与回测原始序列"):
            st.markdown("**最近策略评分**")
            st.dataframe(result.scores.tail(30), width="stretch")
            st.markdown("**净值序列**")
            st.dataframe(result.equity.tail(100), width="stretch")
            st.download_button("导出净值序列 CSV", result.equity.to_csv().encode("utf-8-sig"),
                               file_name="equity.csv", mime="text/csv")

if signals.open:
    with signals:
        page_heading("调仓信号", "按当前研究配置计算目标持仓。")
        signal_1, signal_time, signal_2, signal_3 = st.columns([1, 1, 1.3, 1])
        with signal_1:
            as_of = st.date_input("信号日期", value=date.today(), max_value=date.today(),
                                  format="YYYY-MM-DD", key="signal_as_of")
        with signal_time:
            execution_time = st.time_input("指定调仓时刻（中国时间）", value=time(9, 30), step=60)
        with signal_2:
            realtime = st.checkbox("尝试获取 Tushare 实时行情", value=False, disabled=demo_mode,
                                   help="实时行情取决于 Tushare 接口权限，未成功时会显示错误。")
        with signal_3:
            run_signal = st.button("计算调仓信号", width="stretch",
                                   disabled=not symbols or config is None)

        if run_signal:
            try:
                from trading.service import TradingService
                with st.spinner("计算目标组合…"):
                    frame = TradingService(repo).latest_signal(config, as_of=as_of.isoformat(), realtime=realtime, execution_time=execution_time.strftime("%H:%M"))
                st.session_state["latest_signal"] = frame
                st.session_state["signal_context"] = f"{strategy_cls.name} / {as_of} / {execution_time:%H:%M}"
            except Exception as exc:
                st.error(f"信号计算失败：{exc}")
                st.session_state.pop("latest_signal", None)

        if "latest_signal" in st.session_state:
            st.caption(st.session_state["signal_context"])
            frame = st.session_state["latest_signal"]
            if frame is not None and not frame.empty:
                _table(frame)
                st.download_button("导出调仓信号 CSV", frame.to_csv(index=False).encode("utf-8-sig"),
                                   file_name="signals.csv", mime="text/csv")
            else:
                st.info("该日期无有效调仓信号。")

if live.open:
    with live:
        from dashboard.live import show_market
        show_market(instruments, demo_mode)
