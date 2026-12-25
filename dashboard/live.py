"""Market-only refresh loop. Network work stays in QuoteService."""
from html import escape

import plotly.graph_objects as go
import streamlit as st

from dashboard.ui import page_heading, plot
from data.classification import DEFAULT_ETFS
from market.quotes import get_quote_service
from ploter.chart import BG, FONT, TEXT


def show_market(instruments, demo):
    page_heading("更多行情", "沪深 ETF · Tushare 新浪行情")
    if demo:
        st.info("演示模式不请求实时行情。")
        return
    if instruments.empty:
        from script.download.download_etf import _catalog_with_seeds
        instruments = _catalog_with_seeds(instruments)
    left, right = st.columns([1, 3])
    category = left.selectbox("行情类别", ["全部", *sorted(instruments.category.dropna().unique())])
    pool = instruments if category == "全部" else instruments.loc[instruments.category == category]
    names = pool.set_index("symbol").name.to_dict()
    selected = right.multiselect("关注标的", list(names), max_selections=80,
                                 format_func=lambda code: f"{code}  {names[code]}",
                                 placeholder="留空展示本类别，最多 80 只，代表产品优先")
    symbols = selected or sorted(names, key=lambda code: code not in DEFAULT_ETFS)[:80]
    if symbols:
        _quotes(tuple(symbols))


@st.fragment(run_every=3)
def _quotes(symbols):
    service = get_quote_service()
    action, status = st.columns([1, 5], vertical_alignment="center")
    force = action.button("刷新报价")
    service.request(symbols, force=force)
    snap = service.snapshot(symbols)
    frame = snap.frame
    captured = f" · 最近抓取 {snap.updated_at:%H:%M:%S}" if snap.updated_at else ""
    refresh_status = "正在刷新" if snap.pending else "约每 20 秒更新"
    status.caption(f"已收到 {len(frame)} / {len(symbols)} 只{captured} · {refresh_status}")
    if snap.error:
        st.warning(f"{snap.error}。已有报价保留上次快照，请核对时间。")
    if frame.empty:
        if not snap.error:
            st.info("正在等待首批行情。")
        return
    pct = frame.change_pct
    cols = st.columns(4)
    amount = frame.amount.sum(min_count=1)
    total = f"{amount / 1e8:,.2f}" if amount == amount else "—"
    for col, label, value in zip(cols, ["上涨", "持平", "下跌", "成交额（亿元）"],
                                 [(pct > 0).sum(), (pct == 0).sum(), (pct < 0).sum(),
                                  total]):
        col.metric(label, value)

    turnover, movers = st.columns(2, gap="medium")
    with turnover, st.container(border=True):
        st.markdown("#### 成交额分布")
        _turnover_map(frame)
    with movers, st.container(border=True):
        st.markdown("#### 涨跌幅排行")
        _movers(frame)

    with st.container(border=True):
        st.markdown("#### ETF 报价")
        labels = {"symbol": "代码", "name": "名称", "close": "最新价", "change_pct": "涨跌幅 (%)",
                  "amount": "成交额（元）", "trade_time": "行情时间", "pre_close": "昨收",
                  "open": "开盘", "high": "最高", "low": "最低", "volume": "成交量（份）",
                  "retrieved_at": "抓取时间"}
        table = frame.sort_values("change_pct", ascending=False)[list(labels)].rename(columns=labels)
        st.dataframe(table, hide_index=True, height=365, column_config={
            "名称": st.column_config.TextColumn(width="medium"),
            "涨跌幅 (%)": st.column_config.NumberColumn(format="%+.2f"),
            "最新价": st.column_config.NumberColumn(format="%.3f"),
            "成交额（元）": st.column_config.NumberColumn(format="localized"),
            "行情时间": st.column_config.TextColumn(width="medium"),
        })


def _turnover_map(frame):
    top = frame.loc[frame.amount.gt(0)].nlargest(8, "amount")
    if top.empty:
        st.caption("当前范围内暂无有效成交额。")
        return
    st.caption(f"当前范围内成交额前 {len(top)} · 面积按成交额计算")
    figure = go.Figure(go.Treemap(
        labels=top.symbol, parents=[""] * len(top), values=top.amount / 1e8,
        customdata=top.name,
        texttemplate="<b>%{label}</b><br>%{value:,.2f} 亿元",
        hovertemplate="%{customdata}<br>%{label}<br>成交额 %{value:,.2f} 亿元<extra></extra>",
        marker=dict(colors=["#2D5ABC", "#3154A1", "#294786", "#263F73",
                            "#283D62", "#253957", "#29384E", "#27354B"][:len(top)],
                    line=dict(color=BG, width=2), cornerradius=7),
        tiling=dict(pad=3), textfont=dict(family=FONT, color=TEXT),
        pathbar=dict(visible=False),
    ))
    figure.update_layout(height=248, paper_bgcolor=BG, margin=dict(l=0, r=0, t=0, b=0),
                         uniformtext=dict(minsize=10, mode="hide"))
    plot(figure, interactive=False)


def _movers(frame):
    pct = frame.change_pct
    leaders = frame.loc[pct.gt(0)].nlargest(3, "change_pct")
    laggards = frame.loc[pct.lt(0)].nsmallest(3, "change_pct")
    rows = [*leaders.itertuples(), *laggards.itertuples()]
    if not rows:
        st.caption("当前范围内暂无上涨或下跌报价。")
        return
    st.caption("涨幅、跌幅各取前三 · 横条按涨跌幅绝对值缩放")
    scale = max(abs(row.change_pct) for row in rows)
    html = []
    for row in rows:
        name = escape(str(row.name))
        code = escape(str(row.symbol))
        tone = "etf-rise" if row.change_pct > 0 else "etf-fall"
        width = abs(row.change_pct) / scale * 100
        html.append(f"""
          <div>
            <div class="etf-mover-head">
              <span class="etf-mover-name" title="{name}">{name}<span class="etf-mono etf-mover-code">{code}</span></span>
              <span class="etf-mono {tone}">{row.change_pct:+.2f}%</span>
            </div>
            <div class="etf-mover-track" aria-hidden="true"><span class="{tone}" style="width:{width:.2f}%"></span></div>
          </div>
        """)
    st.html('<div class="etf-movers">' + "".join(html) + "</div>")
