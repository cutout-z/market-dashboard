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


NEW_YORK = ZoneInfo("America/New_York")


def today_us() -> date:
    """Today on the US exchanges' calendar; the server may run in another timezone."""
    return datetime.now(NEW_YORK).date()


def _num(val) -> float | None:
    return val if isinstance(val, (int, float)) and math.isfinite(val) else None


def parse_info(symbol: str, name: str, info: dict, eps: float | None, revenue: float | None,
               today: date) -> dict | None:
    """One event from yfinance's Ticker.info, or None when no upcoming date is known.

    The raw timestamp, not Ticker.calendar's date: yfinance makes that date in the host's own
    timezone, so a server in Asia showed after-close reports a day late.
    """
    stamp = _num(info.get("earningsTimestampStart"))
    if stamp is None:
        return None
    when = datetime.fromtimestamp(stamp, NEW_YORK)
    if when.date() < today:
        return None
    eps, revenue = _num(eps), _num(revenue)
    estimated = info.get("isEarningsDateEstimate") is not False
    return {
        "symbol": symbol,
        "company": name,
        "date": when.date().isoformat(),
        "timing": "DATE EST." if estimated else "AMC" if when.hour >= 16 else "BMO" if when.hour < 10 else "",
        "eps_estimate": round(eps, 2) if eps is not None else None,
        "eps_actual": None,  # this source has no actuals
        "revenue_estimate": revenue,
        "revenue_actual": None,
        "reported": False,
    }


def _fetch_infos() -> list[tuple[str, str, dict, float | None, float | None]]:
    import yfinance as yf

    out = []
    for stock in MAG7_STOCKS:
        try:
            ticker = yf.Ticker(stock["symbol"])
            info = ticker.info
            if info.get("earningsTimestampStart"):
                cal = ticker.calendar or {}
                out.append((stock["symbol"], stock["name"], info, cal.get("Earnings Average"), cal.get("Revenue Average")))
        except Exception as e:
            logger.warning("Earnings date %s error: %s", stock["symbol"], e)
    return out


class EarningsSource(BaseSource):
    cache_key = "earnings"
    refresh_interval = 21600  # 6 hours: report dates rarely move

    async def fetch(self) -> dict:
        infos = await asyncio.to_thread(_fetch_infos)
        if len(infos) < len(MAG7_STOCKS) * MIN_ANSWER_SHARE:
            return {"events": [], "error": f"only {len(infos)} of {len(MAG7_STOCKS)} companies answered"}
        today = today_us()
        events = [ev for ev in (parse_info(*row, today) for row in infos) if ev]
        events.sort(key=lambda e: (e["date"], e["symbol"]))
        return {"events": events}

    def _has_real_data(self, data: dict) -> bool:
        return bool(data.get("events"))
