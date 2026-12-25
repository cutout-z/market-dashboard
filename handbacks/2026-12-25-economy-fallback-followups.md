---
project: Market Dashboard
agent: gemini
branch: fix/economy-fallback-followups
pr: cutout-z/market-dashboard#26
status: merged (f6f714a) and rolled out to local service
closes: []
noticed:
  - "Local :8060 process hit [Errno 24] Too many open files after ~42h uptime (84 REG + 46 TCP FDs before restart) -> tracked: market-dashboard open loop"
  - "fred.py rate staleness cutoff still defaults to date.today() instead of today_us() (R3 L1) -> tracked: market-dashboard open loop"
  - "Injectable today and dynamic IMF max_year in economy_live.py unexercised in tests (R3 L2) -> tracked: market-dashboard open loop"
  - "httpx transport timeouts format with empty str(exc) in economy_live.py error string (R3 L3) -> tracked: market-dashboard open loop"
outstanding: []
---

# Handback: Market Dashboard economy fallback & parity follow-ups (PR #26)

## What changed

Merged via `cutout-z/market-dashboard#26` (`f6f714a`, squash of `fix/economy-fallback-followups` head `8e3f00c`). Touches public repo `cutout-z/market-dashboard` (publishing boundary reviewed) and source/parsing logic (data boundary reviewed; committed `app/data/` files untouched).

- **`app/sources/economy_live.py`, `app/routes/partials.py`, `app/templates/partials/economy.html`**:
  - Raised on upstream FRED/IMF HTTP non-200 or transport failures and on zero live FRED or zero live IMF data, so total/partial/429 outages preserve prior cached live data as `STALE` instead of clobbering with static `DEFAULT_ECONOMY_DATA` or `"—"`.
  - Applied 365-day rate staleness cutoff, immediate rejection of undated newest FRED observations, non-empty matching `obs_date` + `lo <= hi` checks for `DFEDTARL`/`DFEDTARU`, clearing missing/stale FRED-sourced `Interest Rate` cells to `"—"`, injectable `today` (defaulting to `today_us()`), dynamic IMF `max_year`, and cold-cache empty/error UI on `/partials/economy`.
- **`app/sources/fred.py`**: Required non-empty matching observation dates and `lower_val <= value` for US target range, rejected observations missing `"date"` when `max_age_days` is set, and cleared `prev_value`/`date` on rejected target ranges.
- **`app/sources/fedwatch.py`**: Removed `2027-10-27` (strategy-only meeting, no scheduled rate decision) and aligned upcoming-meetings guard test to `today_us()`.
- **`app/sources/polymarket.py`, `app/templates/partials/polymarket.html`**: Added `active_outcomes` and `is_multi_market`, filtered labelled multi-market outcomes before slicing top 3 (aligning `odds_yes`/bar and `num_markets`), omitted `"active"` on closed fallbacks, and prevented unlabelled multi-market events from rendering bare `YES`/`NO`.

## Evidence

- **Offline pytest (`8e3f00c`)**: `118 passed, 0 failed` (including HTTP-layer `httpx.MockTransport` tests for total, FRED-only, IMF-only, and mid-batch FRED 429 outages).
- **Revert check (`origin/main` `5ce91d1` + updated tests)**: `6 failed, 0 passed` (exit 1).
- **Verify recipe (`scripts/verify.py` on `8e3f00c`, port 9215)**: `RESULT: PASS  27 passed, 1 warned, 0 failed` (exit 0); 22/22 sources with real data, 43/43 routes/partials OK, 16/16 Chromium pages OK, 0 tracebacks.
- **Adversary review**: Round 1 (`fail`, 1 H / 2 M / 2 L) and Round 2 (`fail`, 1 H / 1 M / 4 L) fixed; Round 3 (`pass`, 0 H / 0 M / 3 L) on `gemini-4-carbon-high (fallback: claude-opus-5-5-high out of allowance)`, full, head `8e3f00ce3e61be11e02bd9f376ff40b66d504ce0`.
- **Landing & rollout**: Landed via `land` (`f6f714a`) and rolled out to local `:8060` (`--no-auto-revert` after old pid hit `Errno 24`; new pid HTTP 200 verified with live `/partials/economy`).

## What's left

Tracked in the Market Dashboard open loop: `[Errno 24]` FD-leak investigation and the 3 minor Round 3 L notes above.
