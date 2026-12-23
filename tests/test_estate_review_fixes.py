"""Offline unit tests for data, source-health, and UI fixes."""

import asyncio
import json
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from app import config
from app.sources import base, economy_live, fedwatch, fred, mag7, news, polymarket
from app.sources.earnings import today_us
from app.sources.historical import HistoricalData


# ─── Mag 7 / CHAT ETF YTD return ───

def test_chat_etf_ytd_return_not_multiplied_by_100(monkeypatch):
    fake_ticker = SimpleNamespace(
        info={
            "regularMarketPrice": 52.34,
            "totalAssets": 850_000_000,
            "ytdReturn": 16.65887,  # yfinance returns percentage points, not decimal ratio
            "fiftyTwoWeekLow": 31.0,
            "fiftyTwoWeekHigh": 55.0,
        }
    )
    monkeypatch.setattr(mag7.yf, "Ticker", lambda sym: fake_ticker)
    src = mag7.Mag7Source()
    monkeypatch.setattr(src, "_fetch_chat_holdings", lambda: [])

    chat = src._fetch_chat_etf()
    assert chat["ytd_return"] == 16.66
    assert chat["ytd_return"] < 100


# ─── Commodities: Zinc, Lumber, Hallador Energy ───

def test_zinc_not_mapped_to_10y_tnote_future():
    assert "ZN=F" not in config.COMMODITY_LOOKUP
    base_metals = config.COMMODITIES["Base (Industrial) Metals"]["items"]
    symbols = {item["symbol"]: item for item in base_metals}
    assert "ZN=F" not in symbols
    assert "ZINC.L" in symbols
    assert "Zinc" in symbols["ZINC.L"]["name"]
    # ZN=F remains in Interest Rates futures as 10-Year T-Note
    rate_syms = {item["symbol"] for item in config.FUTURES["Interest Rates"]}
    assert "ZN=F" in rate_syms


def test_delisted_lumber_replaced_and_hnrg_not_etf():
    assert "LBS=F" not in config.COMMODITY_LOOKUP
    assert "LBS=F" not in config.COMMODITY_FORWARD_MAP
    assert "LBR=F" in config.COMMODITY_LOOKUP
    assert config.COMMODITY_FORWARD_MAP.get("LBR=F") == ("LBR", "CME")

    hnrg = config.COMMODITY_LOOKUP["HNRG"]
    assert "ETF" not in hnrg["name"].upper()
    assert "ETF" not in hnrg["benchmark"].upper()
    assert "Hallador" in hnrg["benchmark"]


# ─── Economy policy & benchmark rates ───

def test_economy_us_rate_uses_target_range_and_no_stale_china_series(monkeypatch):
    rates = {
        "DFEDTARL": 4.00,
        "DFEDTARU": 4.25,
        "FEDFUNDS": 3.88,
        "ECBDFR": 2.50,
        "IUDSOIA": 3.99,
    }

    async def fake_fred(client, key, series_id, units="lin"):
        return rates.get(series_id)

    async def fake_imf(client, indicator, codes):
        return {}

    monkeypatch.setattr(economy_live, "_get_fred_key", lambda: "test-key")
    monkeypatch.setattr(economy_live, "_fetch_fred_latest", fake_fred)
    monkeypatch.setattr(economy_live, "_fetch_imf_indicator", fake_imf)

    data = asyncio.run(economy_live._build_economy_data())
    assert data["USA"]["Interest Rate"] == "4.00–4.25%"
    assert "INTDSRCNM193N" not in economy_live.FRED_RATE_SERIES.values()


def test_central_bank_rates_config_labels_accurate_and_us_uses_target_range():
    by_country = {r["country"]: r for r in config.CENTRAL_BANK_RATES}
    assert by_country["USA"]["series_id"] == "DFEDTARU"
    assert by_country["USA"].get("lower_series_id") == "DFEDTARL"
    assert "China" not in by_country

    # Money-market / interbank proxies must not be mislabelled as central bank policy rates
    proxies = {
        "UK": "IUDSOIA",
        "Japan": "IR3TIB01JPM156N",
        "Australia": "IRSTCI01AUM156N",
        "Canada": "IR3TIB01CAM156N",
        "India": "IRSTCI01INM156N",
    }
    forbidden_banks = {"Bank of England", "Bank of Japan", "RBA", "Bank of Canada", "RBI"}
    for country, expected_sid in proxies.items():
        entry = by_country[country]
        assert entry["series_id"] == expected_sid
        assert entry["bank"] not in forbidden_banks
        assert entry["name"] not in {"BoE Bank Rate", "Policy Rate"}


def test_fred_economy_fetches_us_range_and_skips_stale_rates(monkeypatch):
    today = date.today().isoformat()
    responses = {
        "DFEDTARU": [{"date": today, "value": "4.25"}, {"date": "2026-11-01", "value": "4.00"}],
        "DFEDTARL": [{"date": today, "value": "4.00"}, {"date": "2026-11-01", "value": "3.75"}],
        "ECBDFR": [{"date": today, "value": "2.50"}, {"date": "2026-11-01", "value": "2.50"}],
        "IUDSOIA": [{"date": "2024-01-01", "value": "5.20"}],  # stale > 365 days
    }

    def handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.params.get("series_id", "")
        return httpx.Response(200, json={"observations": responses.get(sid, [])})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred._fetch_fred_series_list(c, "k", config.CENTRAL_BANK_RATES, max_age_days=365)

    out = asyncio.run(run())
    by_country = {r["country"]: r for r in out}
    assert by_country["USA"]["value"] == 4.25
    assert by_country["USA"]["lower_value"] == 4.0
    assert by_country["USA"]["range_display"] == "4.00–4.25%"
    assert by_country["UK"]["value"] is None


def test_economy_partial_renders_target_range_and_benchmark_heading(client):
    (base.CACHE_DIR / "economy.json").write_text(json.dumps({
        "countries": ["USA"],
        "indicators": ["Interest Rate"],
        "rows": [{"country": "USA", "Interest Rate": "4.00–4.25%"}],
    }))
    (base.CACHE_DIR / "fred_economy.json").write_text(json.dumps({
        "indicators": [],
        "nowcasts": [],
        "cb_rates": [
            {
                "series_id": "DFEDTARU",
                "name": "Fed Funds Target Range",
                "country": "USA",
                "bank": "Federal Reserve",
                "value": 4.25,
                "lower_value": 4.00,
                "range_display": "4.00–4.25%",
                "change": 0.0,
                "date": "2026-12-22",
            },
            {
                "series_id": "IUDSOIA",
                "name": "SONIA Overnight",
                "country": "UK",
                "bank": "UK Money Market",
                "value": 3.99,
                "change": 0.01,
                "date": "2026-12-18",
            },
        ],
    }))
    body = client.get("/partials/economy").text
    assert "Policy &amp; Short-Term Benchmark Rates" in body
    assert "4.00–4.25%" in body
    assert "SONIA Overnight" in body
    # Range string 4.00–4.25% parses upper bound (>3%) -> amber tint, not green
    assert "rgba(251, 191, 36, 0.15)" in body


# ─── Polymarket JSON-encoded outcomePrices ───

def test_polymarket_parses_json_encoded_outcome_prices(client):
    raw = [
        {
            "title": "Binary event with JSON string prices",
            "slug": "binary-json",
            "volume": 500000,
            "liquidity": 100000,
            "markets": [{"outcomePrices": '["0.141", "0.859"]', "closed": False}],
        },
        {
            "title": "Multi-market event with null first market",
            "slug": "multi-null-first",
            "volume": 250000,
            "liquidity": 50000,
            "markets": [
                {"outcomePrices": None, "closed": True},
                {"outcomePrices": '["0.625", "0.375"]', "closed": False},
            ],
        },
        {
            "title": "Legacy list outcomePrices",
            "slug": "legacy-list",
            "volume": 100000,
            "liquidity": 25000,
            "markets": [{"outcomePrices": [0.72, 0.28], "closed": False}],
        },
    ]

    parsed = polymarket.PolymarketSource()._parse_events(raw)
    items = parsed["items"]
    assert (items[0]["odds_yes"], items[0]["odds_no"]) == (14.1, 85.9)
    assert (items[1]["odds_yes"], items[1]["odds_no"]) == (62.5, 37.5)
    assert (items[2]["odds_yes"], items[2]["odds_no"]) == (72.0, 28.0)

    (base.CACHE_DIR / "polymarket_events.json").write_text(json.dumps(parsed))
    body = client.get("/partials/polymarket").text
    assert "14.1%" in body and "85.9%" in body
    assert "62.5%" in body and "37.5%" in body


# ─── News sorting and date display ───

def test_news_sorted_by_parsed_timestamp_and_displays_date(monkeypatch, client):
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Old September headline</title>
        <link>https://example.com/old</link>
        <pubDate>Wed, 09 Sep 2026 10:00:00 GMT</pubDate>
        <source>Wire A</source>
      </item>
      <item>
        <title>Mid December headline</title>
        <link>https://example.com/mid</link>
        <pubDate>Tue, 15 Dec 2026 08:00:00 GMT</pubDate>
        <source>Wire B</source>
      </item>
      <item>
        <title>Newest December headline</title>
        <link>https://example.com/new</link>
        <pubDate>Mon, 21 Dec 2026 18:30:00 GMT</pubDate>
        <source>Wire C</source>
      </item>
    </channel></rss>"""

    monkeypatch.setattr(news, "GOOGLE_NEWS_QUERIES", ["test"])

    real_async_client = httpx.AsyncClient

    def mock_async_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(lambda req: httpx.Response(200, text=rss_xml))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(news.httpx, "AsyncClient", mock_async_client)

    items = asyncio.run(news.NewsSource()._fetch_google_news())
    assert [it["headline"] for it in items] == [
        "Newest December headline",
        "Mid December headline",
        "Old September headline",
    ]
    assert items[0]["published_display"] == "21 Dec 2026, 18:30 UTC"
    # Keep raw RFC 2822 timestamp intact for downstream parsers
    assert items[0]["timestamp"] == "Mon, 21 Dec 2026 18:30:00 GMT"

    (base.CACHE_DIR / "news_alerts.json").write_text(json.dumps({"items": items}))
    body = client.get("/partials/news-feed").text
    assert "21 Dec 2026, 18:30 UTC" in body
    assert body.index("Newest December headline") < body.index("Old September headline")


# ─── FOMC schedule future guard ───

def test_fomc_schedule_has_at_least_two_upcoming_meetings():
    today = date.today().isoformat()
    dates = getattr(fedwatch, "FOMC_DATES", getattr(fedwatch, "FOMC_DATES_2025_2026", []))
    upcoming = [d for d in dates if d >= today]
    assert len(upcoming) >= 2, (
        f"Fewer than 2 upcoming FOMC meetings remain ({upcoming}); "
        "update FOMC_DATES in app/sources/fedwatch.py with the latest Federal Reserve calendar."
    )


# ─── Commodity research notes path (env + public-safe default) ───

def test_commodity_notes_dir_uses_env_and_generic_default(monkeypatch, tmp_path, client):
    monkeypatch.delenv("COMMODITY_NOTES_DIR", raising=False)
    monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)

    assert hasattr(config, "resolve_commodity_notes_dir")
    default_dir = config.resolve_commodity_notes_dir()
    assert "iCloud" not in str(default_dir)
    assert "Mobile Documents" not in str(default_dir)
    assert default_dir.is_relative_to(Path.home())

    custom = tmp_path / "custom-notes" / "Commodities"
    monkeypatch.setenv("COMMODITY_NOTES_DIR", str(custom))
    assert config.resolve_commodity_notes_dir() == custom

    # Commodity research partial derives the vault name from COMMODITY_NOTES_DIR (or OBSIDIAN_VAULT_NAME)
    resp = client.get("/partials/commodity-research?symbol=GC=F")
    assert resp.status_code == 200
    assert "obsidian://open?vault=vault&" in resp.text

    monkeypatch.setenv("OBSIDIAN_VAULT_NAME", "CustomNotes")
    resp2 = client.get("/partials/commodity-research?symbol=GC=F")
    assert "obsidian://open?vault=CustomNotes&" in resp2.text


# ─── Reused fallback cache surfaces as STALE + footer /health link ───

def test_reused_fallback_cache_marks_stale_without_advancing_timestamp():
    class FlakySource(base.BaseSource):
        cache_key = "economic_calendar"
        refresh_interval = 3600
        mode = "ok"

        async def fetch(self) -> dict:
            if self.mode == "ok":
                return {"events": [{"title": "CPI"}]}
            if self.mode == "empty":
                return {"events": [], "error": "HTTP 429"}
            raise RuntimeError("upstream timeout")

    src = FlakySource()
    asyncio.run(src.refresh())
    first_cached = src.get_cached()
    assert first_cached is not None and not first_cached.get("_stale")
    first_ts = first_cached["_cached_at"]

    # Empty fetch reuses prior cache, marks it stale, and preserves _cached_at
    src.mode = "empty"
    kept = asyncio.run(src.refresh())
    assert kept["events"] == [{"title": "CPI"}]
    assert kept.get("_stale") is True
    assert kept.get("_stale_reason") == "HTTP 429"
    assert kept["_cached_at"] == first_ts
    assert src.get_cached().get("_stale") is True

    # Recovery clears _stale
    src.mode = "ok"
    asyncio.run(src.refresh())
    recovered = src.get_cached()
    assert not recovered.get("_stale")
    assert "_stale_reason" not in recovered

    # Exception during refresh also marks kept cache stale
    src.mode = "raise"
    kept_exc = asyncio.run(src.refresh())
    assert kept_exc.get("_stale") is True
    assert "upstream timeout" in kept_exc.get("_stale_reason", "")


def test_source_health_partial_renders_reused_cache_as_stale(client):
    # Write a fresh-aged cache flagged as reused fallback (_stale=True)
    (base.CACHE_DIR / "economic_calendar.json").write_text(json.dumps({
        "events": [{"title": "CPI"}],
        "_cached_at": time.time() - 5,
        "_stale": True,
        "_stale_reason": "HTTP 429",
    }))
    health_html = client.get("/partials/source-health").text
    row_start = health_html.index("economic_calendar")
    row_end = health_html.index("</tr>", row_start)
    row_html = health_html[row_start:row_end]
    assert ">STALE<" in row_html
    assert ">FRESH<" not in row_html
    assert "HTTP 429" in row_html


def test_footer_source_health_links_to_health_page(client):
    body = client.get("/").text
    assert 'href="/health"' in body
    assert 'href="/api/sources"' not in body


# ─── Signals uses refreshed HistoricalData and labels age ───

def test_signals_uses_refreshed_history_and_labels_age(client):
    ref_day = today_us() - timedelta(days=1)
    dates = pd.bdate_range(end=ref_day, periods=400)
    symbols = ["BTC-USD", "DX-Y.NYB", "GC=F", "HG=F", "^GSPC", "^VIX", "^VIX3M"]
    frames = []
    for i, sym in enumerate(symbols):
        base_price = 100.0 + i * 10.0
        closes = [base_price * (1.0 + 0.0005 * idx) for idx in range(len(dates))]
        frames.append(pd.DataFrame({"date": dates, "symbol": sym, "close": closes}))
    HistoricalData.use(pd.concat(frames, ignore_index=True))

    body = client.get("/partials/signals").text
    expected_date = str(dates[-1].date())
    assert f"As of {expected_date}" in body
    assert f"History as of {expected_date}" in body
    assert "STALE" not in body

    # Stale history (>7 days old) is explicitly marked stale
    stale_end = today_us() - timedelta(days=20)
    stale_dates = pd.bdate_range(end=stale_end, periods=400)
    stale_frames = [
        pd.DataFrame({"date": stale_dates, "symbol": sym, "close": [100.0 + 0.1 * j for j in range(len(stale_dates))]})
        for sym in symbols
    ]
    HistoricalData.use(pd.concat(stale_frames, ignore_index=True))
    stale_body = client.get("/partials/signals").text
    assert "STALE" in stale_body
