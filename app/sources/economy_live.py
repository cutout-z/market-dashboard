"""Economy indicators — live data from FRED + IMF DataMapper API.

Replaces the static DEFAULT_ECONOMY_DATA with:
- FRED: CPI YoY (USA, EU) + Unemployment, monthly
- IMF DataMapper (WEO): GDP $T, GDP Growth, Budget/GDP, Govt Debt/GDP,
  Current Acct/GDP, CPI fallback — all 10 countries, latest available year

Refresh: 6 hours (monthly/annual source data).
On live fetch outage, returns an error payload so BaseSource preserves any prior
cached live data as stale rather than overwriting it with static defaults.
"""

import asyncio
import copy
import json
import os
from datetime import date, timedelta
from pathlib import Path

import httpx

from app.config import ECONOMY_COUNTRIES, ECONOMY_INDICATORS
from app.sources.base import BaseSource, logger
from app.sources.earnings import today_us
from app.sources.economy import DEFAULT_ECONOMY_DATA

# ─── FRED ────────────────────────────────────────────────────────────────────

_OPENBB_SETTINGS = Path.home() / ".openbb_platform" / "user_settings.json"
_FRED_API_KEY = None

FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"


def _get_fred_key() -> str | None:
    global _FRED_API_KEY
    if _FRED_API_KEY:
        return _FRED_API_KEY
    env_key = os.environ.get("FRED_API_KEY")
    if env_key:
        _FRED_API_KEY = env_key
        return _FRED_API_KEY
    try:
        settings = json.loads(_OPENBB_SETTINGS.read_text())
        _FRED_API_KEY = settings.get("credentials", {}).get("fred_api_key")
        return _FRED_API_KEY
    except (OSError, json.JSONDecodeError, KeyError):
        return None


# CPI index levels FRED still updates, turned into change on a year ago. Every other country,
# and these when FRED has nothing recent, takes the IMF annual figure.
FRED_CPI_SERIES = {
    "USA": "CPIAUCSL",
    "EU":  "CP0000EZ19M086NEST",
}

# Harmonised unemployment rate %, monthly (OECD via FRED)
FRED_UNEMPLOYMENT_SERIES = {
    "USA":       "UNRATE",
    "EU":        "LRHUTTTTEZM156S",
    "Germany":   "LRHUTTTTDEM156S",
    "Japan":     "LRHUTTTTJPM156S",
    "UK":        "LRHUTTTTGBM156S",
    "France":    "LRHUTTTTFRM156S",
    "Canada":    "LRHUTTTTCAM156S",
    "Australia": "LRHUTTTTAUM156S",
    # China and India: not in OECD harmonised series
}

# Short-term benchmark rates for Interest Rate column (FRED).
# USA uses DFEDTARL/DFEDTARU target range (fetched separately below to match FedWatch).
# China's INTDSRCNM193N stopped updating in 2025-06 and falls back to reference data.
FRED_US_TARGET_SERIES = ("DFEDTARL", "DFEDTARU")

FRED_RATE_SERIES = {
    "EU":        "ECBDFR",
    "Germany":   "ECBDFR",
    "Japan":     "IR3TIB01JPM156N",
    "India":     "IRSTCI01INM156N",
    "UK":        "IUDSOIA",
    "France":    "ECBDFR",
    "Canada":    "IR3TIB01CAM156N",
    "Australia": "IRSTCI01AUM156N",
}

# ─── IMF DataMapper ───────────────────────────────────────────────────────────

IMF_DATAMAPPER_BASE = "https://www.imf.org/external/datamapper/api/v1"

# Dashboard country → IMF WEO country code
IMF_COUNTRY = {
    "USA":       "USA",
    "China":     "CHN",
    "EU":        "EU",
    "Germany":   "DEU",
    "Japan":     "JPN",
    "India":     "IND",
    "UK":        "GBR",
    "France":    "FRA",
    "Canada":    "CAN",
    "Australia": "AUS",
}

# IMF WEO indicators to fetch
IMF_INDICATORS = {
    "NGDPD":        "GDP ($T)",          # Nominal GDP, USD billions
    "NGDP_RPCH":    "GDP Growth",         # Real GDP growth, %
    "PCPIPCH":      "Inflation Rate",     # CPI inflation, % (annual fallback)
    "GGXCNL_NGDP":  "Budget/GDP",         # Net lending/borrowing % of GDP
    "GGXWDG_NGDP":  "Govt Debt/GDP",      # Gross debt % of GDP
    "BCA_NGDPD":    "Current Acct/GDP",   # Current account % of GDP
}

def _latest_imf_value(values_by_year: dict, max_year: int) -> float | None:
    """Return the value for the latest year <= max_year with a non-None value."""
    eligible = {
        int(y): v for y, v in values_by_year.items()
        if str(y).isdigit() and int(y) <= max_year and v is not None
    }
    if not eligible:
        return None
    return eligible[max(eligible)]


def _fmt_pct(val: float, decimals: int = 1) -> str:
    return f"{val:.{decimals}f}%"


def _fmt_gdp_t(val_billions: float) -> str:
    return f"{val_billions / 1000:.1f}"


# ─── Fetch helpers ────────────────────────────────────────────────────────────

_FRED_RATE_IDS = frozenset(FRED_RATE_SERIES.values()) | frozenset(FRED_US_TARGET_SERIES)


class _DatedValue(float):
    """Float observation carrying its FRED observation date for bound-parity checks."""

    obs_date: str | None

    def __new__(cls, value: float, obs_date: str | None = None):
        obj = super().__new__(cls, value)
        obj.obs_date = obs_date
        return obj


def _today() -> date:
    return today_us()


async def _fetch_fred_latest(
    client: httpx.AsyncClient,
    key: str,
    series_id: str,
    units: str = "lin",
    today: date | None = None,
) -> float | None:
    """Fetch the latest non-missing value from a FRED series.

    Raises on HTTP non-200 or transport errors so callers do not confuse outages
    or rate limits with genuinely stale/empty series. Returns None only on HTTP 200
    when the latest observation is missing a date or older than the staleness cutoff
    (365 days for policy/benchmark rates, 548 days for slower macro series).
    """
    ref_day = today or _today()
    max_age_days = 365 if series_id in _FRED_RATE_IDS else 548
    stale_cutoff = ref_day - timedelta(days=max_age_days)

    resp = await client.get(FRED_BASE, params={
        "series_id": series_id,
        "api_key": key,
        "file_type": "json",
        "sort_order": "desc",
        "units": units,
        "limit": 3,
    })
    if resp.status_code != 200:
        raise RuntimeError(f"FRED {series_id} HTTP {resp.status_code}")
    for obs in resp.json().get("observations", []):
        v = obs.get("value", ".")
        if v == ".":
            continue
        raw_date = obs.get("date")
        if not raw_date:
            logger.debug("FRED %s missing observation date, skipping", series_id)
            return None
        obs_date = date.fromisoformat(raw_date)
        if obs_date < stale_cutoff:
            logger.debug("FRED %s stale (latest: %s), skipping", series_id, obs_date)
            return None
        return _DatedValue(float(v), obs_date=raw_date)
    return None


async def _fetch_imf_indicator(
    client: httpx.AsyncClient,
    indicator: str,
    imf_codes: list[str],
    today: date | None = None,
) -> dict[str, float | None]:
    """Fetch one IMF DataMapper indicator for all countries. Returns {imf_code: value}.

    Raises on HTTP non-200 or transport errors so outages are never mistaken for empty data.
    """
    country_str = "/".join(imf_codes)
    resp = await client.get(
        f"{IMF_DATAMAPPER_BASE}/{indicator}/{country_str}",
        timeout=20,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"IMF DataMapper {indicator} HTTP {resp.status_code}")
    raw = resp.json().get("values", {}).get(indicator, {})
    # Use latest year <= current year - 1 (previous year = most recent full year)
    max_year = (today or _today()).year - 1
    return {
        code: _latest_imf_value(vals, max_year)
        for code, vals in raw.items()
    }


# ─── Main build ──────────────────────────────────────────────────────────────

async def _build_economy_data(today: date | None = None) -> dict:
    """Fetch live data and merge with reference structure.

    Raises on upstream HTTP/transport failures or when FRED/IMF returns zero live data,
    so EconomyLiveSource.fetch() can report an error and BaseSource can keep prior
    cached live data as stale.
    """
    data = copy.deepcopy(DEFAULT_ECONOMY_DATA)

    fred_key = _get_fred_key()
    imf_codes = list(IMF_COUNTRY.values())

    # Build all coroutines to run concurrently
    fred_keys: list[tuple[str, str]] = []    # [(kind, country), ...]
    fred_coros = []
    imf_indicator_list: list[str] = []
    imf_coros = []
    fred_kw = {"today": today} if today is not None else {}
    imf_kw = {"today": today} if today is not None else {}

    async with httpx.AsyncClient(timeout=15) as client:
        if fred_key:
            for country, series_id in FRED_CPI_SERIES.items():
                fred_keys.append(("cpi", country))
                fred_coros.append(_fetch_fred_latest(client, fred_key, series_id, "pc1", **fred_kw))
            for country, series_id in FRED_UNEMPLOYMENT_SERIES.items():
                fred_keys.append(("unemp", country))
                fred_coros.append(_fetch_fred_latest(client, fred_key, series_id, **fred_kw))
            for country, series_id in FRED_RATE_SERIES.items():
                fred_keys.append(("rate", country))
                fred_coros.append(_fetch_fred_latest(client, fred_key, series_id, **fred_kw))
            for bound, series_id in zip(("us_rate_low", "us_rate_high"), FRED_US_TARGET_SERIES):
                fred_keys.append((bound, "USA"))
                fred_coros.append(_fetch_fred_latest(client, fred_key, series_id, **fred_kw))

        for indicator in IMF_INDICATORS:
            imf_indicator_list.append(indicator)
            imf_coros.append(_fetch_imf_indicator(client, indicator, imf_codes, **imf_kw))

        # Run all concurrently
        all_results = await asyncio.gather(*(fred_coros + imf_coros), return_exceptions=True)

    fred_results = all_results[: len(fred_coros)]
    imf_results = all_results[len(fred_coros):]

    fred_errors = [r for r in fred_results if isinstance(r, Exception)]
    imf_errors = [r for r in imf_results if isinstance(r, Exception)]
    if fred_errors or imf_errors:
        sample = (fred_errors + imf_errors)[0]
        raise RuntimeError(
            f"Upstream economy fetch failed ({len(fred_errors)} FRED, {len(imf_errors)} IMF): {sample}"
        )

    fred_live_count = sum(1 for r in fred_results if r is not None)
    imf_live_count = sum(
        1
        for r in imf_results
        if isinstance(r, dict) and any(v is not None for v in r.values())
    )
    if imf_live_count == 0:
        raise RuntimeError("All live IMF economy fetches returned empty")
    if fred_key and fred_live_count == 0:
        raise RuntimeError("All live FRED economy fetches returned empty")

    # Clear FRED-sourced Interest Rate cells so missing/stale series show "—"
    # rather than stale static defaults (China remains reference estimate per footer).
    for country in ("USA", *FRED_RATE_SERIES.keys()):
        if country in data:
            data[country]["Interest Rate"] = "—"

    # ── Merge FRED results ──
    cpi_from_fred = set()
    us_rate_bounds: dict[str, float] = {}
    for (kind, country), result in zip(fred_keys, fred_results):
        if result is None:
            continue
        if country not in data:
            continue
        if kind == "cpi":
            data[country]["Inflation Rate"] = _fmt_pct(result)
            cpi_from_fred.add(country)
        elif kind == "unemp":
            data[country]["Unemployment"] = _fmt_pct(result)
        elif kind == "rate":
            data[country]["Interest Rate"] = _fmt_pct(result, decimals=2)
        elif kind in ("us_rate_low", "us_rate_high"):
            us_rate_bounds[kind] = result

    if "us_rate_low" in us_rate_bounds and "us_rate_high" in us_rate_bounds:
        lo, hi = us_rate_bounds["us_rate_low"], us_rate_bounds["us_rate_high"]
        if isinstance(lo, _DatedValue) or isinstance(hi, _DatedValue):
            lo_date = getattr(lo, "obs_date", None)
            hi_date = getattr(hi, "obs_date", None)
            dates_ok = bool(lo_date) and lo_date == hi_date
        else:
            dates_ok = True
        if lo <= hi and dates_ok:
            data["USA"]["Interest Rate"] = (
                f"{lo:.2f}–{hi:.2f}%" if lo != hi else _fmt_pct(hi, decimals=2)
            )
        else:
            data["USA"]["Interest Rate"] = "—"
    else:
        data["USA"]["Interest Rate"] = "—"

    # ── Merge IMF DataMapper results ──
    for imf_indicator, result in zip(imf_indicator_list, imf_results):
        if isinstance(result, Exception) or not result:
            continue
        country_vals: dict[str, float | None] = result

        for dashboard_country, imf_code in IMF_COUNTRY.items():
            val = country_vals.get(imf_code)
            if val is None or dashboard_country not in data:
                continue

            if imf_indicator == "NGDPD":
                data[dashboard_country]["GDP ($T)"] = _fmt_gdp_t(val)
            elif imf_indicator == "NGDP_RPCH":
                data[dashboard_country]["GDP Growth"] = _fmt_pct(val)
            elif imf_indicator == "PCPIPCH":
                # IMF annual CPI wherever FRED gave no monthly figure
                if dashboard_country not in cpi_from_fred:
                    data[dashboard_country]["Inflation Rate"] = _fmt_pct(val)
            elif imf_indicator == "GGXCNL_NGDP":
                data[dashboard_country]["Budget/GDP"] = _fmt_pct(val)
            elif imf_indicator == "GGXWDG_NGDP":
                data[dashboard_country]["Govt Debt/GDP"] = _fmt_pct(val, decimals=0)
            elif imf_indicator == "BCA_NGDPD":
                data[dashboard_country]["Current Acct/GDP"] = _fmt_pct(val)

    return data


class EconomyLiveSource(BaseSource):
    """Economy table with live FRED monthly + IMF annual data."""
    cache_key = "economy"
    refresh_interval = 21600  # 6 hours

    async def fetch(self) -> dict:
        try:
            data = await _build_economy_data()
        except Exception as e:
            logger.warning("EconomyLiveSource fetch error: %s", e)
            return {
                "countries": [],
                "indicators": [],
                "rows": [],
                "error": str(e),
            }

        rows = []
        for country in ECONOMY_COUNTRIES:
            if country in data:
                row = {"country": country}
                for indicator in ECONOMY_INDICATORS:
                    row[indicator] = data[country].get(indicator, "—")
                rows.append(row)

        return {
            "countries": ECONOMY_COUNTRIES,
            "indicators": ECONOMY_INDICATORS,
            "rows": rows,
        }
