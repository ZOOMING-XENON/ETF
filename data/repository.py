"""Local, normalized Parquet market data. No external network calls here."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

import pandas as pd

from .classification import DEFAULT_ETFS, classify_metadata


BENCHMARKS: dict[str, str] = {
    "CSI1000": "000852.SH",
    "CSI500": "000905.SH",
    "HS300": "000300.SH",
}

PRICE_COLUMNS = ["date", "symbol", "open", "high", "low", "close", "volume", "amount", "adj_factor"]
METADATA_COLUMNS = [
    "symbol", "name", "list_date", "delist_date", "status", "category", "category_source",
    "index_code", "index_name", "etf_type", "fund_type", "invest_type", "fund_style",
    "full_name", "exchange_name", "etflof", "metadata_source",
]


class DataNotAvailableError(FileNotFoundError):
    """Required local history has not been downloaded."""


def normalize_symbol(symbol: str) -> str:
    symbol = str(symbol).strip().upper()
    # Prevent accidental path traversal through a user-entered symbol.
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ|CSI)", symbol):
        raise ValueError(f"Invalid exchange-qualified symbol: {symbol!r}")
    return symbol


def metadata_date(values: pd.Series) -> pd.Series:
    """Accept YYYYMMDD strings/numbers and ISO dates without interpreting ints as nanoseconds."""
    tokens = values.astype("string").str.replace(r"\.0$", "", regex=True)
    compact = tokens.str.fullmatch(r"\d{8}").fillna(False)
    output = pd.Series(pd.NaT, index=values.index, dtype="datetime64[ns]")
    output.loc[compact] = pd.to_datetime(tokens.loc[compact], format="%Y%m%d", errors="coerce")
    output.loc[~compact] = pd.to_datetime(tokens.loc[~compact], errors="coerce")
    return output.dt.normalize()


def _empty_prices() -> pd.DataFrame:
    return pd.DataFrame({
        "date": pd.Series(dtype="datetime64[ns]"),
        "symbol": pd.Series(dtype="object"),
        **{col: pd.Series(dtype="float64") for col in PRICE_COLUMNS[2:]},
    })


def normalize_prices(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate the normalized schema. Prices remain unadjusted; factors are separate."""
    if frame.empty:
        return _empty_prices()
    required = set(PRICE_COLUMNS) - {"adj_factor"}
    absent = required.difference(frame.columns)
    if absent:
        raise ValueError(f"Missing price columns: {sorted(absent)}")
    out = frame.copy()
    if "adj_factor" not in out:
        out["adj_factor"] = float("nan")
    out["date"] = pd.to_datetime(out["date"], errors="raise").dt.normalize()
    out["symbol"] = out["symbol"].map(normalize_symbol)
    for col in PRICE_COLUMNS[2:]:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    if out["date"].isna().any() or out["symbol"].isna().any():
        raise ValueError("Price row without a date or symbol")
    if out.duplicated(["symbol", "date"]).any():
        raise ValueError("Duplicate symbol/date rows in price data")
    return out[PRICE_COLUMNS].sort_values(["date", "symbol"]).reset_index(drop=True)


def atomic_parquet(frame: pd.DataFrame, path: Path) -> None:
    """Write to a sibling file then replace, avoiding partially written data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        frame.to_parquet(temporary, index=False, engine="pyarrow")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class MarketRepository:
    """Read/write normalized market-history snapshots without contacting Tushare."""

    def __init__(self, root: str | Path = "data") -> None:
        self.root = Path(root)

    def price_path(self, symbol: str, *, benchmark: bool = False) -> Path:
        folder = "benchmarks" if benchmark else "market"
        return self.root / folder / f"{normalize_symbol(symbol)}.parquet"

    def available_symbols(self) -> list[str]:
        return sorted(p.stem for p in (self.root / "market").glob("*.parquet"))

    def _read_path(self, path: Path) -> pd.DataFrame:
        if not path.is_file():
            raise DataNotAvailableError(f"Missing data: {path}. Run the download script first.")
        return normalize_prices(pd.read_parquet(path, engine="pyarrow"))

    @staticmethod
    def _filter_dates(frame: pd.DataFrame, start=None, end=None) -> pd.DataFrame:
        if start is not None and end is not None and pd.Timestamp(start) > pd.Timestamp(end):
            raise ValueError("Start date is after end date")
        if start is not None:
            frame = frame.loc[frame["date"] >= pd.Timestamp(start).normalize()]
        if end is not None:
            frame = frame.loc[frame["date"] <= pd.Timestamp(end).normalize()]
        return frame.reset_index(drop=True)

    def load_prices(self, symbols=None, start=None, end=None) -> pd.DataFrame:
        """Load raw price history; explicit missing symbols fail instead of silently dropping."""
        if symbols is None:
            symbols = self.available_symbols()
        elif isinstance(symbols, str):
            symbols = [symbols]
        symbols = list(dict.fromkeys(normalize_symbol(s) for s in symbols))
        if not symbols:
            return _empty_prices()
        frames = [self._read_path(self.price_path(s)) for s in symbols]
        return self._filter_dates(normalize_prices(pd.concat(frames, ignore_index=True)), start, end)

    def load_benchmark(self, symbol: str, start=None, end=None) -> pd.DataFrame:
        code = BENCHMARKS.get(symbol.upper(), symbol)
        return self._filter_dates(self._read_path(self.price_path(code, benchmark=True)), start, end)

    def write_prices(self, symbol: str, frame: pd.DataFrame, *, benchmark: bool = False) -> None:
        """Merge downloaded bars into existing history, replacing overlap with new observations."""
        code = normalize_symbol(symbol)
        new = normalize_prices(frame)
        if new.empty:
            raise DataNotAvailableError(f"Downloaded empty history for {code}")
        if set(new["symbol"]) != {code}:
            raise ValueError(f"Received mismatching symbols while writing {code}")
        path = self.price_path(code, benchmark=benchmark)
        if path.is_file():
            old = self._read_path(path)
            # A permissions failure fetching optional factors must not erase cached factors.
            cached_factors = old.set_index("date")["adj_factor"]
            new["adj_factor"] = new["adj_factor"].fillna(new["date"].map(cached_factors))
            new = pd.concat([old, new], ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")
        atomic_parquet(normalize_prices(new), path)

    @staticmethod
    def _normalize_metadata(frame: pd.DataFrame) -> pd.DataFrame:
        if not {"symbol", "name"}.issubset(frame.columns):
            raise ValueError("ETF metadata must include symbol and name")
        normalized = frame.copy()
        normalized["symbol"] = normalized["symbol"].map(normalize_symbol)
        for col in METADATA_COLUMNS:
            if col not in normalized:
                normalized[col] = pd.NA
        for col in ("list_date", "delist_date"):
            normalized[col] = metadata_date(normalized[col])
        for col in set(METADATA_COLUMNS) - {"list_date", "delist_date"}:
            normalized[col] = normalized[col].astype("string").replace("", pd.NA)
        normalized = normalized.drop_duplicates("symbol", keep="last")
        return normalized[METADATA_COLUMNS]

    def read_metadata(self) -> pd.DataFrame:
        """Full known ETF catalog, including instruments without downloaded prices.

        Migrate legacy caches in-memory: old Parquet files remain readable, and the
        next metadata refresh persists the new schema atomically.
        """
        path = self.root / "etf_universe.parquet"
        if path.is_file():
            frame = self._normalize_metadata(pd.read_parquet(path, engine="pyarrow"))
        else:
            frame = self._normalize_metadata(pd.DataFrame(columns=METADATA_COLUMNS))
        return classify_metadata(frame)[METADATA_COLUMNS].sort_values("symbol").reset_index(drop=True)

    def write_metadata(self, frame: pd.DataFrame) -> None:
        normalized = self._normalize_metadata(frame)
        path = self.root / "etf_universe.parquet"
        if path.is_file():
            cached = self._normalize_metadata(pd.read_parquet(path, engine="pyarrow")).set_index("symbol")
            # Preserve previously acquired dates and index names when optional endpoints fail.
            normalized = normalized.set_index("symbol").combine_first(cached).reset_index()
        normalized = classify_metadata(normalized)
        atomic_parquet(normalized[METADATA_COLUMNS].sort_values("symbol"), path)

    def list_symbols(self) -> pd.DataFrame:
        """Return downloaded selectable instruments with listing dates and primary ETF categories."""
        available = self.available_symbols()
        if not available:
            return pd.DataFrame(columns=METADATA_COLUMNS)
        base = pd.DataFrame({"symbol": available})
        combined = base.merge(self.read_metadata(), on="symbol", how="left")
        combined["name"] = combined["name"].fillna(combined["symbol"].map(DEFAULT_ETFS)).fillna(combined["symbol"])
        return classify_metadata(self._normalize_metadata(combined))[METADATA_COLUMNS]

    def load_universe(self, as_of=None) -> list[str]:
        """Return downloaded instruments listed on a date; unknown listing dates use observed history."""
        metadata = self.list_symbols()
        if as_of is None:
            return metadata["symbol"].tolist()
        day = pd.Timestamp(as_of).normalize()
        result = []
        for row in metadata.itertuples(index=False):
            if pd.notna(row.list_date) and row.list_date > day:
                continue
            if pd.notna(row.delist_date) and row.delist_date <= day:
                continue
            # Never introduce securities before the first observed bar when metadata is absent.
            hist = self.load_prices([row.symbol], end=day)
            if not hist.empty:
                result.append(row.symbol)
        return result

    def cached_quotes(self, symbols) -> pd.DataFrame:
        """Latest local daily bar per requested instrument, explicitly labeled as cached."""
        latest = self.load_prices(symbols).groupby("symbol", as_index=False).tail(1).copy()
        latest["source"] = "local_eod"
        return latest.reset_index(drop=True)
