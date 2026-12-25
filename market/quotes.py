"""Non-blocking, bounded real-time market snapshots.

A single process-local I/O worker fetches batched Tushare quotes. Requests
are coalesced, cache reads are thread-safe, and the service never touches
Streamlit state, Parquet historical files, or Qlib's global provider.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Callable, Iterable

import numpy as np
import pandas as pd

from data.repository import normalize_symbol
from data.tushare_client import CHINA_TZ, TushareClient, TushareError

QUOTE_COLUMNS = [
    "symbol", "name", "date", "close", "pre_close", "change_pct", "open",
    "high", "low", "volume", "amount", "source", "retrieved_at",
    "trade_time", "quote_date_inferred",
]


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=QUOTE_COLUMNS)


def _symbols(symbols: Iterable[str]) -> tuple[str, ...]:
    if isinstance(symbols, str):
        symbols = [symbols]
    return tuple(sorted(set(map(normalize_symbol, symbols))))


def _patterns(symbols: Iterable[str]) -> tuple[str, ...]:
    """One wildcard request per exchange/code prefix, not one call per ETF."""
    result = set()
    for symbol in symbols:
        code, exchange = symbol.split(".")
        prefix = "5" if exchange == "SH" and code.startswith("5") else code[:2]
        result.add(f"{prefix}*.{exchange}")
    return tuple(sorted(result))


class _RealtimeClient(TushareClient):
    """Use a short HTTP timeout so a failing quote service cannot hang shutdown."""
    def _api(self):
        if not hasattr(self._local, "api"):
            import tushare as ts
            self._local.api = ts.pro_api(self._token, timeout=8)
        return self._local.api

    def wildcard_quotes(self, pattern: str) -> pd.DataFrame:
        # Official ETF日线RT supports 5*.SH, 15*.SZ and equivalent prefixes.
        raw = self._call(
            "rt_etf_k", ts_code=pattern,
            fields="ts_code,name,pre_close,open,high,low,close,vol,amount,trade_time",
        )
        if raw.empty or "ts_code" not in raw:
            raise TushareError(f"rt_etf_k: {pattern} 未返回实时报价")
        return raw


def normalize_live_quotes(raw: pd.DataFrame, retrieved_at: datetime) -> pd.DataFrame:
    """Standardize RT data without confusing shares/yuan with historical units."""
    if raw.empty:
        return _empty()
    frame = raw.rename(columns={"ts_code": "symbol", "vol": "volume"}).copy()
    if "symbol" not in frame or "close" not in frame:
        raise TushareError("rt_etf_k 返回数据缺少行情字段")
    frame["symbol"] = frame["symbol"].astype(str).str.upper()
    frame = frame.loc[frame["symbol"].str.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", na=False)].copy()
    for column in ["close", "pre_close", "open", "high", "low", "volume", "amount"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce") if column in frame else np.nan
    valid = frame["pre_close"].gt(0) & frame["close"].gt(0)
    frame["change_pct"] = ((frame["close"] / frame["pre_close"] - 1) * 100).where(valid)
    if "name" not in frame:
        frame["name"] = frame["symbol"]
    if "trade_time" not in frame:
        frame["trade_time"] = pd.NA
    time_text = frame["trade_time"].astype("string")
    has_date = time_text.str.contains(r"^\d{4}[-/]?\d{2}[-/]?\d{2}", regex=True, na=False)
    parsed = pd.to_datetime(time_text.where(has_date), format="mixed", errors="coerce")
    # Date-only inference is explicitly indicated; the timestamp is never invented.
    frame["quote_date_inferred"] = parsed.isna()
    frame["date"] = pd.to_datetime(parsed.dt.date).fillna(pd.Timestamp(retrieved_at.date()))
    frame["retrieved_at"] = retrieved_at.isoformat()
    frame["source"] = "tushare_rt_etf_k"
    return frame[QUOTE_COLUMNS].drop_duplicates("symbol", keep="last").reset_index(drop=True)


def fetch_market_quotes(symbols: tuple[str, ...]) -> pd.DataFrame:
    """Batch market request; retain all returned wildcard rows for navigation cache."""
    from dotenv import load_dotenv
    load_dotenv()
    rate = int(os.getenv("TUSHARE_RT_REQUESTS_PER_MINUTE", "12"))
    client = _RealtimeClient.from_env(requests_per_minute=rate, retries=1)
    result = []
    for pattern in _patterns(symbols):
        result.append(normalize_live_quotes(client.wildcard_quotes(pattern), datetime.now(CHINA_TZ)))
    if not result:
        return _empty()
    return pd.concat(result, ignore_index=True).drop_duplicates("symbol", keep="last")


def fetch_sina_quotes(symbols: tuple[str, ...]) -> pd.DataFrame:
    """Tushare SDK snapshot with exchange date and time."""
    from dotenv import load_dotenv
    import tushare as ts

    load_dotenv()
    if not symbols or len(symbols) > 80:
        raise ValueError("单次请选择 1 至 80 只 ETF")
    try:
        raw = ts.realtime_quote(ts_code=",".join(symbols), src="sina")
    except Exception:
        raise TushareError("Tushare 新浪行情请求失败，请检查网络和 Token") from None
    if raw is None or raw.empty:
        raise TushareError("新浪行情暂无报价")
    raw = raw.rename(columns=str.lower).rename(columns={"price": "close"})
    raw["trade_time"] = raw["date"].astype(str) + " " + raw["time"].astype(str)
    quotes = normalize_live_quotes(raw, datetime.now(CHINA_TZ))
    quotes["source"] = "Tushare · 新浪"
    return quotes


@dataclass(frozen=True)
class QuoteSnapshot:
    frame: pd.DataFrame
    pending: bool = False
    error: str | None = None
    updated_at: datetime | None = None


class QuoteService:
    """Thread-safe latest-snapshot cache with exactly one bounded worker.

    No scheduled loop: the active market view requests updates. Inactive pages
    cannot generate new API requests; a single in-flight request may complete.
    No historical data write or Qlib calls are permitted in the worker.
    """
    def __init__(
        self, fetcher: Callable[[tuple[str, ...]], pd.DataFrame] = fetch_market_quotes,
        *, ttl_seconds: float = 20, min_interval_seconds: float = 10,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds < 0 or min_interval_seconds < 0:
            raise ValueError("cache and refresh interval must be nonnegative")
        self._fetcher = fetcher
        self._clock = clock
        self._ttl = ttl_seconds
        self._min_interval = min_interval_seconds
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="etf-realtime")
        self._lock = threading.Lock()
        self._cache = _empty()
        self._pending = False
        self._error: str | None = None
        self._updated_at: datetime | None = None
        self._last_success = float("-inf")
        self._last_attempt = float("-inf")
        self._symbol_success: dict[str, float] = {}
        self._closed = False

    def request(self, symbols: Iterable[str], *, force: bool = False) -> bool:
        """Return immediately; True if the worker accepted a new request.

        A manual force refresh bypasses TTL, not the minimum interval. An
        active request is never duplicated or queued behind another request.
        """
        selected = _symbols(symbols)
        if not selected:
            return False
        with self._lock:
            now = self._clock()
            if self._closed or self._pending or now - self._last_attempt < self._min_interval:
                return False
            if (not force and self._error is None and
                    all(now - self._symbol_success.get(pattern, float("-inf")) < self._ttl
                        for pattern in selected)):
                return False
            self._pending = True
            self._last_attempt = now
            self._executor.submit(self._fetch, selected)
            return True

    def _fetch(self, selected: tuple[str, ...]) -> None:
        try:
            frame = self._fetcher(selected)
            if not isinstance(frame, pd.DataFrame) or frame.empty or "symbol" not in frame:
                raise TushareError("实时接口没有返回有效行情")
            frame = frame.copy()
            with self._lock:
                # Preserve successfully fetched other markets; replace rows only
                # when a new quote for that symbol exists.
                combined = frame if self._cache.empty else pd.concat([self._cache, frame], ignore_index=True)
                self._cache = combined.drop_duplicates("symbol", keep="last").reset_index(drop=True)
                self._last_success = self._clock()
                self._updated_at = datetime.now(CHINA_TZ)
                self._symbol_success.update({symbol: self._last_success for symbol in frame["symbol"]})
                self._error = None
        except Exception as exc:
            # TushareClient already redacts the token. Do not retain re-raise tracebacks.
            with self._lock:
                self._error = str(exc)
        finally:
            with self._lock:
                self._pending = False

    def snapshot(self, symbols: Iterable[str]) -> QuoteSnapshot:
        """A cache-only operation; no Tushare calls or disk access."""
        selected = _symbols(symbols)
        with self._lock:
            frame = self._cache.loc[self._cache["symbol"].isin(selected)].copy(deep=True)
            return QuoteSnapshot(frame, self._pending, self._error, self._updated_at)

    def close(self, *, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=True)


@lru_cache(maxsize=1)
def get_quote_service() -> QuoteService:
    """Shared by reruns/sessions in one local dashboard server."""
    return QuoteService(fetch_sina_quotes)
