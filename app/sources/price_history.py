"""Keeps the price history behind /analysis current.

The committed history (app/data/history/) is only as new as its last commit. When the loaded
history is stale, this downloads the full history again into the gitignored cache and loads it.
A full download, not an append: Yahoo re-adjusts past prices for splits and dividends, so old and
new downloads of one symbol must not be spliced.
"""

import asyncio
import json
import os
from datetime import date, datetime, timezone

import pandas as pd

from app.config import all_tracked_symbols
from app.sources import historical
from app.sources.base import BaseSource, logger
from app.sources.historical import HistoricalData

MAX_AGE_DAYS = 4  # a weekend plus a holiday
MIN_SYMBOL_SHARE = 0.9  # of the symbols tracked, else the download is thrown away
MIN_ROW_SHARE = 0.9  # of a symbol's old rows, else its old rows are kept


def merge_history(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """New rows per symbol; a symbol missing or much shorter in `new` keeps its old rows whole."""
    new = new.assign(date=pd.to_datetime(new["date"])).dropna(subset=["close"])
    if old is None or old.empty:
        return new.sort_values(["symbol", "date"]).reset_index(drop=True)
    n_old, n_new = old["symbol"].value_counts(), new["symbol"].value_counts()
    keep = [s for s, n in n_old.items() if n_new.get(s, 0) < n * MIN_ROW_SHARE]
    if keep:
        logger.warning("Price history: kept old rows for %s", ", ".join(sorted(keep)))
    out = pd.concat([new[~new["symbol"].isin(keep)], old[old["symbol"].isin(keep)]], ignore_index=True)
    return out.sort_values(["symbol", "date"]).reset_index(drop=True)


def _download(symbols: list[str]) -> pd.DataFrame:
    import time

    from etl.backfill import BATCH_PAUSE, BATCH_SIZE, _download_batch

    frames = []
    for i in range(0, len(symbols), BATCH_SIZE):
        df = _download_batch(symbols[i : i + BATCH_SIZE])
        if not df.empty:
            frames.append(df)
        time.sleep(BATCH_PAUSE)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "symbol", "close"])


def _build_and_save(old: pd.DataFrame | None) -> pd.DataFrame:
    symbols = all_tracked_symbols()
    new = _download(symbols)
    got = new["symbol"].nunique()
    if got < len(symbols) * MIN_SYMBOL_SHARE:
        raise RuntimeError(f"only {got} of {len(symbols)} symbols downloaded")
    df = merge_history(old, new)
    out = historical.refreshed_dir()
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "prices.parquet.tmp"
    df.to_parquet(tmp, index=False, engine="pyarrow", compression="zstd")
    meta = {
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol_count": int(df["symbol"].nunique()),
        "total_rows": len(df),
        "date_range": {"start": str(df["date"].min().date()), "end": str(df["date"].max().date())},
        "file_size_mb": round(tmp.stat().st_size / 1_048_576, 2),
    }
    os.replace(tmp, out / "prices.parquet")
    (out / "metadata.json").write_text(json.dumps(meta, indent=2))
    return df


class PriceHistorySource(BaseSource):
    cache_key = "price_history"
    refresh_interval = 21600  # 6 hours

    async def fetch(self) -> dict:
        rng = HistoricalData.date_range()
        stale = rng is None or (date.today() - date.fromisoformat(rng[1])).days > MAX_AGE_DAYS
        error = None
        # Render's free plan has too little memory for the download; it keeps the committed file.
        if stale and not os.environ.get("RENDER"):
            try:
                df = await asyncio.to_thread(_build_and_save, HistoricalData._df)
                HistoricalData.use(df)  # on the event loop, so no request sees a half swap
            except Exception as e:
                logger.warning("Price history refresh failed: %s", e)
                error = str(e)
        rng = HistoricalData.date_range()
        out = {"symbol_count": len(HistoricalData.symbols()), "date_range": list(rng) if rng else []}
        if error:
            out["error"] = error
        return out

    def _has_real_data(self, data: dict) -> bool:
        return bool(data.get("date_range"))
