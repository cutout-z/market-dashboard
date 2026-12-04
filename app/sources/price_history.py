"""Keeps the price history behind /analysis current.

The committed history (app/data/history/) is only as new as its last commit. When the loaded
history is stale, this downloads the full history again into the gitignored cache and loads it.
A full download, not an append: Yahoo re-adjusts past prices for splits and dividends, so old and
new downloads of one symbol must not be spliced.
"""

import asyncio
import json
import os
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from app.config import all_tracked_symbols
from app.sources import historical
from app.sources.base import BaseSource, logger
from app.sources.earnings import today_us
from app.sources.historical import HistoricalData

STALE_DAYS = 7  # a symbol whose last bar is older than this is listed as stale
MIN_GAP = 20 * 3600  # seconds between downloads, so a holiday does not repeat one all day
MIN_SYMBOL_SHARE = 0.9  # of the symbols tracked, else the download is thrown away
MIN_ROW_SHARE = 0.9  # of a symbol's old rows, else its old rows are kept


def last_weekday_before(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def closed_bars(df: pd.DataFrame, today: date) -> pd.DataFrame:
    """Drop bars dated today or later in New York: some market may still be trading."""
    return df[pd.to_datetime(df["date"]) < pd.Timestamp(today)]


def typical_end(df: pd.DataFrame | None) -> date | None:
    """The median symbol's last bar: one always-trading symbol can't make the rest look current."""
    if df is None or df.empty:
        return None
    ends = df.groupby("symbol")["date"].max().sort_values()
    return ends.iloc[len(ends) // 2].date()


def stale_symbols(df: pd.DataFrame | None, today: date) -> list[str]:
    if df is None or df.empty:
        return []
    ends = df.groupby("symbol")["date"].max()
    missing = set(all_tracked_symbols()) - set(ends.index)
    return sorted(missing | set(ends[ends < pd.Timestamp(today) - pd.Timedelta(days=STALE_DAYS)].index))


def merge_history(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """New rows per symbol; a symbol missing or much shorter or older in `new` keeps its old rows whole."""
    new = new.assign(date=pd.to_datetime(new["date"])).dropna(subset=["close"])
    if old is None or old.empty:
        return new.sort_values(["symbol", "date"]).reset_index(drop=True)
    n_old, n_new = old["symbol"].value_counts(), new["symbol"].value_counts()
    e_old, e_new = old.groupby("symbol")["date"].max(), new.groupby("symbol")["date"].max()
    keep = [s for s, n in n_old.items()
            if n_new.get(s, 0) < n * MIN_ROW_SHARE or e_new[s] < e_old[s]]
    if keep:
        logger.warning("Price history: kept old rows for %s", ", ".join(sorted(keep)))
    out = pd.concat([new[~new["symbol"].isin(keep)], old[old["symbol"].isin(keep)]], ignore_index=True)
    return out.sort_values(["symbol", "date"]).reset_index(drop=True)


def _download(symbols: list[str]) -> pd.DataFrame:
    from etl.backfill import BATCH_PAUSE, BATCH_SIZE, _download_batch, fix_unit_slips

    frames = []
    for i in range(0, len(symbols), BATCH_SIZE):
        df = _download_batch(symbols[i : i + BATCH_SIZE])
        if not df.empty:
            frames.append(df)
        time.sleep(BATCH_PAUSE)
    if not frames:
        return pd.DataFrame(columns=["date", "symbol", "close"])
    return fix_unit_slips(pd.concat(frames, ignore_index=True))


def _build_and_save(old: pd.DataFrame | None) -> pd.DataFrame:
    symbols = all_tracked_symbols()
    new = closed_bars(_download(symbols), today_us())
    got = new["symbol"].nunique()
    if got < len(symbols) * MIN_SYMBOL_SHARE:
        raise RuntimeError(f"only {got} of {len(symbols)} symbols downloaded")
    df = merge_history(None if old is None else closed_bars(old, today_us()), new)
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
    _last_ok = float("-inf")

    async def fetch(self) -> dict:
        today = today_us()
        wanted = last_weekday_before(today)
        error = None
        if HistoricalData.loaded_stamp() != historical.active_stamp():
            HistoricalData.load()  # the backfill job may have written newer files
        end = typical_end(HistoricalData._df)
        due = end is None or end < wanted
        # Render's free plan has too little memory for the download; it keeps the committed file.
        if due and not os.environ.get("RENDER") and time.monotonic() - self._last_ok > MIN_GAP:
            try:
                df = await asyncio.to_thread(_build_and_save, HistoricalData._df)
                HistoricalData.use(df)  # on the event loop, so no request sees a half swap
                self._last_ok = time.monotonic()
            except Exception as e:
                logger.warning("Price history refresh failed: %s", e)
                error = str(e)
        end = typical_end(HistoricalData._df)
        if error is None and end is not None and (today - end).days > STALE_DAYS:
            error = f"price history ends {end}"
        rng = HistoricalData.date_range()
        out = {
            "symbol_count": len(HistoricalData.symbols()),
            "date_range": list(rng) if rng else [],
            "typical_end": str(end) if end else None,
            "stale_symbols": stale_symbols(HistoricalData._df, today),
        }
        if error:
            out["error"] = error
        return out

    def _has_real_data(self, data: dict) -> bool:
        return bool(data.get("date_range"))
