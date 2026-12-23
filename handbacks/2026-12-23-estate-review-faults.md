---
project: Market Dashboard
agent: gemini
branch: fix/estate-review-faults
pr: cutout-z/market-dashboard#25
status: merged (5ce91d1) and rolled out to local service
closes: []
noticed:
  - "Polymarket fallback path labels non-live sub-markets as 'active outcomes' when zero live markets parse (R3 L1) -> tracked: market-dashboard open loop"
  - "obsidian_uri assumes COMMODITY_NOTES_DIR is a direct child of the vault root (R3 L2) -> tracked: market-dashboard open loop"
  - "FRED DFEDTARU/DFEDTARL separate fetches do not check date parity or lower <= upper (R3 L3) -> tracked: market-dashboard open loop"
  - "PriceHistorySource.fetch skips download on a warm typical_end == wanted cache when new symbols are added (R2 L2; preserved to keep test_fresh_history_is_not_downloaded intact) -> tracked: market-dashboard open loop"
  - "Remote container sync, log-file redaction, and remote verify coverage (#1, #7, #10, #21) -> tracked: market-dashboard open loop"
outstanding: []
---

# Handback: Market Dashboard estate-review data faults (PR #25)

## What changed

Merged via `cutout-z/market-dashboard#25` (`5ce91d1`, squash of `fix/estate-review-faults` head `60dc019`). Touches public repo `cutout-z/market-dashboard` (publishing boundary reviewed) and source/parsing logic (data boundary reviewed; committed `app/data/` files untouched).

- **Mag 7 (`app/sources/mag7.py`)**: Stopped multiplying Yahoo `ytdReturn` by 100 for CHAT ETF (live `+16.66%`).
- **Commodities (`app/config.py`, `app/sources/price_history.py`)**: Replaced `ZN=F` in Base Metals with `ZINC.L`, replaced delisted `LBS=F` with `LBR=F` (odd-month CME forward snapping), relabelled `HNRG` as a stock, and scoped `stale_symbols()` to currently tracked symbols.
- **Commodity research notes (`app/config.py`, `app/routes/partials.py`, `tests/conftest.py`)**: Dynamic `COMMODITY_NOTES_DIR` / `OBSIDIAN_VAULT_PATH` resolution with generic `~/Vaults` discovery fallback, dynamic folder encoding in `obsidian_uri`, `note_aliases` for `ZINC.L`, `LBR=F`, `HNRG`, and `PICK`, and env cleanup in `tests/conftest.py`.
- **Economy (`app/sources/economy_live.py`, `app/sources/fred.py`, `app/config.py`, `app/templates/partials/economy.html`)**: Daily `DFEDTARL`/`DFEDTARU` target range (requiring both bounds), daily `DFF` for Effective Fed Funds, removed discontinued China FRED series, 365-day `cb_rates` staleness cutoff, accurate benchmark/interbank labels, and en-dash-only range parsing so negative inflation/rates retain their minus sign.
- **Polymarket (`app/sources/polymarket.py`, `app/templates/partials/polymarket.html`)**: JSON string/list `outcomePrices` parsing, filtering out `closed`, `archived`, and `active=False` placeholders, ranking multi-market outcomes by probability descending, and rendering top 3 labelled outcomes plus active outcome count.
- **News (`app/sources/news.py`, `app/routes/partials.py`, `app/templates/partials/news_feed.html`)**: UTC datetime parsing/sorting, UTC timestamp display, and empty/last sorting for missing `<pubDate>`.
- **FedWatch (`app/sources/fedwatch.py`)**: Official 2027 FOMC schedule (through Jan 2028), `today_us()` cutoff, and upcoming-meeting guard test.
- **Source health & Signals (`app/sources/base.py`, `app/routes/partials.py`, `app/templates/base.html`, `app/templates/partials/source_health.html`, `app/templates/partials/signals.html`, `docs/verify.md`)**: Reused fallback caches marked `_stale=True` without advancing `_cached_at`, cold-cache errors logged as `success=False`, footer link pointed to `/health`, single-pivot refreshed `HistoricalData` in `/partials/signals` with per-strategy and header minimum-date staleness.

## Evidence

- **Offline pytest (`60dc019`)**: `114 passed, 0 failed` (17 new tests in `tests/test_estate_review_fixes.py`).
- **Revert check (`origin/main` `cd14237` + new tests only)**: `17 failed, 0 passed` (exit 1).
- **Verify recipe (`scripts/verify.py --keep` on `60dc019`, port 9215)**: `RESULT: PASS  27 passed, 1 warned, 0 failed` (exit 0); 22/22 sources with real data, 43/43 routes/partials OK, 16/16 headless Chromium pages OK, 0 tracebacks; screenshots visually checked.
- **Adversary review**: Round 1 (`fail`, 2 H / 3 M / 4 L) and Round 2 (`fail`, 1 H / 2 M / 3 L) fixed; Round 3 (`pass`, 0 H / 0 M / 3 L) on `gemini-4-carbon-high (fallback: claude-opus-5-5-high out of allowance)`, full, head `60dc019b9d14ec5ed9e857222f6db47e132a8586`.
- **Landing & rollout**: Landed via `land` (squash `5ce91d1`) and rolled out to local `:8060` (HTTP 200 probe passed).

## What's left

Tracked in the Market Dashboard open loop: remote container update, log-key redaction, remote verify coverage, and the 3 minor Round 3 L notes above.
