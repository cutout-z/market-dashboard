"""etl.backfill must not splice two downloads, lose symbols, or keep a unit slip."""

import json

import pandas as pd
import pytest

from etl import backfill


@pytest.fixture
def hist(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "HISTORY_DIR", tmp_path)
    monkeypatch.setattr(backfill, "PARQUET_PATH", tmp_path / "prices.parquet")
    monkeypatch.setattr(backfill, "METADATA_PATH", tmp_path / "metadata.json")
    monkeypatch.setattr(backfill, "BATCH_PAUSE", 0)
    return tmp_path


def _rows(sym, days, closes):
    return pd.DataFrame({"date": pd.to_datetime(days), "symbol": sym, "open": closes, "high": closes,
                         "low": closes, "close": closes, "volume": 1.0})


def _yahoo(frames):
    """A fake yf.download: whole adjusted history for period=, rows from start on for start=."""
    def download(tickers, **kw):
        out = {}
        for sym in tickers.split():
            if sym not in frames:
                continue
            df = frames[sym].set_index("date")[["open", "high", "low", "close", "volume"]]
            if kw.get("start"):
                df = df[df.index >= pd.Timestamp(kw["start"])]
            df.columns = [c.capitalize() for c in df.columns]
            df.index.name = "Date"
            out[sym] = df
        return pd.concat(out, axis=1) if out else pd.DataFrame()
    return download


OLD_DAYS = ["2026-10-29", "2026-10-30", "2026-11-02", "2026-11-03", "2026-11-04"]
NEW_DAYS = OLD_DAYS + ["2026-11-05", "2026-11-06", "2026-11-09"]


def _seed(hist, frame):
    frame.to_parquet(hist / "prices.parquet", index=False)
    (hist / "metadata.json").write_text(json.dumps({"last_updated": "2026-11-05"}))


def test_incremental_after_a_split_does_not_splice(hist, monkeypatch):
    # ITA split 3:1 on 2026-11-05: the stored rows are pre-split, Yahoo's are re-adjusted.
    _seed(hist, _rows("ITA", OLD_DAYS, [225.0, 226.0, 227.0, 226.0, 225.0]))
    adjusted = _rows("ITA", NEW_DAYS, [75.0, 75.3, 75.7, 75.3, 75.0, 75.2, 75.4, 75.1])
    monkeypatch.setattr(backfill.yf, "download", _yahoo({"ITA": adjusted}))
    out = backfill.backfill(["ITA"], incremental=True)
    ratio = out["close"] / out["close"].shift()
    assert ratio.dropna().between(0.9, 1.1).all(), out
    assert out["date"].max() == pd.Timestamp("2026-11-09")


def test_one_symbol_run_keeps_the_other_symbols(hist, monkeypatch):
    _seed(hist, pd.concat([_rows("AAA", OLD_DAYS, [1.0] * 5), _rows("BBB", OLD_DAYS, [2.0] * 5)]))
    monkeypatch.setattr(backfill.yf, "download", _yahoo({"AAA": _rows("AAA", NEW_DAYS, [3.0] * 8)}))
    out = backfill.backfill(["AAA"])
    assert set(out["symbol"]) == {"AAA", "BBB"}
    assert set(out.loc[out.symbol == "AAA", "close"]) == {3.0}
    assert len(pd.read_parquet(hist / "prices.parquet")) == 13


def test_symbol_yahoo_stops_serving_is_kept(hist, monkeypatch):
    _seed(hist, pd.concat([_rows("AAA", OLD_DAYS, [1.0] * 5), _rows("DEAD", OLD_DAYS, [2.0] * 5)]))
    monkeypatch.setattr(backfill.yf, "download", _yahoo({"AAA": _rows("AAA", NEW_DAYS, [3.0] * 8)}))
    out = backfill.backfill(["AAA", "DEAD"])
    assert (out.symbol == "DEAD").sum() == 5


def test_adjusted_prices_are_asked_for(monkeypatch):
    seen = {}

    def download(tickers, **kw):
        seen.update(kw)
        return pd.DataFrame()

    monkeypatch.setattr(backfill.yf, "download", download)
    backfill._download_batch(["ITA"])
    assert seen.get("auto_adjust") is True


def test_unit_slips_are_rescaled():
    days = pd.bdate_range("2026-04-06", periods=8)
    zr = _rows("ZR=F", days, [1090.5, 1085.0, 10.795, 1066.0, 1070.0, 11.2, 11.25, 1080.0])  # cents vs dollars
    jy = _rows("6J=F", days, [0.007857, 0.000783, 0.00786, 0.00787, 0.00788, 0.00789, 0.0079, 0.0079])
    ok = _rows("SPY", days, [100.0, 60.0, 61.0, 62.0, 63.0, 64.0, 65.0, 66.0])  # -40%: real, left alone
    out = backfill.fix_unit_slips(pd.concat([zr, jy, ok], ignore_index=True))
    by = {s: g["close"].tolist() for s, g in out.groupby("symbol")}
    assert by["ZR=F"] == pytest.approx([1090.5, 1085.0, 1079.5, 1066.0, 1070.0, 1120.0, 1125.0, 1080.0])
    assert by["6J=F"][1] == pytest.approx(0.00783)
    assert by["SPY"] == ok["close"].tolist()
    assert out.loc[out.symbol == "ZR=F", "open"].iloc[2] == pytest.approx(1079.5)


def test_unfinished_bar_is_dropped(hist, monkeypatch):
    monkeypatch.setattr(backfill, "today_us", lambda: pd.Timestamp("2026-11-09").date())
    monkeypatch.setattr(backfill.yf, "download", _yahoo({"AAA": _rows("AAA", NEW_DAYS, [3.0] * 8)}))
    out = backfill.backfill(["AAA"])
    assert out["date"].max() == pd.Timestamp("2026-11-06")


def test_unit_slip_leaves_right_open_high_low_alone():
    """Yahoo's 6J=F 2001-12-17 shape: only the close is a decimal place off."""
    df = pd.DataFrame({"date": pd.to_datetime(["2001-12-14", "2001-12-17", "2001-12-18"]), "symbol": "6J=F",
                       "open": [0.00780, 0.007823, 0.00784], "high": [0.00785, 0.007863, 0.00786],
                       "low": [0.00778, 0.007815, 0.00781], "close": [0.00781, 0.000783, 0.00785], "volume": 1.0})
    out = backfill.fix_unit_slips(df)
    bar = out.iloc[1]
    assert bar["close"] == pytest.approx(0.00783)
    assert (bar["open"], bar["high"], bar["low"]) == (0.007823, 0.007863, 0.007815)
