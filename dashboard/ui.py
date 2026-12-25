"""Shared dashboard presentation."""
from html import escape
from pathlib import Path

import streamlit as st


def masthead():
    st.html(Path(__file__).with_name("theme.css"))
    st.html('''
        <div class="etf-masthead">
            <div class="etf-brand"><span>ETF <em>Research</em></span></div>
            <span class="etf-workspace">策略研究终端</span>
        </div>
    ''')


def page_heading(title, description=""):
    subtitle = f"<p>{escape(description)}</p>" if description else ""
    st.html(f'<div class="etf-page-heading"><h1>{escape(title)}</h1>{subtitle}</div>')


def plot(figure, *, interactive=True):
    st.plotly_chart(figure, theme=None, width="stretch", config={
        "displaylogo": False, "scrollZoom": interactive, "displayModeBar": "hover" if interactive else False,
        "modeBarButtonsToRemove": ["lasso2d", "select2d"],
    })
