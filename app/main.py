"""Market Dashboard — FastAPI + HTMX multi-page dashboard."""

import asyncio
import logging
import re
from contextlib import asynccontextmanager

try:
    import resource
except ImportError:  # pragma: no cover - non-POSIX platforms
    resource = None  # type: ignore[assignment]

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.routes import pages, partials, api
from app.sources.base import BaseSource
from app.sources.historical import HistoricalData

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


class _HttpxFailuresOnly(logging.Filter):
    """httpx logs every request at INFO, the bulk of the service log (2026-11-19).

    Keep only responses with status >= 400, with API keys in the URL redacted
    (FRED and FMP put them in the query string); drop the rest.
    """

    _KEY = re.compile(r"((?:api_?key|apikey)=)[^&\s\"]+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not (isinstance(args, tuple) and len(args) == 5 and isinstance(args[3], int)):
            return True
        if args[3] < 400:
            return False
        record.args = (args[0], self._KEY.sub(r"\1REDACTED", str(args[1])), *args[2:])
        return True


logging.getLogger("httpx").addFilter(_HttpxFailuresOnly())
logger = logging.getLogger("market-dashboard")

_MIN_NOFILE_SOFT_LIMIT = 4096


def _raise_nofile_limit(target: int = _MIN_NOFILE_SOFT_LIMIT) -> tuple[int, int] | None:
    """Raise soft RLIMIT_NOFILE when started under a low launchd cap (e.g. 256)."""
    if resource is None or not hasattr(resource, "RLIMIT_NOFILE"):
        return None
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    except (OSError, ValueError) as exc:
        logger.warning("Could not read RLIMIT_NOFILE: %s", exc)
        return None

    rlim_inf = getattr(resource, "RLIM_INFINITY", -1)
    if soft == rlim_inf or soft >= target:
        return (soft, hard)

    desired = target if hard == rlim_inf else min(target, hard)
    if desired <= soft:
        return (soft, hard)

    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (desired, hard))
    except ValueError:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (desired, desired))
        except (OSError, ValueError) as exc:
            logger.warning("Could not raise RLIMIT_NOFILE from %d to %d: %s", soft, desired, exc)
            return (soft, hard)
    except OSError as exc:
        logger.warning("Could not raise RLIMIT_NOFILE from %d to %d: %s", soft, desired, exc)
        return (soft, hard)

    new_soft, new_hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    logger.info("Raised RLIMIT_NOFILE soft limit from %d to %d", soft, new_soft)
    return (new_soft, new_hard)


async def _refresh_loop(source: BaseSource, initial_delay: float = 0):
    """Background loop: fetch data for a single source at its configured interval."""
    if initial_delay > 0:
        await asyncio.sleep(initial_delay)
    await source.refresh()
    while True:
        await asyncio.sleep(source.refresh_interval)
        await source.refresh()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background refresh tasks, staggered to avoid thundering herd."""
    from app.routes.partials import ALL_SOURCES
    from app.sources.mag7 import shutdown_yf_executor

    _raise_nofile_limit()

    # Load historical Parquet into memory (fast — <100ms)
    HistoricalData.load()

    # Stagger starts by 2s each so not all sources hit APIs simultaneously
    tasks = [
        asyncio.create_task(_refresh_loop(s, initial_delay=i * 2))
        for i, s in enumerate(ALL_SOURCES)
    ]
    logger.info("Started %d background refresh tasks (staggered 2s each)", len(tasks))

    yield

    for t in tasks:
        t.cancel()
    shutdown_yf_executor(wait=False)
    logger.info("Cancelled background refresh tasks")


app = FastAPI(title="Market Dashboard", lifespan=lifespan)

# Static files
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

# Routes
app.include_router(pages.router)
app.include_router(partials.router)
app.include_router(api.router)
