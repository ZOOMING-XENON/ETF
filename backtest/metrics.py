"""Numerically explicit performance and cross-sectional statistics."""
import numpy as np
import pandas as pd


def rank_ic(scores: pd.DataFrame, adjusted_close: pd.DataFrame) -> pd.Series:
    """Score at close t vs next exchange session close-to-close return, Spearman.
    A date needs at least 3 independent observations and nonconstant ranks.
    """
    forward = adjusted_close.shift(-1) / adjusted_close - 1
    scores, forward = scores.align(forward, join="inner", axis=None)
    values = {}
    for date, score in scores.iterrows():
        pair = pd.concat([score.rename("s"), forward.loc[date].rename("r")], axis=1)
        pair = pair.replace([np.inf, -np.inf], np.nan).dropna()
        if len(pair) >= 3 and pair["s"].nunique() > 1 and pair["r"].nunique() > 1:
            values[date] = pair["s"].rank().corr(pair["r"].rank())
        else:
            values[date] = np.nan
    return pd.Series(values, name="rank_ic", dtype=float).sort_index()


def _ratio(mean: float, std: float) -> float:
    return float(mean / std) if np.isfinite(std) and std > 1e-12 else float("nan")


def _annual(nav: pd.Series) -> float:
    return float(nav.iloc[-1] ** (252 / len(nav)) - 1) if len(nav) and nav.iloc[-1] > 0 else float("nan")


def calculate_metrics(equity: pd.DataFrame, report: pd.DataFrame, ic: pd.Series) -> dict[str, float]:
    """NAV is relative to starting capital before first execution. Sharpe uses rf=0."""
    returns = equity["strategy"].pct_change()
    returns.iloc[0] = equity["strategy"].iloc[0] - 1
    benchmark_returns = equity["benchmark"].pct_change()
    benchmark_returns.iloc[0] = equity["benchmark"].iloc[0] - 1
    active = returns - benchmark_returns
    annual = _annual(equity["strategy"])
    benchmark_annual = _annual(equity["benchmark"])
    return {
        "total_return": float(equity["strategy"].iloc[-1] - 1),
        "annual_return": annual,
        "benchmark_annual_return": benchmark_annual,
        "excess_annual_return": annual - benchmark_annual,
        "sharpe": _ratio(returns.mean(), returns.std()) * np.sqrt(252),
        "volatility": float(returns.std() * np.sqrt(252)),
        "max_drawdown": float(equity["drawdown"].min()),
        "information_ratio": _ratio(active.mean(), active.std()) * np.sqrt(252),
        "ic": float(ic.mean()),
        "icir": _ratio(ic.mean(), ic.std()),
        "ic_count": int(ic.notna().sum()),
        "win_rate": float((returns > 0).mean()),
        "turnover": float(report["turnover"].mean()) if "turnover" in report else float("nan"),
    }
