"""etl.backfill._download_batch must cope with every frame shape yfinance returns."""

import pandas as pd
import pytest

from etl import backfill

FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def _flat():
    idx = pd.DatetimeIndex(["2026-01-02", "2026-01-05"], name="Date")
    return pd.DataFrame([[1, 2, 0.5, 1.5, 10], [2, 3, 1.5, 2.5, 20]], index=idx, columns=FIELDS)


def _multi(*syms):
    flat = _flat()
    return pd.concat({s: flat for s in syms}, axis=1)


@pytest.mark.parametrize("raw", [_flat(), _multi("AAPL")], ids=["flat", "multiindex"])
def test_single_symbol_batch(monkeypatch, raw):
    monkeypatch.setattr(backfill.yf, "download", lambda *a, **k: raw)
    out = backfill._download_batch(["AAPL"])
    assert list(out["symbol"]) == ["AAPL", "AAPL"]
    assert list(out.columns) == ["date", "symbol", "open", "high", "low", "close", "volume"]
    assert len(out) == 2


def test_multi_symbol_batch_still_works(monkeypatch):
    monkeypatch.setattr(backfill.yf, "download", lambda *a, **k: _multi("AAPL", "MSFT"))
    out = backfill._download_batch(["AAPL", "MSFT"])
    assert sorted(out["symbol"].unique()) == ["AAPL", "MSFT"]
    assert len(out) == 4


def test_multi_symbol_request_with_one_symbol_returned(monkeypatch):
    monkeypatch.setattr(backfill.yf, "download", lambda *a, **k: _multi("AAPL"))
    out = backfill._download_batch(["AAPL", "DEAD"])
    assert set(out["symbol"]) == {"AAPL"}
