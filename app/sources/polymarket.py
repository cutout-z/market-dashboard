"""Polymarket prediction market data via direct API.

Handles DNS resolution issues (Tailscale DNS can't resolve gamma-api.polymarket.com)
by falling back to curl with --resolve flag for proper SNI + IP override.
"""

import asyncio
import json

import httpx

from app.config import POLYMARKET_EVENT_LIMIT, REFRESH_POLYMARKET
from app.sources.base import BaseSource, logger

POLYMARKET_HOST = "gamma-api.polymarket.com"
POLYMARKET_API = f"https://{POLYMARKET_HOST}/events"


async def _run(*cmd: str, timeout: float) -> tuple[int, bytes, bytes]:
    """Run a command and always reap it.

    asyncio.wait_for() alone only stops waiting: on timeout the child keeps
    running and its stdout/stderr pipes stay open in this process. A hung curl
    every refresh leaked those descriptors until the service hit the 256-file
    limit (Errno 24, Nov 2026). Kill and reap on timeout or cancellation.
    """
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        raise
    return proc.returncode, stdout, stderr


class PolymarketSource(BaseSource):
    cache_key = "polymarket_events"
    refresh_interval = REFRESH_POLYMARKET

    async def fetch(self) -> dict:
        # Try direct httpx first (works if DNS resolves)
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                resp = await client.get(POLYMARKET_API, params={
                    "closed": "false",
                    "order": "volume",
                    "ascending": "false",
                    "limit": POLYMARKET_EVENT_LIMIT,
                })
                if resp.status_code == 200:
                    return self._parse_events(resp.json())
                return {"items": [], "error": f"HTTP {resp.status_code}"}
        except (httpx.ConnectError, OSError) as e:
            if "nodename" not in str(e) and "Name or service" not in str(e):
                logger.warning("Polymarket error: %s", e)
                return {"items": [], "error": str(e)}

        # DNS failed — fall back to curl with --resolve for proper SNI
        logger.info("Polymarket: DNS failed, using curl with --resolve fallback")
        return await self._fetch_via_curl()

    async def _fetch_via_curl(self) -> dict:
        """Use curl with --resolve to bypass DNS while keeping proper SNI/TLS."""
        try:
            # Resolve via Google DNS
            _, stdout, _ = await _run(
                "dig", "+short", "+time=2", "+tries=1", POLYMARKET_HOST, "@8.8.8.8",
                timeout=5,
            )
            ips = [l.strip() for l in stdout.decode().strip().split("\n")
                   if l.strip() and l[0].isdigit()]
            if not ips:
                return {"items": [], "error": "Could not resolve Polymarket API hostname"}

            ip = ips[0]
            url = f"{POLYMARKET_API}?closed=false&order=volume&ascending=false&limit={POLYMARKET_EVENT_LIMIT}"

            returncode, stdout, stderr = await _run(
                "curl", "-sS", "--connect-timeout", "5", "--max-time", "12",
                "--resolve", f"{POLYMARKET_HOST}:443:{ip}", url,
                timeout=15,
            )

            if returncode != 0:
                return {"items": [], "error": f"curl error: {stderr.decode().strip()}"}

            raw = json.loads(stdout.decode())
            return self._parse_events(raw)

        except asyncio.TimeoutError:
            return {"items": [], "error": "Timeout"}
        except Exception as e:
            logger.warning("Polymarket curl fallback error: %s", e)
            return {"items": [], "error": str(e)}

    def _extract_outcome_prices(self, raw_prices) -> tuple[float | None, float | None]:
        """Parse outcomePrices which Polymarket returns as a JSON-encoded list string or list."""
        parsed = raw_prices
        if isinstance(raw_prices, str):
            try:
                parsed = json.loads(raw_prices)
            except (json.JSONDecodeError, TypeError):
                parsed = raw_prices

        if isinstance(parsed, list):
            if len(parsed) >= 2:
                return self._to_pct(parsed[0]), self._to_pct(parsed[1])
            if len(parsed) == 1:
                return self._to_pct(parsed[0]), None
            return None, None

        return self._to_pct(parsed), None

    def _parse_events(self, raw: dict | list) -> dict:
        events = raw if isinstance(raw, list) else raw.get("events", raw.get("data", []))
        if not isinstance(events, list):
            return {"items": [], "error": "Unexpected response format"}

        items = []
        for event in events:
            markets = event.get("markets", [])
            odds_yes = None
            odds_no = None
            leading_outcome = None
            top_outcomes: list[dict] = []
            active_count = 0
            active_outcomes = False
            is_multi_market = len(markets) > 1

            if markets:
                live_markets = [
                    m for m in markets
                    if not m.get("closed")
                    and not m.get("archived")
                    and m.get("active") is not False
                ]
                scored: list[tuple[float, float | None, dict]] = []
                for m in live_markets:
                    y, n = self._extract_outcome_prices(m.get("outcomePrices"))
                    if y is not None:
                        scored.append((y, n, m))

                if scored:
                    active_outcomes = True
                else:
                    for m in markets:
                        if m not in live_markets:
                            y, n = self._extract_outcome_prices(m.get("outcomePrices"))
                            if y is not None:
                                scored.append((y, n, m))

                if scored:
                    active_count = len(scored)
                    if is_multi_market:
                        scored.sort(key=lambda t: t[0], reverse=True)
                        labelled = []
                        for y, n, m in scored:
                            label = (m.get("groupItemTitle") or m.get("question") or "").strip()
                            if label:
                                labelled.append((y, n, label))
                        if labelled:
                            active_count = len(labelled)
                            for y, _n, label in labelled[:3]:
                                top_outcomes.append({"label": label, "odds": y})
                            odds_yes, odds_no = labelled[0][0], labelled[0][1]
                            leading_outcome = labelled[0][2]
                        else:
                            odds_yes, odds_no = scored[0][0], scored[0][1]
                    else:
                        odds_yes, odds_no = scored[0][0], scored[0][1]
                elif live_markets:
                    active_outcomes = True
                    active_count = len(live_markets)
                else:
                    active_outcomes = False
                    active_count = len(markets)

            items.append({
                "title": event.get("title", "Unknown"),
                "slug": event.get("slug", ""),
                "volume": event.get("volume", 0),
                "liquidity": event.get("liquidity", 0),
                "odds_yes": odds_yes,
                "odds_no": odds_no,
                "leading_outcome": leading_outcome,
                "top_outcomes": top_outcomes,
                "num_markets": active_count,
                "active_outcomes": active_outcomes,
                "is_multi_market": is_multi_market,
                "end_date": event.get("endDate"),
            })

        return {"items": items}

    def _to_pct(self, val) -> float | None:
        if val is None:
            return None
        try:
            v = float(val)
            if 0 <= v <= 1:
                return round(v * 100, 1)
            return round(v, 1)
        except (ValueError, TypeError):
            return None
