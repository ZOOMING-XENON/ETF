"""Tushare-facing infrastructure; a shared rate limiter and isolated worker clients."""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from .repository import DEFAULT_ETFS, normalize_prices, normalize_symbol


logger = logging.getLogger(__name__)
CHINA_TZ = timezone(timedelta(hours=8))


class TushareError(RuntimeError):
    """Tushare configuration, permissions, or response failure."""


class RateLimiter:
    """Spread API request starts over time, even with concurrent workers."""

    def __init__(self, requests_per_minute: int) -> None:
        if requests_per_minute < 1:
            raise ValueError("requests_per_minute must be positive")
        self._interval = 60.0 / requests_per_minute
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            remaining = self._last + self._interval - now
            if remaining > 0:
                time.sleep(remaining)
            self._last = time.monotonic()


def _date_text(value) -> str:
    return pd.Timestamp(value).strftime("%Y%m%d")


def _parse_trade_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.astype(str), format="%Y%m%d", errors="raise")


class TushareClient:
    """A reusable adapter. Tokens never belong in URLs, source files, or logs."""

    def __init__(self, token: str, requests_per_minute: int = 60, retries: int = 3) -> None:
        if not token or token.strip().lower() in {"your_token_here", "your_tushare_token", "change_me"}:
            raise TushareError("Set TUSHARE_TOKEN in .env first (copy .env_example).")
        if retries < 1:
            raise ValueError("retries must be positive")
        self._token = token.strip()
        self._rate_limiter = RateLimiter(requests_per_minute)
        self._retries = retries
        self._local = threading.local()

    @classmethod
    def from_env(cls, *, requests_per_minute: int | None = None, retries: int = 3) -> TushareClient:
        from dotenv import load_dotenv

        load_dotenv()
        rate = requests_per_minute if requests_per_minute is not None else int(os.getenv("TUSHARE_REQUESTS_PER_MINUTE", "60"))
        return cls(os.getenv("TUSHARE_TOKEN", ""), rate, retries)

    def _api(self):
        if not hasattr(self._local, "api"):
            import tushare as ts

            self._local.api = ts.pro_api(self._token)
        return self._local.api

    def _call(self, endpoint: str, **kwargs) -> pd.DataFrame:
        for attempt in range(self._retries):
            self._rate_limiter.wait()
            try:
                result = getattr(self._api(), endpoint)(**kwargs)
                if not isinstance(result, pd.DataFrame):
                    raise TushareError(f"{endpoint} did not return a DataFrame")
                return result
            except Exception as exc:
                message = str(exc).replace(self._token, "[REDACTED]")
                # Do not hammer an API if the provider already rejected credentials or rights.
                permission_denied = any(p in message.lower() for p in ("权限", "积分不足", "token无效", "token不正确", "permission", "invalid token"))
                if permission_denied or attempt + 1 == self._retries:
                    raise TushareError(f"{endpoint}: {message}") from None
                time.sleep(min(2 ** attempt, 8))
        raise AssertionError("unreachable")

    @staticmethod
    def _normalize_daily(raw: pd.DataFrame) -> pd.DataFrame:
        if raw.empty:
            return normalize_prices(pd.DataFrame())
        daily = raw.rename(columns={"ts_code": "symbol", "trade_date": "date", "vol": "volume"}).copy()
        daily["date"] = _parse_trade_date(daily["date"])
        daily["volume"] = pd.to_numeric(daily["volume"], errors="coerce") * 100  # hands -> shares
        daily["amount"] = pd.to_numeric(daily["amount"], errors="coerce") * 1_000  # thousand yuan -> yuan
        return normalize_prices(daily)

    def etf_history(self, symbol: str, start, end, *, adjust: bool = True) -> pd.DataFrame:
        code = normalize_symbol(symbol)
        params = {"ts_code": code, "start_date": _date_text(start), "end_date": _date_text(end)}
        bars = self._normalize_daily(self._call("fund_daily", **params))
        if adjust and not bars.empty:
            try:
                factors = self._call("fund_adj", **params)
                if not factors.empty:
                    factors = factors.rename(columns={"trade_date": "date"})
                    factors["date"] = _parse_trade_date(factors["date"])
                    bars = bars.drop(columns="adj_factor").merge(
                        factors[["date", "adj_factor"]].drop_duplicates("date"), on="date", how="left"
                    )
                else:
                    logger.warning("No adjustment factors for %s; raw prices retained", code)
            except (TushareError, ValueError, KeyError) as exc:
                logger.warning("Adjustment factors unavailable for %s: %s", code, exc)
        return normalize_prices(bars)

    def benchmark_history(self, symbol: str, start, end) -> pd.DataFrame:
        return self._normalize_daily(self._call(
            "index_daily", ts_code=normalize_symbol(symbol), start_date=_date_text(start), end_date=_date_text(end)
        ))

    def etf_metadata(self, *, require_full: bool = False) -> pd.DataFrame:
        """Fetch official ETF/index metadata, including dates/status from fund_basic.

        etf_basic is authoritative for ETF identity. The older fund-name fallback
        is explicitly labeled and cannot silently substitute for full-universe requests.
        """
        from .classification import classify_metadata

        etf = pd.DataFrame()
        fund = pd.DataFrame()
        try:
            etf = self._call(
                "etf_basic",
                fields="ts_code,csname,cname,extname,index_code,index_name,list_date,list_status,etf_type,etflof",
            )
            if not etf.empty:
                etf = etf.loc[etf["ts_code"].str.fullmatch(r"[0-9]{6}[.](SH|SZ|BJ)", na=False)]
            if not etf.empty and "etflof" in etf:
                etf = etf.loc[~etf["etflof"].astype("string").str.upper().eq("LOF").fillna(False)]
        except TushareError as exc:
            logger.warning("etf_basic unavailable: %s", exc)
        if require_full and etf.empty:
            raise TushareError("Official ETF catalog unavailable. --all-etfs requires successful etf_basic access.")
        try:
            fund = self._call(
                "fund_basic", market="E", fields="ts_code,name,list_date,delist_date,status,fund_type,invest_type,type",
            )
        except TushareError as exc:
            logger.warning("fund_basic unavailable: %s", exc)
        if not fund.empty:
            fund = fund.loc[fund["ts_code"].str.fullmatch(r"[0-9]{6}[.](SH|SZ|BJ)", na=False)]
            fund = fund.rename(columns={"ts_code": "symbol", "type": "fund_style"}).drop_duplicates("symbol")
        if not etf.empty:
            out = etf.rename(columns={
                "ts_code": "symbol", "csname": "name", "cname": "full_name", "extname": "exchange_name",
                "list_status": "status",
            }).drop_duplicates("symbol")
            out["metadata_source"] = "etf_basic"
            if not fund.empty:
                # Enrich only existing official ETF codes; don't turn LOFs into ETFs via the join.
                overlap = [c for c in ("name", "list_date", "status") if c in fund and c in out]
                extra = fund.drop(columns=[c for c in fund if c not in {"symbol", "name", "list_date", "delist_date", "status", "fund_type", "invest_type", "fund_style"}])
                out = out.merge(extra, on="symbol", how="left", suffixes=("", "_fund"))
                for col in overlap:
                    out[col] = out[col].fillna(out.pop(col + "_fund"))
            if "name" not in out:
                out["name"] = out.get("full_name", out["symbol"])
            out["name"] = out["name"].fillna(out["symbol"])
            return classify_metadata(out)
        if not fund.empty:
            names = fund["name"].astype("string")
            out = fund.loc[names.str.contains("ETF", case=False, na=False) & ~names.str.contains("联接|LOF", case=False, na=False)].copy()
            if not out.empty:
                logger.warning("ETF identification based on fund name; list may not be complete")
                out["metadata_source"] = "fund_basic_name_fallback"
                return classify_metadata(out)
        logger.warning("Using curated default pool; listing dates unavailable")
        return classify_metadata(pd.DataFrame({
            "symbol": list(DEFAULT_ETFS), "name": list(DEFAULT_ETFS.values()), "metadata_source": "curated",
        }))

    def realtime_quotes(self, symbols) -> pd.DataFrame:
        """Fetch live ETF daily bars via independently permissioned rt_etf_k.

        No fallback is automatic. `source` and `retrieved_at` identify the result;
        `trade_time` is included if supplied by the provider. Units are shares/yuan.
        """
        if isinstance(symbols, str):
            symbols = [symbols]
        frames = []
        for code in dict.fromkeys(normalize_symbol(s) for s in symbols):
            frame = self._call("rt_etf_k", ts_code=code,
                               fields="ts_code,name,open,high,low,close,vol,amount,pre_close,trade_time")
            if frame.empty or "ts_code" not in frame.columns or code not in set(frame["ts_code"]):
                raise TushareError(f"No real-time ETF quote returned for {code}")
            frame = frame.loc[frame["ts_code"] == code].copy()
            retrieved = datetime.now(CHINA_TZ)
            frame["source"] = "tushare_rt_etf_k"
            frame["retrieved_at"] = retrieved.isoformat()
            # Prefer the provider's actual quote date when present. For time-only or
            # absent timestamps, disclose that the date is inferred from retrieval.
            raw_time = frame.get("trade_time", pd.Series(None, index=frame.index, dtype="object")).astype("string")
            has_date = raw_time.str.contains(r"^\d{4}[-/]?\d{2}[-/]?\d{2}", regex=True, na=False)
            quoted = pd.to_datetime(raw_time.where(has_date), errors="coerce")
            quote_date = quoted.dt.normalize()
            frame["quote_date_inferred"] = quote_date.isna()
            frame["date"] = quote_date.fillna(pd.Timestamp(retrieved.date()))
            frames.append(frame.rename(columns={"ts_code": "symbol", "vol": "volume"}))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
