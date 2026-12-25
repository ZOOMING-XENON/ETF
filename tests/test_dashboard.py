"""Dashboard entrypoint is importable and renders without downloaded data."""
from pathlib import Path

import pytest

APP = str(Path(__file__).resolve().parents[1] / "dashboard" / "app.py")


def test_dashboard_empty_state(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("ETF_DATA_DIR", str(tmp_path / "empty"))
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    assert app.selectbox


def test_navigation_preserves_config(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("ETF_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.selectbox[1].set_value("HS300").run()
    for view in ("调仓信号", "回测表现", "研究配置"):
        app.session_state["view"] = view
        app.run()
        assert not app.exception
        assert app.selectbox[1].value == "HS300"
    assert len(app.tabs) == 7
