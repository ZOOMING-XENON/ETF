"""Discover built-in and user-authored strategy modules in the local package."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re

from .base import BaseStrategy, Parameter


_INTERNAL_MODULES = {"base", "context", "operators", "registry"}


def _validate_strategy(cls: type[BaseStrategy]) -> None:
    if not isinstance(cls.key, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", cls.key):
        raise ValueError(f"Invalid strategy key in {cls.__name__}: {cls.key!r}")
    if not cls.name or not isinstance(cls.name, str):
        raise ValueError(f"Strategy {cls.__name__} must define a nonempty name")
    if cls.default_rebalance not in {"daily", "weekly", "monthly"}:
        raise ValueError(f"Unsupported rebalance frequency in {cls.__name__}")
    if not isinstance(cls.default_top_k, int) or cls.default_top_k < 1:
        raise ValueError(f"Invalid default_top_k in {cls.__name__}")
    if any(not isinstance(spec, Parameter) for spec in cls.parameters.values()):
        raise TypeError(f"Strategy {cls.__name__} parameters must be Parameter definitions")


def list_strategies() -> dict[str, type[BaseStrategy]]:
    """Return strategy classes, discovering concrete subclasses in local modules.

    Add a Python file to ``strategy/`` containing a concrete BaseStrategy class
    and a unique key. Only trusted local files are imported; Python code is
    executable. Restart the dashboard after editing an already loaded module.
    """
    package = importlib.import_module(__package__)
    importlib.invalidate_caches()
    classes: dict[str, type[BaseStrategy]] = {}
    for module_info in pkgutil.iter_modules(package.__path__):
        if module_info.name.startswith("_") or module_info.name in _INTERNAL_MODULES:
            continue
        full_name = f"{package.__name__}.{module_info.name}"
        try:
            module = importlib.import_module(full_name)
        except Exception as exc:
            raise ImportError(f"Could not load strategy module {full_name}: {exc}") from exc

        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls is BaseStrategy or cls.__module__ != full_name:
                continue
            if not issubclass(cls, BaseStrategy) or inspect.isabstract(cls):
                continue
            _validate_strategy(cls)
            if cls.key in classes:
                raise ValueError(f"Duplicate strategy key: {cls.key}")
            classes[cls.key] = cls
    return dict(sorted(classes.items()))


def get_strategy(key: str) -> type[BaseStrategy]:
    strategies = list_strategies()
    if key not in strategies:
        raise KeyError(f"Unknown strategy: {key!r}; available: {list(strategies)}")
    return strategies[key]

