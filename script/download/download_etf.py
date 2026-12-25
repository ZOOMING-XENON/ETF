"""Concurrent, resumable acquisition of categorized ETF daily history via Tushare."""

from __future__ import annotations

import argparse
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pandas as pd

from data.classification import CATEGORIES, DEFAULT_ETFS, UNKNOWN_CATEGORY, classify_metadata
from data.repository import BENCHMARKS, DataNotAvailableError, MarketRepository, metadata_date, normalize_symbol
from data.tushare_client import CHINA_TZ, TushareClient, TushareError

logger = logging.getLogger("ETF.download")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download eight ETF categories and CSI/HS benchmark daily history (62 representative ETFs by default)")
    universe = parser.add_mutually_exclusive_group()
    universe.add_argument("--symbols", nargs="+", help="Selected exchange-qualified ETF codes, space or comma separated")
    universe.add_argument("--all-etfs", action="store_true", help="All officially identified, classified ETFs in date range (many API calls)")
    parser.add_argument("--categories", nargs="+", choices=[*CATEGORIES, UNKNOWN_CATEGORY], help="Only these primary categories")
    parser.add_argument("--years", default=3, type=int, help="Years of history (default 3)")
    parser.add_argument("--start", help="Inclusive start date e.g. 2023-01-01 (overrides --years)")
    parser.add_argument("--end", help="Inclusive end date; default today in China")
    parser.add_argument("--workers", type=int, default=6, help="Concurrent download workers")
    parser.add_argument("--requests-per-minute", type=int, help="Override .env TUSHARE_REQUESTS_PER_MINUTE")
    parser.add_argument("--data-dir", default="data", help="Local Parquet root")
    parser.add_argument("--skip-adjustment", action="store_true", help="Skip optional fund_adj calls; raw prices only")
    parser.add_argument("--refresh", action="store_true", help="Re-fetch entire requested history instead of resuming missing dates")
    parser.add_argument("--offline-plan", "--plan", action="store_true", help="Preview selected ETFs and cached coverage without network or writes")
    return parser


def _eligible(metadata: pd.DataFrame, start, end) -> pd.DataFrame:
    eligible = metadata.copy()
    if "list_date" in eligible.columns:
        dates = metadata_date(eligible["list_date"])
        eligible = eligible.loc[dates.isna() | (dates <= end)]
    if "delist_date" in eligible.columns:
        dates = metadata_date(eligible["delist_date"])
        eligible = eligible.loc[dates.isna() | (dates > start)]
    if "status" in eligible.columns:
        eligible = eligible.loc[~eligible["status"].isin(["P", "I"])]
    return eligible


def _catalog_with_seeds(metadata: pd.DataFrame) -> pd.DataFrame:
    """Existing vendor names/dates beat curated display names; no fabricated vendor metadata."""
    seed = pd.DataFrame({"symbol": list(DEFAULT_ETFS), "name": list(DEFAULT_ETFS.values())})
    existing = metadata.drop_duplicates("symbol").set_index("symbol")
    merged = existing.combine_first(seed.set_index("symbol")).reset_index()
    return classify_metadata(merged)


def _choose_symbols(args, metadata: pd.DataFrame, start, end) -> list[str]:
    if args.symbols:
        if args.categories:
            raise ValueError("--symbols and --categories cannot be combined")
        return list(dict.fromkeys(normalize_symbol(s) for group in args.symbols for s in group.split(",") if s.strip()))
    eligible = _eligible(metadata, start, end)
    if args.all_etfs:
        eligible = eligible.loc[eligible["metadata_source"].eq("etf_basic")] if "metadata_source" in eligible else eligible.iloc[0:0]
        if eligible.empty:
            raise TushareError("No cached/online official etf_basic catalog for --all-etfs")
    else:
        eligible = eligible.loc[eligible["symbol"].isin(DEFAULT_ETFS)]
    categories = args.categories or list(CATEGORIES)
    eligible = eligible.loc[eligible["category"].isin(categories)]
    # Retain curated order for reproducible default layouts; the official full universe is sorted by code.
    codes = set(eligible["symbol"])
    return sorted(codes) if args.all_etfs else [code for code in DEFAULT_ETFS if code in codes]


def _cached(repo, symbol, *, benchmark=False):
    try:
        return repo.load_benchmark(symbol) if benchmark else repo.load_prices(symbol)
    except DataNotAvailableError:
        return pd.DataFrame(columns=["date", "adj_factor"])


def _calendar(repo, start, end) -> pd.DatetimeIndex:
    dates = pd.DatetimeIndex([])
    for code in BENCHMARKS.values():
        cached = _cached(repo, code, benchmark=True)
        dates = dates.union(pd.DatetimeIndex(cached["date"]))
    return dates[(dates >= start) & (dates <= end)].sort_values()


def _missing_request_window(cached: pd.DataFrame, days: pd.DatetimeIndex, *, adjust: bool,
                            refresh: bool = False) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    if days.empty:
        return None
    covered = cached if not adjust else cached.loc[cached["adj_factor"].notna() & (cached["adj_factor"] > 0)]
    missing = days if refresh else days.difference(pd.DatetimeIndex(covered["date"]))
    # One contiguous request for a sparse missing interval is preferable to hundreds of small calls.
    return (missing.min(), missing.max()) if len(missing) else None


def _symbol_days(calendar: pd.DatetimeIndex, info: pd.Series | None) -> pd.DatetimeIndex:
    if info is None:
        return calendar
    dates = calendar
    if pd.notna(info.get("list_date")):
        dates = dates[dates >= pd.Timestamp(info["list_date"])]
    if pd.notna(info.get("delist_date")):
        dates = dates[dates < pd.Timestamp(info["delist_date"])]
    return dates


def _benchmark_windows(cached: pd.DataFrame, calendar: pd.DatetimeIndex, start, end, refresh):
    if refresh or cached.empty:
        return [(start, end)]
    existing = pd.DatetimeIndex(cached["date"])
    missing = calendar.difference(existing)
    intervals = []
    if existing.min() > start:
        intervals.append((start, min(end, existing.min() - pd.Timedelta(days=1))))
    if len(missing):
        intervals.append((missing.min(), missing.max()))
    if existing.max() < end:
        intervals.append((max(start, existing.max() + pd.Timedelta(days=1)), end))
    # Merge overlaps or adjacent spans; preserve the already cached middle of a wide request.
    merged = []
    for left, right in sorted(intervals):
        if left > right:
            continue
        if merged and left <= merged[-1][1] + pd.Timedelta(days=1):
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    return merged


def _fetch_window(client, symbol, left, right, *, benchmark=False, adjust=True):
    frames = []
    cursor = left
    while cursor <= right:
        chunk_end = min(right, cursor + pd.DateOffset(years=3))
        frame = client.benchmark_history(symbol, cursor, chunk_end) if benchmark else client.etf_history(
            symbol, cursor, chunk_end, adjust=adjust,
        )
        if not frame.empty:
            frames.append(frame)
        cursor = chunk_end + pd.Timedelta(days=1)
    return pd.concat(frames, ignore_index=True).drop_duplicates(["symbol", "date"], keep="last") if frames else pd.DataFrame()


def _show_plan(symbols, metadata, repo, start, end, args):
    cat = metadata.set_index("symbol")
    calendar = _calendar(repo, start, end)
    counts = {}
    skipped = 0
    for code in symbols:
        info = cat.loc[code] if code in cat.index else None
        label = info["category"] if info is not None else UNKNOWN_CATEGORY
        counts[label] = counts.get(label, 0) + 1
        if len(calendar) and _missing_request_window(_cached(repo, code), _symbol_days(calendar, info),
                                                        adjust=not args.skip_adjustment, refresh=args.refresh) is None:
            skipped += 1
    logger.info("Selected %d ETFs + %d benchmarks, %s to %s", len(symbols), len(BENCHMARKS), start.date(), end.date())
    for category in (*CATEGORIES, UNKNOWN_CATEGORY):
        if category in counts:
            logger.info("%s: %d", category, counts[category])
    if len(calendar):
        logger.info("Cached calendar ends %s; %d ETF histories already covered, %d may need download",
                    calendar.max().date(), skipped, len(symbols)-skipped)
    else:
        logger.info("No cached benchmark calendar: all selected histories pending calendar verification")
    logger.info("ETF codes: %s", ", ".join(symbols))


def _parallel(jobs, worker, workers, stage):
    failures = {}
    updated = skipped = 0
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tushare") as executor:
        futures = {executor.submit(worker, code): code for code in jobs}
        for i, future in enumerate(as_completed(futures), 1):
            code = futures[future]
            try:
                rows = future.result()
                if rows:
                    updated += 1
                    logger.info("[%s %d/%d] %s: %d downloaded rows", stage, i, len(jobs), code, rows)
                else:
                    skipped += 1
                    logger.info("[%s %d/%d] %s: cached / no new published bars", stage, i, len(jobs), code)
            except Exception as exc:
                failures[code] = str(exc)
                logger.error("[%s %d/%d] %s: %s", stage, i, len(jobs), code, exc)
    return updated, skipped, failures


def download(args) -> int:
    if args.workers < 1 or args.years < 1:
        raise ValueError("--workers and --years must be positive")
    end = pd.Timestamp(args.end or datetime.now(CHINA_TZ).date()).normalize()
    start = pd.Timestamp(args.start).normalize() if args.start else end - pd.DateOffset(years=args.years)
    if start > end:
        raise ValueError("--start must be before --end")
    repo = MarketRepository(args.data_dir)
    metadata = _catalog_with_seeds(repo.read_metadata())
    if args.offline_plan:
        symbols = _choose_symbols(args, metadata, start, end)
        _show_plan(symbols, metadata, repo, start, end, args)
        return 0

    client = TushareClient.from_env(requests_per_minute=args.requests_per_minute)
    repo.write_metadata(client.etf_metadata(require_full=args.all_etfs))
    metadata = _catalog_with_seeds(repo.read_metadata())
    symbols = _choose_symbols(args, metadata, start, end)
    if not symbols:
        raise TushareError("No ETFs selected from the requested universe")
    _show_plan(symbols, metadata, repo, start, end, args)

    old_calendar = _calendar(repo, start, end)

    def benchmark_one(code):
        cached = _cached(repo, code, benchmark=True)
        windows = _benchmark_windows(cached, old_calendar, start, end, args.refresh)
        frames = [_fetch_window(client, code, left, right, benchmark=True) for left, right in windows]
        frames = [frame for frame in frames if not frame.empty]
        if not frames:
            if cached.empty or cached.loc[cached["date"].between(start, end)].empty:
                raise TushareError("No benchmark history in requested period")
            return 0  # e.g. today's EOD data are not yet available
        frame = pd.concat(frames, ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")
        repo.write_prices(code, frame, benchmark=True)
        return len(frame)

    b_updated, b_skipped, failures = _parallel(list(BENCHMARKS.values()), benchmark_one, args.workers, "BENCH")
    calendar = _calendar(repo, start, end)
    if calendar.empty:
        raise TushareError("No confirmed benchmark trading days; ETF download not started")
    if failures:
        logger.warning("Some benchmark downloads failed; using confirmed cached trading dates up to %s", calendar.max().date())
    cat = metadata.set_index("symbol")

    def etf_one(code):
        cached = _cached(repo, code)
        info = cat.loc[code] if code in cat.index else None
        days = _symbol_days(calendar, info)
        required = _missing_request_window(cached, days, adjust=not args.skip_adjustment, refresh=args.refresh)
        if required is None:
            return 0
        frame = _fetch_window(client, code, *required, adjust=not args.skip_adjustment)
        if frame.empty:
            if cached.empty:
                raise TushareError("Empty data response; no existing history")
            logger.warning("No missing bars returned for %s; existing history preserved", code)
            return 0
        repo.write_prices(code, frame)
        return len(frame)

    e_updated, e_skipped, e_failures = _parallel(symbols, etf_one, args.workers, "ETF")
    failures.update(e_failures)
    logger.info("Completed: %d updated, %d cached/no new bars, %d failed. Local root: %s",
                b_updated + e_updated, b_skipped + e_skipped, len(failures), repo.root.resolve())
    if failures:
        logger.error("Failed symbols: %s. Re-run to resume; prior Parquet files are preserved.", ", ".join(failures))
        return 1
    coverage = []
    for code in symbols:
        bars = _cached(repo, code)
        bars = bars.loc[bars["date"].between(start, end)]
        coverage.append({
            "symbol": code, "name": cat.at[code, "name"] if code in cat.index else code,
            "category": cat.at[code, "category"] if code in cat.index else UNKNOWN_CATEGORY,
            "first_date": bars.date.min(), "last_date": bars.date.max(), "rows": len(bars),
            "missing_factors": int((bars.adj_factor.fillna(0) <= 0).sum()),
        })
    report = repo.root / "download_coverage.csv"
    pd.DataFrame(coverage).to_csv(report, index=False, encoding="utf-8-sig")
    logger.info("Selected ETF coverage report: %s", report)
    return 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        return download(_parser().parse_args(argv))
    except (ValueError, TushareError, OSError) as exc:
        logger.error("Download aborted: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
