"""Earnings calendar — the next report date of each tracked company, from Yahoo (yfinance).

FMP's market-wide calendar answers HTTP 403 on the free plan, so this covers MAG7_STOCKS only.
"""

import asyncio
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import MAG7_STOCKS
from app.sources.base import BaseSource, logger

MIN_ANSWER_SHARE = 0.5  # fewer companies answering than this is an outage, not a calendar


def today_us() -> date:
    """Today on the US exchanges' calendar; the server may run in another timezone."""
    return datetime.now(ZoneInfo("America/New_York")).date()


def _num(val) -> float | None:
    return val if isinstance(val, (int, float)) and math.isfinite(val) else None


def parse_calendar(symbol: str, name: str, cal: dict, today: date) -> dict | None:
    """One event from yfinance's Ticker.calendar, or None when no upcoming date is known."""
    upcoming = sorted(d for d in cal.get("Earnings Date") or [] if d >= today)
    if not upcoming:
        return None
    eps = _num(cal.get("Earnings Average"))
    return {
        "symbol": symbol,
        "company": name,
        "date": upcoming[0].isoformat(),
        "timing": "",  # Yahoo's calendar has no time of day and no actuals
        "eps_estimate": round(eps, 2) if eps is not None else None,
        "eps_actual": None,
        "revenue_estimate": _num(cal.get("Revenue Average")),
        "revenue_actual": None,
        "reported": False,
    }


def _fetch_calendars() -> list[tuple[str, str, dict]]:
    import yfinance as yf

    out = []
    for stock in MAG7_STOCKS:
        try:
            cal = yf.Ticker(stock["symbol"]).calendar
            if cal:
                out.append((stock["symbol"], stock["name"], cal))
        except Exception as e:
            logger.warning("Earnings date %s error: %s", stock["symbol"], e)
    return out


class EarningsSource(BaseSource):
    cache_key = "earnings"
    refresh_interval = 21600  # 6 hours: report dates rarely move

    async def fetch(self) -> dict:
        calendars = await asyncio.to_thread(_fetch_calendars)
        if len(calendars) < len(MAG7_STOCKS) * MIN_ANSWER_SHARE:
            return {"events": [], "error": f"only {len(calendars)} of {len(MAG7_STOCKS)} companies answered"}
        today = today_us()
        events = [e for e in (parse_calendar(s, n, c, today) for s, n, c in calendars) if e]
        events.sort(key=lambda e: (e["date"], e["symbol"]))
        return {"events": events}

    def _has_real_data(self, data: dict) -> bool:
        return bool(data.get("events"))
