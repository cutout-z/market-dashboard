"""Guards for the data defects the verify recipe found (2026-11-23)."""

import asyncio
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd
import pytest

from app import config
from app.sources import base, earnings, historical, intl_bonds, price_history
from app.sources.historical import HistoricalData


def test_gilt_yields_parse_from_boe_csv():
    csv_text = "DATE,IUDSNPY,IUDMNPY,IUDLNPY\r\n30 Nov 2026,4.8535,5.1491,5.4148\r\n01 Dec 2026,4.9129,5.2348,5.5212\r\n"
    seen = []

    def answer(req):
        seen.append(str(req.url))
        return httpx.Response(200, text=csv_text)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
            return await intl_bonds.IntlBondsSource()._fetch_uk(c)

    out = asyncio.run(run())
    assert [(y["maturity"], y["value"], y["change"]) for y in out["yields"]] == [
        (5, 4.913, 0.059), (10, 5.235, 0.086), (20, 5.521, 0.106)]
    assert out["curve"]["maturities"] == [5, 10, 20]
    assert "IUDSNPY" in seen[0] and "IUDLNPY" in seen[0]


def test_no_retired_fred_series():
    used = {s for m in config.ECONOMY_HISTORICAL.values() for s in m.values()}
    from app.sources.economy_live import FRED_CPI_SERIES
    used |= set(FRED_CPI_SERIES.values())
    assert not [s for s in used if s.startswith("NAEXKP06") or s == "CPALTT01AUM659N"]
    # GDP series are levels, so they must be turned into growth.
    assert config.ECONOMY_HISTORICAL_UNITS["GDP Growth (% QoQ)"] == "pch"


def test_earnings_date_is_new_yorks_and_estimates_are_marked():
    today = date(2026, 12, 4)
    close = 1801170000  # 2027-01-28 16:00 in New York, already the 29th in Asia
    info = {"earningsTimestampStart": close, "isEarningsDateEstimate": False}
    ev = earnings.parse_info("AAPL", "Apple", info, 2.9106, 1e9, today)
    assert (ev["date"], ev["timing"], ev["eps_estimate"]) == ("2027-01-28", "AMC", 2.91)
    guess = earnings.parse_info("AAPL", "Apple", info | {"isEarningsDateEstimate": True}, float("nan"), None, today)
    assert guess["timing"] == "DATE EST." and guess["eps_estimate"] is None
    assert earnings.parse_info("X", "X", info, None, None, date(2027, 1, 29)) is None  # past
    assert earnings.parse_info("X", "X", {}, None, None, today) is None


def test_earnings_outage_is_an_error_not_an_empty_calendar(monkeypatch):
    monkeypatch.setattr(earnings, "_fetch_infos", lambda: [])
    out = asyncio.run(earnings.EarningsSource().fetch())
    assert out["events"] == [] and "answered" in out["error"]


def test_earnings_page_hides_past_dates(client):
    today = earnings.today_us()

    def ev(s, d):
        return {"symbol": s, "company": s, "date": d.isoformat(), "timing": "", "eps_estimate": None,
                "eps_actual": None, "reported": False}

    (base.CACHE_DIR / "earnings.json").write_text(json.dumps(
        {"events": [ev("OLDCO", today - timedelta(days=200)), ev("NEWCO", today + timedelta(days=1))]}))
    body = client.get("/partials/earnings").text
    assert "NEWCO" in body and "OLDCO" not in body


def _frame(sym, n, end, close=1.0):
    return pd.DataFrame({"date": pd.date_range(end=end, periods=n), "symbol": sym, "close": close})


def test_merge_replaces_whole_symbols_and_keeps_short_ones():
    old = pd.concat([_frame("A", 100, "2026-05-11"), _frame("B", 100, "2026-05-11"), _frame("GONE", 10, "2026-05-11")])
    new = pd.concat([_frame("A", 120, "2026-12-03", 2.0), _frame("B", 20, "2026-12-03", 2.0)])
    out = price_history.merge_history(old, new)
    assert set(out.loc[out.symbol == "A", "close"]) == {2.0}  # no splice of old and new prices
    assert set(out.loc[out.symbol == "B", "close"]) == {1.0}
    assert (out.symbol == "GONE").sum() == 10


def _run_source(monkeypatch, n_symbols):
    syms = [f"S{i}" for i in range(10)]
    monkeypatch.setattr(price_history, "all_tracked_symbols", lambda: syms)
    end = price_history.last_weekday_before(price_history.today_us()).isoformat()
    monkeypatch.setattr(price_history, "_download", lambda s: pd.concat([_frame(x, 5, end) for x in s[:n_symbols]]))
    return asyncio.run(price_history.PriceHistorySource().fetch())


def test_stale_history_is_refreshed_and_survives_restart(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    HistoricalData.use(_frame("S0", 5, "2026-05-11"))
    out = _run_source(monkeypatch, 10)
    assert out["date_range"][1] == price_history.last_weekday_before(price_history.today_us()).isoformat() and "error" not in out
    HistoricalData._df = None
    HistoricalData.load()
    assert HistoricalData.date_range()[1] == price_history.last_weekday_before(price_history.today_us()).isoformat()
    assert historical.active_dir() == base.CACHE_DIR / "history"


def test_thin_download_is_thrown_away(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    HistoricalData.use(_frame("S0", 5, "2026-05-11"))
    out = _run_source(monkeypatch, 5)
    assert "only 5 of 10" in out["error"] and out["date_range"][1] == "2026-05-11"


def test_fresh_history_is_not_downloaded(monkeypatch):
    HistoricalData.use(_frame("S0", 5, price_history.last_weekday_before(price_history.today_us()).isoformat()))
    monkeypatch.setattr(price_history, "_download", lambda s: pytest.fail("downloaded"))
    assert "error" not in asyncio.run(price_history.PriceHistorySource().fetch())


def test_unfinished_bars_are_dropped():
    df = _frame("A", 3, "2026-12-04")
    assert price_history.closed_bars(df, date(2026, 12, 4))["date"].max() == pd.Timestamp("2026-12-03")
    assert price_history.last_weekday_before(date(2026, 12, 7)) == date(2026, 12, 4)


def test_one_current_symbol_does_not_hide_stale_ones(monkeypatch):
    df = pd.concat([_frame("A", 5, "2026-12-03"), _frame("B", 5, "2026-05-11"), _frame("C", 5, "2026-05-11")])
    monkeypatch.setattr(price_history, "all_tracked_symbols", lambda: ["A", "B", "C", "D"])
    assert price_history.typical_end(df) == date(2026, 5, 11)
    assert price_history.stale_symbols(df, date(2026, 12, 4)) == ["B", "C", "D"]


def test_merge_keeps_old_rows_when_the_download_ends_earlier():
    old, new = _frame("A", 100, "2026-12-03"), _frame("A", 100, "2026-11-01", 2.0)
    assert set(price_history.merge_history(old, new)["close"]) == {1.0}


def test_imf_inflation_fills_in_when_fred_has_none(monkeypatch):
    from app.sources import economy_live

    async def fred(client, key, series_id, units="lin"):
        return 3.72 if (series_id, units) == ("CPIAUCSL", "pc1") else None

    async def imf(client, indicator, codes):
        return {c: 9.9 for c in codes} if indicator == "PCPIPCH" else {}

    monkeypatch.setattr(economy_live, "_get_fred_key", lambda: "k")
    monkeypatch.setattr(economy_live, "_fetch_fred_latest", fred)
    monkeypatch.setattr(economy_live, "_fetch_imf_indicator", imf)
    data = asyncio.run(economy_live._build_economy_data())
    assert data["USA"]["Inflation Rate"] == "3.7%"
    assert {data[c]["Inflation Rate"] for c in ("EU", "UK", "Japan", "Australia")} == {"9.9%"}


def test_calendar_flags_follow_the_clock():
    from app.sources.calendar import with_time_flags

    ev = [{"date": "2026-12-03", "time": "10:00"}, {"date": "2026-12-04", "time": "08:30"}, {"date": "2026-12-05", "time": "10:00"}]
    before = with_time_flags(ev, datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc))  # 08:00 in New York
    after = with_time_flags(ev, datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc))
    assert [(e["day_label"], e["is_past"]) for e in before] == [("Today", False), ("Tomorrow", False)]
    assert after[0]["is_past"] is True


def test_analysis_charts_do_not_share_a_layout():
    html = (Path(__file__).parent.parent / "app/templates/pages/analysis.html").read_text()
    assert html.count("Plotly.newPlot(") == 1  # only inside draw(), which empties the box first
    assert len(re.findall(r"var plotlyLayout = freshLayout\(\);", html)) == 5
