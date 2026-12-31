"""Regression tests for the Mag 7 yfinance ThreadPool FD leak and RLIMIT_NOFILE floor."""

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

import app.main as main_mod
import app.sources.mag7 as mag7_mod


def test_mag7_reuses_bounded_threads_across_refreshes(monkeypatch):
    """Repeated fundamentals and holding-PE fetches must stay on <= 6 worker threads."""
    seen_threads: set[threading.Thread] = set()
    lock = threading.Lock()

    class FakeTicker:
        def __init__(self, sym: str):
            self.sym = sym
            self.fast_info = SimpleNamespace(last_price=100.0, market_cap=1e12, year_high=120.0, year_low=80.0)
            self.income_stmt = None
            self.cashflow = None
            self.analyst_price_targets = {"mean": 115.0}

        @property
        def info(self):
            time.sleep(0.01)
            with lock:
                seen_threads.add(threading.current_thread())
            return {
                "currentPrice": 100.0,
                "marketCap": 1e12,
                "trailingPE": 25.0,
                "forwardPE": 22.0,
                "trailingEps": 4.0,
                "forwardEps": 4.5,
            }

    monkeypatch.setattr(mag7_mod.yf, "Ticker", FakeTicker)

    src = mag7_mod.Mag7Source()
    symbols = [f"SYM{i}" for i in range(8)]

    try:
        for _ in range(3):
            fund = src._fetch_fundamentals(symbols)
            pes = src._fetch_holding_pes(symbols)
            assert set(fund) == set(symbols)
            assert set(pes) == set(symbols)

        # Unfixed code created a fresh ThreadPoolExecutor(max_workers=6) twice per
        # refresh (36 distinct Thread instances across 3 rounds).
        assert len(seen_threads) <= 6, f"leaked ephemeral worker threads: {len(seen_threads)}"
    finally:
        if hasattr(mag7_mod, "shutdown_yf_executor"):
            mag7_mod.shutdown_yf_executor(wait=True)


def test_mag7_executor_recreates_cleanly_after_shutdown():
    """Shutting down the shared yfinance executor allows a fresh pool on next use."""
    pool1 = mag7_mod._get_yf_executor()
    assert mag7_mod._get_yf_executor() is pool1

    mag7_mod.shutdown_yf_executor(wait=True)
    pool2 = mag7_mod._get_yf_executor()
    assert pool2 is not pool1
    assert pool2.submit(lambda: 42).result(timeout=5) == 42

    mag7_mod.shutdown_yf_executor(wait=True)


def test_raise_nofile_limit_raises_low_soft_limit(monkeypatch):
    """A launchd-style 256 soft limit is raised to target without lowering higher limits."""
    rlim_inf = 9223372036854775807
    state = {"limit": (256, rlim_inf), "calls": []}

    fake_resource = SimpleNamespace(
        RLIMIT_NOFILE=8,
        RLIM_INFINITY=rlim_inf,
        getrlimit=lambda _res: state["limit"],
        setrlimit=lambda _res, val: (state["calls"].append(val), state.__setitem__("limit", val)),
    )
    monkeypatch.setattr(main_mod, "resource", fake_resource)

    assert main_mod._raise_nofile_limit(4096) == (4096, rlim_inf)
    assert state["calls"] == [(4096, rlim_inf)]

    # Already >= target: must not call setrlimit or lower it.
    state["limit"] = (8192, rlim_inf)
    state["calls"].clear()
    assert main_mod._raise_nofile_limit(4096) == (8192, rlim_inf)
    assert state["calls"] == []

    # Clamps to hard limit when hard < target.
    state["limit"] = (256, 1024)
    state["calls"].clear()
    assert main_mod._raise_nofile_limit(4096) == (1024, 1024)
    assert state["calls"] == [(1024, 1024)]


def test_raise_nofile_limit_retries_when_hard_infinity_rejected(monkeypatch):
    """If setrlimit rejects RLIM_INFINITY as hard, retry with (desired, desired)."""
    rlim_inf = 9223372036854775807
    state = {"limit": (256, rlim_inf), "calls": []}

    def fake_setrlimit(_res, val):
        state["calls"].append(val)
        if val[1] == rlim_inf:
            raise ValueError("current limit exceeds maximum limit")
        state["limit"] = val

    fake_resource = SimpleNamespace(
        RLIMIT_NOFILE=8,
        RLIM_INFINITY=rlim_inf,
        getrlimit=lambda _res: state["limit"],
        setrlimit=fake_setrlimit,
    )
    monkeypatch.setattr(main_mod, "resource", fake_resource)

    assert main_mod._raise_nofile_limit(4096) == (4096, 4096)
    assert state["calls"] == [(4096, rlim_inf), (4096, 4096)]


def test_raise_nofile_limit_handles_oserror_gracefully(monkeypatch):
    """OSError from setrlimit logs and returns original limits instead of crashing startup."""
    fake_resource = SimpleNamespace(
        RLIMIT_NOFILE=8,
        RLIM_INFINITY=-1,
        getrlimit=lambda _res: (256, 4096),
        setrlimit=lambda _res, _val: (_ for _ in ()).throw(OSError("EPERM")),
    )
    monkeypatch.setattr(main_mod, "resource", fake_resource)

    assert main_mod._raise_nofile_limit(4096) == (256, 4096)


def test_lifespan_raises_nofile_and_shuts_down_mag7_executor(monkeypatch):
    """App lifespan raises RLIMIT_NOFILE on start and tears down the mag7 pool on exit."""
    events: list[str] = []

    monkeypatch.setattr(main_mod, "_raise_nofile_limit", lambda: events.append("raise_nofile"))
    monkeypatch.setattr(main_mod.HistoricalData, "load", lambda: events.append("load_history"))
    monkeypatch.setattr(mag7_mod, "shutdown_yf_executor", lambda wait=False: events.append(f"shutdown:{wait}"))

    import app.routes.partials as partials

    monkeypatch.setattr(partials, "ALL_SOURCES", [])

    async def run():
        async with main_mod.lifespan(main_mod.app):
            events.append("running")

    asyncio.run(run())
    assert events == ["raise_nofile", "load_history", "running", "shutdown:False"]
