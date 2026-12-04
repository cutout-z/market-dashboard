"""Guard: the committed price history has no day-to-day jump that cannot be real.

Reads the real app/data/history/prices.parquet (not the tmp copy conftest sets up). A one-day
close ratio above JUMP_UP or below JUMP_DOWN is a splice fault (a unit change such as cents vs
dollars, an unadjusted split, two sources joined), unless it is listed in REAL_MOVES with the
event behind it. Yields are checked by absolute change instead: near zero a ratio means nothing.
"""

from pathlib import Path

import pandas as pd

HISTORY = Path(__file__).resolve().parent.parent / "app" / "data" / "history" / "prices.parquet"
JUMP_UP, JUMP_DOWN = 2.5, 0.4
YIELDS = {"^IRX", "^FVX", "^TNX", "^TYX"}  # quoted in percent
MAX_YIELD_MOVE = 1.5  # percentage points in one day

# Moves that happened. (symbol, first date, last date, why); dates inclusive.
REAL_MOVES = [
    ("CL=F", "2020-04-20", "2020-04-21", "WTI May-2020 contract settled at -37.63"),
    ("^VIX9D", "2018-02-05", "2018-02-05", "Volmageddon: VIX9D 18.86 -> 59.34"),
    ("^VIX9D", "2024-12-18", "2024-12-18", "FOMC day: VIX9D 13.39 -> 35.42"),
    ("HNRG", "1994-01-01", "2002-12-31", "penny stock trading a few hundred shares a day; real prints"),
]


def find_jumps(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values(["symbol", "date"])
    prev = df.groupby("symbol")["close"].shift()
    ratio = df["close"] / prev
    is_yield = df["symbol"].isin(YIELDS)
    bad = (~is_yield & prev.notna() & ((ratio > JUMP_UP) | (ratio < JUMP_DOWN))) | (
        is_yield & ((df["close"] - prev).abs() > MAX_YIELD_MOVE))
    out = df.loc[bad, ["symbol", "date", "close"]].assign(prev=prev[bad], ratio=ratio[bad])
    for sym, start, end, _why in REAL_MOVES:
        out = out[~((out.symbol == sym) & out.date.between(pd.Timestamp(start), pd.Timestamp(end)))]
    return out


def test_committed_history_has_no_impossible_jumps():
    df = pd.read_parquet(HISTORY, columns=["date", "symbol", "close"])
    df["date"] = pd.to_datetime(df["date"])
    jumps = find_jumps(df)
    assert jumps.empty, "splice faults in committed history:\n" + jumps.head(40).to_string()


def test_guard_catches_a_unit_and_a_split_splice():
    days = pd.date_range("2026-04-01", periods=6, freq="B")
    df = pd.DataFrame({
        "date": list(days) * 2,
        "symbol": ["ZR=F"] * 6 + ["ITA"] * 6,
        "close": [1090, 1085, 10.8, 1066, 1070, 1072, 225, 226, 224, 75, 75.5, 76],
    })
    assert sorted(find_jumps(df)["symbol"].tolist()) == ["ITA", "ZR=F", "ZR=F"]
