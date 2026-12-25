"""Professional Plotly figures for ETF research and diagnostics.

Every function accepts ordinary pandas objects and returns a Plotly Figure.
No dashboard or data-provider dependencies are required.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

BG = "#121317"
GRID = "#292B32"
TEXT = "#F2F1ED"
MUTED = "#A5A6AD"
ACCENT = "#D8FF54"
BASELINE = "#82AEFF"
GOLD = "#DEB488"
UP = "#FF848D"  # A-share convention: red up, green down
DOWN = "#55C9AA"
FONT = "Manrope, Microsoft YaHei, PingFang SC, sans-serif"


def _layout(fig: go.Figure, *, height: int = 340) -> go.Figure:
    """Shared terminal aesthetic, legible ticks, and unobtrusive crosshairs."""
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=BG,
        plot_bgcolor=BG,
        font=dict(family=FONT, size=12, color=TEXT),
        margin=dict(l=54, r=24, t=38, b=35),
        height=height,
        hoverlabel=dict(bgcolor="#22242A", font_color=TEXT),
        hovermode="x unified",
        legend=dict(orientation="h", x=0, y=1.08, yanchor="bottom", font=dict(size=11)),
        dragmode="pan",
    )
    fig.update_xaxes(
        showgrid=True, gridcolor=GRID, zeroline=False, showline=True,
        linecolor=GRID, tickfont=dict(color=MUTED), showspikes=True,
        spikecolor=MUTED, spikemode="across", spikesnap="cursor", spikethickness=1,
    )
    fig.update_yaxes(
        gridcolor=GRID, zeroline=False, showline=True, linecolor=GRID,
        tickfont=dict(color=MUTED),
    )
    return fig


def _dated(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    if "date" in result.columns:
        result = result.set_index("date")
    result.index = pd.to_datetime(result.index)
    return result.sort_index()


def candlestick(prices: pd.DataFrame, symbol: str = "") -> go.Figure:
    """OHLC candles and synchronized volume; input should be for one symbol."""
    if symbol and "symbol" in prices.columns:
        prices = prices.loc[prices["symbol"] == symbol]
    data = _dated(prices)
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.77, 0.23],
        vertical_spacing=0.04,
    )
    if not data.empty:
        fig.add_trace(go.Candlestick(
            x=data.index, open=data["open"], high=data["high"], low=data["low"],
            close=data["close"], increasing=dict(line=dict(color=UP), fillcolor=UP),
            decreasing=dict(line=dict(color=DOWN), fillcolor=DOWN), name=symbol or "价格",
        ), row=1, col=1)
        if "volume" in data:
            colors = [UP if a >= b else DOWN for a, b in zip(data["close"], data["open"])]
            fig.add_trace(go.Bar(x=data.index, y=data["volume"], marker_color=colors,
                                 name="成交量", opacity=.85), row=2, col=1)
    _layout(fig, height=440)
    # Remove the default large Plotly range slider; the toolbar offers navigation.
    fig.update_xaxes(rangeslider_visible=False, rangebreaks=[dict(bounds=["sat", "mon"])])
    fig.update_yaxes(title_text="价格", row=1, col=1)
    fig.update_yaxes(title_text="成交量", row=2, col=1)
    fig.update_layout(showlegend=False)
    if not data.empty:
        # Focus the latest ~100 bars without dropping the earlier history.
        fig.update_xaxes(
            range=[data.index[max(0, len(data) - 100)], data.index[-1] + pd.Timedelta(days=1)],
            row=2, col=1,
        )
    return fig


def equity_curve(equity: pd.DataFrame) -> go.Figure:
    """Strategy and benchmark wealth indexes, with geometric relative wealth."""
    data = _dated(equity)
    fig = go.Figure()
    for col, label, color, dash in [
        ("strategy", "策略净值", ACCENT, "solid"),
        ("benchmark", "基准净值", BASELINE, "solid"),
        ("excess", "相对/超额净值", GOLD, "dot"),
    ]:
        if col in data:
            fig.add_trace(go.Scatter(
                x=data.index, y=data[col], name=label, mode="lines",
                line=dict(color=color, width=2 if col == "strategy" else 1.6, dash=dash),
                hovertemplate="%{y:.4f}<extra>%{fullData.name}</extra>",
            ))
    _layout(fig, height=440)
    fig.update_yaxes(title_text="净值")
    fig.add_hline(y=1, line=dict(color=GRID, dash="dot"))
    return fig


def drawdown_curve(equity: pd.DataFrame) -> go.Figure:
    data = _dated(equity)
    dd = data.get("drawdown")
    if dd is None and "strategy" in data:
        dd = data["strategy"] / data["strategy"].cummax() - 1
    fig = go.Figure()
    if dd is not None:
        fig.add_trace(go.Scatter(
            x=data.index, y=dd, mode="lines", name="回撤", line=dict(color=UP, width=1.5),
            fill="tozeroy", fillcolor="rgba(255,132,141,0.16)",
            hovertemplate="%{y:.2%}<extra></extra>",
        ))
    _layout(fig, height=240)
    fig.update_yaxes(tickformat=".1%", title_text="回撤")
    fig.update_layout(showlegend=False)
    return fig


def ic_curve(ic: pd.Series, window: int = 20) -> go.Figure:
    """Display raw Rank IC observations and a rolling mean, excluding missing ICs."""
    data = ic.dropna().copy()
    data.index = pd.to_datetime(data.index)
    data = data.sort_index()
    fig = go.Figure()
    if not data.empty:
        fig.add_trace(go.Bar(
            x=data.index, y=data, name="Rank IC",
            marker_color=[ACCENT if value >= 0 else UP for value in data], opacity=.65,
            hovertemplate="%{y:.4f}<extra>Rank IC</extra>",
        ))
        fig.add_trace(go.Scatter(
            x=data.index, y=data.rolling(window, min_periods=window).mean(),
            name=f"滚动均值 ({window}期)", line=dict(color=GOLD, width=2),
            hovertemplate="%{y:.4f}<extra>滚动均值</extra>",
        ))
    _layout(fig, height=240)
    fig.add_hline(y=0, line=dict(color=MUTED, width=1))
    fig.update_yaxes(range=[-1.05, 1.05], title_text="Rank IC")
    return fig


def holdings_chart(holdings: pd.DataFrame) -> go.Figure:
    """Latest target/actual weights as horizontal bars."""
    fig = go.Figure()
    if not holdings.empty and {"symbol", "weight"}.issubset(holdings.columns):
        frame = holdings.copy()
        if "date" in frame:
            frame = frame.loc[frame["date"] == frame["date"].max()]
        frame = frame.sort_values("weight")
        fig.add_trace(go.Bar(
            x=frame["weight"], y=frame["symbol"], orientation="h",
            marker_color=BASELINE, hovertemplate="%{y}: %{x:.2%}<extra></extra>",
        ))
    _layout(fig, height=260)
    fig.update_xaxes(tickformat=".0%", title_text="组合权重", hoverformat=".2%")
    fig.update_layout(showlegend=False, margin=dict(l=90, r=20, t=12, b=30))
    return fig
