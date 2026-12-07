"""Backfill historical OHLCV data for all tracked symbols.

Usage:
    python -m etl.backfill              # Full backfill (period=max)
    python -m etl.backfill --incremental  # Same as a full backfill (kept for old job definitions)
    python -m etl.backfill --symbols AAPL MSFT  # Specific symbols only; the rest are kept

Every run downloads each symbol's whole adjusted history and replaces that symbol's stored rows
whole (app.sources.price_history.merge_history). It never appends new bars to old ones: Yahoo
re-adjusts past prices after a split or dividend, and has changed a symbol's quote unit (ZR=F,
cents to dollars), so an old and a new download of one symbol do not join. A symbol Yahoo no
longer serves, or serves much less of, keeps its stored rows.
"""

import math
import argparse
import json
import logging
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

# Add project root to path so we can import config
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import all_tracked_symbols
from app.sources.price_history import closed_bars, merge_history

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("backfill")

HISTORY_DIR = Path(__file__).resolve().parent.parent / "app" / "data" / "history"
PARQUET_PATH = HISTORY_DIR / "prices.parquet"
METADATA_PATH = HISTORY_DIR / "metadata.json"
BATCH_SIZE = 20
BATCH_PAUSE = 1.0  # seconds between batches
YIELDS = {"^IRX", "^FVX", "^TNX", "^TYX"}  # percent, can sit near zero: no unit-slip fix
SLIP_TOLERANCE = 0.15  # a bar within 15% of 10x, 100x or 1000x off the bar before is a unit slip


def today_us() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def fix_unit_slips(df: pd.DataFrame) -> pd.DataFrame:
    """Rescale bars quoted in another unit (cents vs dollars, a shifted decimal) to their neighbours'.

    A one-day close ratio within SLIP_TOLERANCE of a power of ten (10 to 1000) cannot be a real
    move for these symbols; it is the source switching units. Each such bar, and the run after it
    up to the bar that is back in step, is scaled by that power of ten.
    """
    df = df.sort_values(["symbol", "date"]).reset_index(drop=True)
    price_cols = [c for c in ("open", "high", "low", "close") if c in df.columns]
    factor = pd.Series(1.0, index=df.index)
    for sym, idx in df.groupby("symbol").groups.items():
        if sym in YIELDS:
            continue
        closes = df.loc[idx, "close"].to_numpy()
        ref = None
        for i, c in zip(idx, closes):
            if ref is not None and c > 0 and ref > 0:
                r = c / ref
                for k in (10.0, 100.0, 1000.0):
                    if abs(r * k - 1) < SLIP_TOLERANCE:
                        factor[i] = k
                    elif abs(r / k - 1) < SLIP_TOLERANCE:
                        factor[i] = 1 / k
            fixed = c * factor[i]
            if fixed == fixed:  # skip NaN as a reference
                ref = fixed
    slipped = factor != 1.0
    if slipped.any():
        for sym, n in df.loc[slipped, "symbol"].value_counts().items():
            logger.warning("Rescaled %d unit-slip bar(s) for %s", n, sym)
        # The factor comes from close; open/high/low are scaled only where that brings them nearer the
        # fixed close (Yahoo's 6J=F 2001-12-17 bar has only its close a decimal place off).
        fixed_close = df.loc[slipped, "close"] * factor[slipped]
        for col in price_cols:
            v = df.loc[slipped, col]
            if col == "close":
                df.loc[slipped, col] = fixed_close
                continue
            scaled = v * factor[slipped]
            nearer = (scaled / fixed_close).apply(lambda x: abs(math.log(x)) if x > 0 else math.inf) < \
                     (v / fixed_close).apply(lambda x: abs(math.log(x)) if x > 0 else math.inf)
            df.loc[nearer[nearer].index, col] = scaled[nearer]
    return df


def _download_batch(symbols: list[str], period: str = "max", start: str | None = None) -> pd.DataFrame:
    """Download OHLCV for a batch of symbols, return long-format DataFrame."""
    tickers_str = " ".join(symbols)
    # auto_adjust: split- and dividend-adjusted prices, so a split is not a jump in the series.
    kwargs = {"group_by": "ticker", "threads": True, "progress": False, "auto_adjust": True}
    if start:
        kwargs["start"] = start
    else:
        kwargs["period"] = period

    raw = yf.download(tickers_str, **kwargs)
    if raw.empty:
        return pd.DataFrame()

    frames = []
    for sym in symbols:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                # group_by="ticker": (ticker, field) columns, even for one symbol
                df = raw[sym].copy()
            elif len(symbols) == 1:
                # Older yfinance returns a flat frame for a single symbol
                df = raw.copy()
            else:
                raise KeyError(sym)
            df = df.dropna(how="all")
            if df.empty:
                continue
            df = df.reset_index()
            # Normalise column names (yfinance may capitalise differently)
            df.columns = [c.lower().replace(" ", "_") for c in df.columns]
            if "date" not in df.columns and "datetime" in df.columns:
                df = df.rename(columns={"datetime": "date"})
            df["symbol"] = sym
            # Keep only OHLCV columns
            keep = [c for c in ["date", "symbol", "open", "high", "low", "close", "volume"] if c in df.columns]
            frames.append(df[keep])
        except (KeyError, TypeError):
            logger.warning("No data for %s", sym)
            continue

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def backfill(symbols: list[str], incremental: bool = False) -> pd.DataFrame:
    """Download every symbol's whole history and save it as Parquet, keeping symbols not downloaded.

    `incremental` is accepted for old job definitions and changes nothing: appending new bars to
    stored ones spliced re-adjusted prices onto unadjusted ones (see the module docstring).
    """
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)

    # Batch downloads
    all_frames = []
    for i in range(0, len(symbols), BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        batch_num = i // BATCH_SIZE + 1
        total_batches = (len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE
        logger.info("Batch %d/%d: %s", batch_num, total_batches, ", ".join(batch))

        df = _download_batch(batch)
        if not df.empty:
            all_frames.append(df)

        if i + BATCH_SIZE < len(symbols):
            time.sleep(BATCH_PAUSE)

    if not all_frames:
        logger.error("No data downloaded")
        return pd.DataFrame()

    new_data = pd.concat(all_frames, ignore_index=True)
    new_data["date"] = pd.to_datetime(new_data["date"])
    new_data = fix_unit_slips(closed_bars(new_data, today_us()))

    existing = pd.read_parquet(PARQUET_PATH) if PARQUET_PATH.exists() else None
    if existing is not None:
        existing["date"] = pd.to_datetime(existing["date"])
    combined = merge_history(existing, new_data)

    # Save
    combined.to_parquet(PARQUET_PATH, index=False, engine="pyarrow", compression="zstd")

    # Metadata
    meta = {
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "symbol_count": combined["symbol"].nunique(),
        "total_rows": len(combined),
        "date_range": {
            "start": str(combined["date"].min().date()),
            "end": str(combined["date"].max().date()),
        },
        "file_size_mb": round(PARQUET_PATH.stat().st_size / 1_048_576, 2),
    }
    METADATA_PATH.write_text(json.dumps(meta, indent=2))
    logger.info(
        "Saved %s rows for %s symbols (%s MB) — %s to %s",
        f"{meta['total_rows']:,}",
        meta["symbol_count"],
        meta["file_size_mb"],
        meta["date_range"]["start"],
        meta["date_range"]["end"],
    )
    return combined


def main():
    parser = argparse.ArgumentParser(description="Backfill historical OHLCV data")
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="Accepted for old job definitions; same as a full backfill (whole history per symbol)",
    )
    parser.add_argument("--symbols", nargs="+", help="Specific symbols (default: all tracked)")
    args = parser.parse_args()

    symbols = args.symbols or all_tracked_symbols()
    logger.info("Backfilling %d symbols (full history)", len(symbols))

    backfill(symbols, incremental=args.incremental)


if __name__ == "__main__":
    main()
