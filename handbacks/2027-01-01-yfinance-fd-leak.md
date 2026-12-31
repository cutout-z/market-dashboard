---
project: Market Dashboard
agent: gemini
branch: fix/yfinance-fd-leak
pr: cutout-z/market-dashboard#27
status: merged (83d5af2) and rolled out to local service
closes: []
noticed:
  - "shutdown_yf_executor leaves queued futures uncancelled on wait=False and lifespan does not await task cancellation (R1 L1) -> tracked: market-dashboard follow-ups"
  - "_raise_nofile_limit tested via mocks in pytest; subprocess kernel test would lock in real setrlimit behavior (R1 L2) -> tracked: market-dashboard follow-ups"
  - "lifespan teardown follows bare yield rather than try/finally (R1 L3) -> tracked: market-dashboard follow-ups"
outstanding: []
---

# Handback: Market Dashboard Mag 7 yfinance ThreadPool FD leak & RLIMIT_NOFILE floor (PR #27)

## What changed

Merged via `cutout-z/market-dashboard#27` (`83d5af2`, squash of `fix/yfinance-fd-leak` head `7752012`). Touches public repo `cutout-z/market-dashboard` (publishing boundary reviewed); committed `app/data/` files and data contracts untouched.

- **`app/sources/mag7.py`**:
  - Replaced per-refresh `ThreadPoolExecutor(max_workers=6)` creation in `Mag7Source._fetch_fundamentals` and `_fetch_holding_pes` with a shared lazy bounded 6-worker pool (`_get_yf_executor` / `shutdown_yf_executor` + `atexit` registration). Reusing the 6 worker threads prevents `yfinance`'s thread-local SQLite cache (`tkr-tz.db`, `cookies.db`) and `curl_cffi` handles from leaking across ephemeral threads every 120 s.
- **`app/main.py`**:
  - Added `_raise_nofile_limit(target=4096)` called at `lifespan` startup to lift low service-manager soft `RLIMIT_NOFILE` caps (256 by default) without lowering higher limits, with safe fallback when `RLIM_INFINITY` is rejected.
  - Added `shutdown_yf_executor(wait=False)` on `lifespan` shutdown.
- **`tests/test_fd_leak.py`**:
  - Added 6 regression tests covering bounded worker-thread reuse across repeated refreshes, clean pool recreation after shutdown, `_raise_nofile_limit` raise/clamp/no-lower/retry/error paths, and `lifespan` startup/teardown hooks.

## Evidence

- **Root cause observed live:** the local `:8060` process had hit `[Errno 24] Too many open files` (returning empty replies on HTTP checks) with 105 open file descriptors on `py-yfinance` SQLite cache files plus thread-local socket/pipe handles under a 256 soft FD limit.
- **Offline pytest (`7752012`):** `python3 -m pytest -q -p no:cacheprovider tests` -> `124 passed, 2 warnings in 2.48s` (exit 0).
- **Revert check (`origin/main` `f6f714a` + `tests/test_fd_leak.py`):** `6 failed, 0 passed` (exit 1; `test_mag7_reuses_bounded_threads_across_refreshes` failed with `leaked ephemeral worker threads: 36`).
- **Verify recipe (`scripts/verify.py` on `7752012`, port 9215):** `RESULT: PASS  27 passed, 1 warned, 0 failed` (exit 0; 22/22 sources with real data, 43/43 routes/partials OK, 16/16 headless Chromium pages OK, 0 tracebacks).
- **Adversary review:** Round 1 (`pass`, 0 H / 0 M / 3 L) on `gemini-4-carbon-high (fallback: claude-opus-5-5-high out of allowance)`, full, head `775201202954b40080fbca1cac75c1281ec4240e`.
- **Landing & rollout:** Landed via `land` (`83d5af2`) and rolled out to local `:8060` (`--no-auto-revert`, HTTP 200 verified).

## What's left

Three minor Round 1 L observations noted above for future tidy; no blockers or decisions pending.
