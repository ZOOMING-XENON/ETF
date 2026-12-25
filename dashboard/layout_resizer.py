"""Small local component for choosing the three-column dashboard proportions."""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components


_resizer = components.declare_component(
    "etf_layout_resizer",
    path=str(Path(__file__).with_name("layout_resizer")),
)


def layout_resizer(value: tuple[float, float, float], *, key: str) -> list[float]:
    """Return the proportions selected in the draggable layout bar."""
    result = _resizer(value=list(value), default=list(value), key=key)
    if not isinstance(result, (list, tuple)) or len(result) != 3:
        return list(value)
    try:
        return [float(part) for part in result]
    except (TypeError, ValueError):
        return list(value)
