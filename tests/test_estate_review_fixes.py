"""Offline unit tests for data, source-health, and UI fixes."""

import asyncio
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from app import config
from app.sources import base, economy_live, fedwatch, fred, mag7, news, polymarket, price_history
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
    # CME Lumber lists odd months only; December + 12m must snap to Jan (F), not Dec (Z)
    assert config.get_forward_symbol("LBR", "CME", months=12, now=datetime(2026, 12, 23)) == "LBRF28.CME"

    hnrg = config.COMMODITY_LOOKUP["HNRG"]
    assert "ETF" not in hnrg["name"].upper()
    assert "ETF" not in hnrg["benchmark"].upper()
    assert "Hallador" in hnrg["benchmark"]


def test_stale_symbols_ignores_retired_untracked_symbols(monkeypatch):
    df = pd.concat([
        pd.DataFrame({"date": pd.to_datetime(["2026-12-21"]), "symbol": ["LBR=F"], "close": [535.0]}),
        pd.DataFrame({"date": pd.to_datetime(["2025-01-01"]), "symbol": ["LBS=F"], "close": [500.0]}),
    ], ignore_index=True)
    monkeypatch.setattr(price_history, "all_tracked_symbols", lambda: ["LBR=F"])
    assert price_history.stale_symbols(df, date(2026, 12, 23)) == []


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
        return {"USA": 30000.0} if indicator == "NGDPD" else {}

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


def test_partial_us_target_range_not_reported_as_full_range(monkeypatch):
    today = date(2026, 12, 23)
    # DFEDTARU succeeds, DFEDTARL fails -> must not report single bound as "Fed Funds Target Range"
    def handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.params.get("series_id", "")
        if sid == "DFEDTARU":
            return httpx.Response(200, json={"observations": [{"date": today.isoformat(), "value": "4.25"}]})
        return httpx.Response(500, json={})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fred._fetch_fred_series_list(
                c, "k", [config.CENTRAL_BANK_RATES[0]], max_age_days=365, today=today
            )

    out = asyncio.run(run())
    assert out[0]["value"] is None
    assert "range_display" not in out[0]

    # economy_live also refuses a single half-range bound
    async def fake_fred(client, key, series_id, units="lin"):
        return 4.25 if series_id == "DFEDTARU" else None

    async def fake_imf(client, indicator, codes):
        return {"USA": 30000.0} if indicator == "NGDPD" else {}

    monkeypatch.setattr(economy_live, "_get_fred_key", lambda: "test-key")
    monkeypatch.setattr(economy_live, "_fetch_fred_latest", fake_fred)
    monkeypatch.setattr(economy_live, "_fetch_imf_indicator", fake_imf)
    data = asyncio.run(economy_live._build_economy_data())
    # Must show "—" rather than falling back to stale hardcoded "5.25%" or one bound "4.25%"
    assert data["USA"]["Interest Rate"] == "—"


def test_fred_target_range_rejects_mismatched_dates_or_inverted_bounds():
    today = date(2026, 12, 23)

    # Different observation dates on upper vs lower bound -> reject partial mid-release mix
    def handler_date_mismatch(request: httpx.Request) -> httpx.Response:
        sid = request.url.params.get("series_id", "")
        if sid == "DFEDTARU":
            return httpx.Response(200, json={"observations": [{"date": "2026-12-23", "value": "4.00"}]})
        return httpx.Response(200, json={"observations": [{"date": "2026-12-22", "value": "4.00"}]})

    async def run(h):
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await fred._fetch_fred_series_list(
                c, "k", [config.CENTRAL_BANK_RATES[0]], max_age_days=365, today=today
            )

    out_mismatch = asyncio.run(run(handler_date_mismatch))
    assert out_mismatch[0]["value"] is None
    assert out_mismatch[0]["prev_value"] is None
    assert out_mismatch[0]["date"] is None
    assert "range_display" not in out_mismatch[0]

    # Inverted bounds (lower > upper) -> reject
    def handler_inverted(request: httpx.Request) -> httpx.Response:
        sid = request.url.params.get("series_id", "")
        val = "4.00" if sid == "DFEDTARU" else "4.25"
        return httpx.Response(200, json={"observations": [{"date": "2026-12-23", "value": val}]})

    out_inv = asyncio.run(run(handler_inverted))
    assert out_inv[0]["value"] is None
    assert out_inv[0]["date"] is None
    assert "range_display" not in out_inv[0]

    # Missing observation date on both bounds -> reject (None == None must not match)
    def handler_missing_date(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"observations": [{"value": "4.25"}]})

    out_nodate = asyncio.run(run(handler_missing_date))
    assert out_nodate[0]["value"] is None
    assert "range_display" not in out_nodate[0]


def test_economy_live_http_outage_and_parity_checks(monkeypatch):
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(economy_live, "_get_fred_key", lambda: "test-key")
    if hasattr(economy_live, "_today"):
        monkeypatch.setattr(economy_live, "_today", lambda: date(2026, 12, 23))

    def make_client(handler):
        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_async_client(*args, **kwargs)
        return factory

    # Seed a warm live cache
    src = economy_live.EconomyLiveSource()
    good_payload = {
        "countries": ["USA"],
        "indicators": ["Interest Rate"],
        "rows": [{"country": "USA", "Interest Rate": "4.00–4.25%"}],
    }
    src.save_cache(dict(good_payload))
    first_ts = src.get_cached()["_cached_at"]

    # 1. Total HTTP outage (FRED + IMF 500) preserves warm cache as STALE
    monkeypatch.setattr(
        economy_live.httpx,
        "AsyncClient",
        make_client(lambda req: httpx.Response(500, json={})),
    )
    kept = asyncio.run(src.refresh())
    assert kept["rows"][0]["Interest Rate"] == "4.00–4.25%"
    assert kept.get("_stale") is True
    assert kept["_cached_at"] == first_ts

    # 2. FRED-only outage (IMF 200, FRED 500) preserves warm cache as STALE
    def fred_down_imf_ok(req: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(req.url):
            return httpx.Response(500, json={})
        return httpx.Response(200, json={"values": {"NGDPD": {"USA": {"2025": 30000}}}})

    monkeypatch.setattr(economy_live.httpx, "AsyncClient", make_client(fred_down_imf_ok))
    kept_fred = asyncio.run(src.refresh())
    assert kept_fred["rows"][0]["Interest Rate"] == "4.00–4.25%"
    assert kept_fred.get("_stale") is True
    assert kept_fred["_cached_at"] == first_ts

    # 3. IMF-only outage (FRED 200, IMF 500) preserves warm cache as STALE
    def imf_down_fred_ok(req: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(req.url):
            return httpx.Response(200, json={"observations": [{"date": "2026-12-22", "value": "4.00"}]})
        return httpx.Response(500, json={})

    monkeypatch.setattr(economy_live.httpx, "AsyncClient", make_client(imf_down_fred_ok))
    kept_imf = asyncio.run(src.refresh())
    assert kept_imf["rows"][0]["Interest Rate"] == "4.00–4.25%"
    assert kept_imf.get("_stale") is True
    assert kept_imf["_cached_at"] == first_ts

    # 4. Mid-batch FRED HTTP 429 on rate series preserves warm cache as STALE (never wipes to "—")
    def partial_fred_429(req: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(req.url):
            sid = req.url.params.get("series_id", "")
            if sid in ("DFEDTARU", "DFEDTARL", "ECBDFR"):
                return httpx.Response(429, json={})
            return httpx.Response(200, json={"observations": [{"date": "2026-11-01", "value": "3.1"}]})
        return httpx.Response(200, json={"values": {"NGDPD": {"USA": {"2025": 30000}}}})

    monkeypatch.setattr(economy_live.httpx, "AsyncClient", make_client(partial_fred_429))
    kept_429 = asyncio.run(src.refresh())
    assert kept_429["rows"][0]["Interest Rate"] == "4.00–4.25%"
    assert kept_429.get("_stale") is True
    assert kept_429["_cached_at"] == first_ts

    # 5. HTTP 200 edge cases: date mismatch, inverted bounds, 365-day rate staleness, missing newest date
    def parity_handler(req: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(req.url):
            sid = req.url.params.get("series_id", "")
            if sid == "DFEDTARU":
                return httpx.Response(200, json={"observations": [{"date": "2026-12-23", "value": "4.50"}]})
            if sid == "DFEDTARL":
                return httpx.Response(200, json={"observations": [{"date": "2026-12-22", "value": "4.00"}]})
            if sid == "IUDSOIA":
                # 400 days old -> must be rejected by 365-day rate cutoff (would pass 548-day cutoff)
                return httpx.Response(200, json={"observations": [{"date": "2025-11-18", "value": "4.75"}]})
            if sid == "ECBDFR":
                # Newest non-dot obs missing "date" -> must reject immediately, not fall through to older row
                return httpx.Response(200, json={"observations": [
                    {"value": "3.00"},
                    {"date": "2026-12-01", "value": "2.50"},
                ]})
            if sid == "CPIAUCSL":
                return httpx.Response(200, json={"observations": [{"date": "2025-11-18", "value": "3.1"}]})
            return httpx.Response(200, json={"observations": []})
        return httpx.Response(200, json={"values": {"NGDPD": {"USA": {"2025": 30000}}}})

    monkeypatch.setattr(economy_live.httpx, "AsyncClient", make_client(parity_handler))
    data = asyncio.run(economy_live._build_economy_data())
    assert data["USA"]["Interest Rate"] == "—"   # date mismatch rejected
    assert data["UK"]["Interest Rate"] == "—"    # 400-day rate rejected by 365-day cutoff
    assert data["EU"]["Interest Rate"] == "—"    # newest undated obs rejected, not skipped to 2.50%
    assert data["USA"]["Inflation Rate"] == "3.1%"  # 400-day CPI still within 548-day cutoff

    # 6. Inverted US target bounds (same date, lower > upper) -> rejected to "—"
    def inverted_handler(req: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(req.url):
            sid = req.url.params.get("series_id", "")
            if sid == "DFEDTARU":
                return httpx.Response(200, json={"observations": [{"date": "2026-12-23", "value": "4.00"}]})
            if sid == "DFEDTARL":
                return httpx.Response(200, json={"observations": [{"date": "2026-12-23", "value": "4.25"}]})
            return httpx.Response(200, json={"observations": []})
        return httpx.Response(200, json={"values": {"NGDPD": {"USA": {"2025": 30000}}}})

    monkeypatch.setattr(economy_live.httpx, "AsyncClient", make_client(inverted_handler))
    data_inv = asyncio.run(economy_live._build_economy_data())
    assert data_inv["USA"]["Interest Rate"] == "—"


def test_economy_partial_renders_cold_cache_error_state(client):
    (base.CACHE_DIR / "economy.json").write_text(json.dumps({
        "countries": [], "indicators": [], "rows": [], "error": "Upstream economy fetch failed",
    }))
    body = client.get("/partials/economy").text
    assert "No data available" in body
    assert "Upstream economy fetch failed" in body


def test_economy_partial_renders_target_range_and_benchmark_heading(client):
    (base.CACHE_DIR / "economy.json").write_text(json.dumps({
        "countries": ["USA", "Japan"],
        "indicators": ["Interest Rate", "Inflation Rate"],
        "rows": [
            {"country": "USA", "Interest Rate": "4.00–4.25%", "Inflation Rate": "2.4%"},
            {"country": "Japan", "Interest Rate": "0.50%", "Inflation Rate": "-3.5%"},
        ],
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
    # Negative deflation "-3.5%" must preserve minus sign -> green tint (not +3.5 amber)
    neg_idx = body.index("-3.5%")
    neg_span = body[max(0, neg_idx - 160):neg_idx]
    assert "rgba(34, 197, 94, 0.15)" in neg_span
    assert "rgba(251, 191, 36, 0.15)" not in neg_span


# ─── Polymarket JSON-encoded outcomePrices & multi-market leader selection ───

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
            "title": "Republican Presidential Nominee 2028",
            "slug": "gop-nominee-2028",
            "volume": 2500000,
            "liquidity": 500000,
            "markets": [
                {"groupItemTitle": "Candidate A", "outcomePrices": '["0.0075", "0.9925"]', "closed": False, "active": True, "archived": False},
                {"groupItemTitle": "Other", "outcomePrices": '["0.5", "0.5"]', "closed": False, "active": False, "archived": False},
                {"groupItemTitle": "Archived Candidate", "outcomePrices": '["0.49", "0.51"]', "closed": False, "active": False, "archived": True},
                {"groupItemTitle": "Candidate B", "outcomePrices": '["0.2915", "0.7085"]', "closed": False, "active": True, "archived": False},
                {"groupItemTitle": "Candidate C", "outcomePrices": '["0.2095", "0.7905"]', "closed": False, "active": True, "archived": False},
                {"groupItemTitle": "Settled Option", "outcomePrices": '["1", "0"]', "closed": True, "active": True, "archived": False},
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
    assert items[0]["top_outcomes"] == []

    # Multi-market event selects highest-probability LIVE outcome, excludes inactive/archived placeholders,
    # and reports active outcome count rather than raw total slot count.
    assert items[1]["leading_outcome"] == "Candidate B"
    assert (items[1]["odds_yes"], items[1]["odds_no"]) == (29.1, 70.9)
    assert items[1]["num_markets"] == 3
    assert [o["label"] for o in items[1]["top_outcomes"]] == ["Candidate B", "Candidate C", "Candidate A"]
    assert (items[2]["odds_yes"], items[2]["odds_no"]) == (72.0, 28.0)

    (base.CACHE_DIR / "polymarket_events.json").write_text(json.dumps(parsed))
    body = client.get("/partials/polymarket").text
    assert "14.1%" in body and "85.9%" in body
    assert "Candidate B" in body and "29.1%" in body
    assert "Candidate C" in body and "20.9%" in body
    assert "3 active outcomes" in body
    # Multi-market card must not render placeholders, archived duplicates, or bare YES/NO
    gop_card = body[body.index("Republican Presidential Nominee 2028"):body.index("Legacy list outcomePrices")]
    assert "Other" not in gop_card
    assert "Archived Candidate" not in gop_card
    assert "YES" not in gop_card
    assert "NO" not in gop_card


def test_polymarket_closed_fallback_and_unlabelled_multimarket(client):
    raw = [
        {
            "title": "Closed-only multi-market",
            "slug": "closed-only",
            "volume": 50000,
            "markets": [
                {"groupItemTitle": "Option X", "outcomePrices": '["0.80", "0.20"]', "closed": True, "active": False},
                {"groupItemTitle": "Option Y", "outcomePrices": '["0.20", "0.80"]', "closed": True, "active": False},
            ],
        },
        {
            "title": "Unlabelled multi-market",
            "slug": "unlabelled-multi",
            "volume": 10000,
            "markets": [
                {"outcomePrices": '["0.60", "0.40"]', "closed": False, "active": True},
                {"outcomePrices": '["0.40", "0.60"]', "closed": False, "active": True},
            ],
        },
        {
            "title": "Partially unlabelled multi-market",
            "slug": "partial-unlabelled",
            "volume": 20000,
            "markets": [
                {"outcomePrices": '["0.85", "0.15"]', "closed": False, "active": True},
                {"groupItemTitle": "First Labelled", "outcomePrices": '["0.10", "0.90"]', "closed": False, "active": True},
                {"groupItemTitle": "Second Labelled", "outcomePrices": '["0.05", "0.95"]', "closed": False, "active": True},
                {"groupItemTitle": "Third Labelled", "outcomePrices": '["0.02", "0.98"]', "closed": False, "active": True},
            ],
        },
        {
            "title": "Unpriced multi-market with archived slots",
            "slug": "unpriced-multi",
            "volume": 5000,
            "markets": [
                {"groupItemTitle": "Live Unpriced", "outcomePrices": None, "closed": False, "active": True},
                {"groupItemTitle": "Closed Slot", "outcomePrices": None, "closed": True, "active": False},
                {"groupItemTitle": "Archived Slot", "outcomePrices": None, "closed": False, "active": False, "archived": True},
            ],
        },
    ]
    parsed = polymarket.PolymarketSource()._parse_events(raw)
    assert parsed["items"][0]["active_outcomes"] is False
    assert parsed["items"][1]["is_multi_market"] is True
    # Partially unlabelled event keeps top 3 labelled outcomes, aligns odds_yes to top_outcomes[0],
    # and counts only labelled outcomes (excluding unlabelled placeholders)
    partial = parsed["items"][2]
    assert [o["label"] for o in partial["top_outcomes"]] == ["First Labelled", "Second Labelled", "Third Labelled"]
    assert partial["leading_outcome"] == "First Labelled"
    assert partial["odds_yes"] == 10.0
    assert partial["num_markets"] == 3
    # Unpriced event with 1 live + closed/archived marks active_outcomes=True and counts only live_markets
    assert parsed["items"][3]["num_markets"] == 1
    assert parsed["items"][3]["active_outcomes"] is True

    (base.CACHE_DIR / "polymarket_events.json").write_text(json.dumps(parsed))
    body = client.get("/partials/polymarket").text
    closed_card = body[body.index("Closed-only multi-market"):body.index("Unlabelled multi-market")]
    assert "2 outcomes" in closed_card
    assert "active outcome" not in closed_card
    unlabelled_card = body[body.index("Unlabelled multi-market"):body.index("Partially unlabelled multi-market")]
    assert "YES" not in unlabelled_card
    assert "NO" not in unlabelled_card
    partial_card = body[body.index("Partially unlabelled multi-market"):body.index("Unpriced multi-market")]
    assert "width: 10.0%" in partial_card
    assert "width: 85.0%" not in partial_card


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
      <item>
        <title>Undated headline</title>
        <link>https://example.com/undated</link>
        <source>Wire D</source>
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
        "Undated headline",
    ]
    assert items[0]["published_display"] == "21 Dec 2026, 18:30 UTC"
    # Keep raw RFC 2822 timestamp intact for downstream parsers
    assert items[0]["timestamp"] == "Mon, 21 Dec 2026 18:30:00 GMT"
    # Missing pubDate must stay empty (never fabricated as now) and sort last
    assert items[-1]["timestamp"] == ""
    assert items[-1]["published_display"] == ""

    (base.CACHE_DIR / "news_alerts.json").write_text(json.dumps({"items": items}))
    body = client.get("/partials/news-feed").text
    assert "21 Dec 2026, 18:30 UTC" in body
    assert body.index("Newest December headline") < body.index("Old September headline")


# ─── FOMC schedule future guard ───

def test_fomc_schedule_has_at_least_two_upcoming_meetings():
    today = today_us().isoformat()
    dates = getattr(fedwatch, "FOMC_DATES", getattr(fedwatch, "FOMC_DATES_2025_2026", []))
    assert "2027-10-27" not in dates  # strategy-only meeting with no rate decision
    upcoming = [d for d in dates if d >= today]
    assert len(upcoming) >= 2, (
        f"Fewer than 2 upcoming FOMC meetings remain ({upcoming}); "
        "update FOMC_DATES in app/sources/fedwatch.py with the latest Federal Reserve calendar."
    )


# ─── Commodity research notes path (dynamic env, ~/Vaults discovery & legacy aliases) ───

def test_commodity_notes_dir_uses_env_and_generic_default(monkeypatch, tmp_path, client):
    monkeypatch.delenv("COMMODITY_NOTES_DIR", raising=False)
    monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)
    monkeypatch.delenv("OBSIDIAN_VAULT_NAME", raising=False)

    assert hasattr(config, "resolve_commodity_notes_dir")
    default_dir = config.resolve_commodity_notes_dir()
    assert "iCloud" not in str(default_dir)
    assert "Mobile Documents" not in str(default_dir)
    assert default_dir.is_relative_to(Path.home())

    # Nested ~/Vaults/<vault>/Commodities discovery works without hardcoding a vault name
    fake_home = tmp_path / "home"
    nested = fake_home / "Vaults" / "my-notes" / "Commodities"
    nested.mkdir(parents=True)
    (nested / "GC=F — Gold.md").write_text("---\nticker: GC=F\n---\n## Thesis\nGold hedge\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert config.resolve_commodity_notes_dir() == nested

    # Dynamic runtime env override reaches the route and populates the panel & Obsidian link (including custom folder name)
    custom = tmp_path / "custom-notes" / "MetalNotes"
    custom.mkdir(parents=True)
    (custom / "GC=F — Gold.md").write_text("---\nticker: GC=F\n---\n## Overview\nUNIQUE_GOLD_OVERVIEW\n", encoding="utf-8")
    (custom / "ZN=F — Zinc.md").write_text("---\nticker: ZINC.L\n---\n## Overview\nUNIQUE_ZINC_OVERVIEW\n", encoding="utf-8")
    (custom / "LBS=F — Lumber.md").write_text("---\nticker: LBR=F\n---\n## Overview\nUNIQUE_LUMBER_OVERVIEW\n", encoding="utf-8")
    (custom / "HNRG — Coal (ETF).md").write_text("---\nticker: HNRG\n---\n## Overview\nUNIQUE_COAL_OVERVIEW\n", encoding="utf-8")
    (custom / "PICK — Iron Ore Mining (ETF).md").write_text("---\nticker: PICK\n---\n## Overview\nUNIQUE_PICK_OVERVIEW\n", encoding="utf-8")

    monkeypatch.setenv("COMMODITY_NOTES_DIR", str(custom))
    assert config.resolve_commodity_notes_dir() == custom

    resp = client.get("/partials/commodity-research?symbol=GC=F")
    assert resp.status_code == 200
    assert "UNIQUE_GOLD_OVERVIEW" in resp.text
    assert "obsidian://open?vault=custom-notes&amp;file=MetalNotes%2F" in resp.text

    # Renamed/slash-named commodities still resolve their legacy alias notes and link to the real note file
    for sym, expected_body, expected_uri_frag in [
        ("ZINC.L", "UNIQUE_ZINC_OVERVIEW", "ZN%3DF"),
        ("LBR=F", "UNIQUE_LUMBER_OVERVIEW", "LBS%3DF"),
        ("HNRG", "UNIQUE_COAL_OVERVIEW", "Coal%20%28ETF%29"),
        ("PICK", "UNIQUE_PICK_OVERVIEW", "Iron%20Ore%20Mining"),
    ]:
        r = client.get(f"/partials/commodity-research?symbol={sym}")
        assert r.status_code == 200
        assert expected_body in r.text
        assert "Research note not yet populated." not in r.text
        assert expected_uri_frag in r.text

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

    # Cold-cache error records success=False in telemetry
    logged = []
    import data_quality.collector as collector
    orig_log = collector.log_event

    def capture_log(source, success, elapsed_ms, has_data, error_msg):
        logged.append((source, success, error_msg))
        return orig_log(source, success, elapsed_ms, has_data, error_msg)

    class ColdErrorSource(base.BaseSource):
        cache_key = "cold_err_test"
        refresh_interval = 60

        async def fetch(self) -> dict:
            return {"items": [], "error": "HTTP 429"}

    collector.log_event = capture_log
    try:
        asyncio.run(ColdErrorSource().refresh())
    finally:
        collector.log_event = orig_log
    assert logged and logged[-1][1] is False and logged[-1][2] == "HTTP 429"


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
    assert "stale" not in body.lower()

    # Fresh BTC-USD + stale equity/macro must NOT mask stale strategies in the header,
    # and fresh ^GSPC + stale ^VIX must NOT mask stale inputs inside multi-symbol strategies.
    stale_end = today_us() - timedelta(days=20)
    stale_dates = pd.bdate_range(end=stale_end, periods=400)
    mixed_frames = []
    for i, sym in enumerate(symbols):
        sym_dates = dates if sym in ("BTC-USD", "^GSPC") else stale_dates
        closes = [(100.0 + i * 10.0) * (1.0 + 0.0005 * idx) for idx in range(len(sym_dates))]
        mixed_frames.append(pd.DataFrame({"date": sym_dates, "symbol": sym, "close": closes}))
    HistoricalData.use(pd.concat(mixed_frames, ignore_index=True))
    mixed_body = client.get("/partials/signals").text
    stale_date_str = str(stale_dates[-1].date())
    assert f"History as of {stale_date_str}" in mixed_body
    assert "STALE" in mixed_body
    # VIXTermStructure uses ^VIX (stale) + ^GSPC (fresh) -> its card must carry the stale date
    vix_idx = mixed_body.index("VIXTermStructure")
    vix_card = mixed_body[vix_idx:vix_idx + 900]
    assert stale_date_str in vix_card
    assert "stale" in vix_card.lower()
