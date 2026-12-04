---
project: market-dashboard
agent: claude
branch: fix/data-defects
pr: cutout-z/market-dashboard#17
status: "merged as 82c194f and live; defects 1-6 fixed or ruled out, 7 proposed as a mac-ops PR"
closes: []
noticed:
  - "Round-2 L2: vol countdown reads New York times as browser-local -> tracked: OPEN_LOOPS, market-dashboard review leftovers"
  - "L3/L11: committed history still ends 2026-05-11, with splice faults in ZR=F and ITA; Render and signals/ use it -> tracked: same loop"
  - "L4: up to 20 h gap before the daily history refresh -> tracked: same loop"
  - "L5: etl/backfill.py crashes on a one-symbol batch -> tracked: same loop"
  - "L6: frozen symbols -> tracked: same loop"
  - "L7: dead code in historical.py -> done: 8acfe04"
  - "L8: earnings edge cases; L9: untested branches -> tracked: same loop"
  - "L10: stale source table in AGENTS.md, unused fmp.py -> tracked: same loop"
  - "EU, China and India unemployment are fixed reference estimates; the footnote says so -> done: 8acfe04"
outstanding:
  - "to-do [mac-local] merge cutout-z/mac-ops#192 (land gate); blocked on: owner path"
---

# Data defects found by the verify recipe

1. Earnings: next report dates for the 14 tracked companies from Yahoo. Narrower than before (no reported results).
2. UK gilts: 5, 10 and 20 year yields from the Bank of England. It has no 2 or 30 year par yield.
3. Price history: the app downloads it daily into the cache. Not on Render, and signals/ still reads the committed file.
4. FRED: retired series replaced. Some inflation lines and euro-area unemployment ended upstream; no free replacement was found.
5. /analysis: the loading text and the wrong x-axis are fixed.
6. ForexFactory 429s: polled 12 times less often. Ruled out beyond that: the limit is the provider's.
7. No landing gate: proposed in cutout-z/mac-ops#192.

Review: two rounds (the limit), round 2 "**Verdict: changes** (two M, no H)." M1, M2 and L7 settled in 8acfe04, lead-checked and not re-reviewed; see the PR comment.
Checks on 8acfe04: pytest 81 passed; verify.py PASS, 27 passed, 2 warned, 0 failed.
Live after rollout: pages answer 200; earnings show dates from 2026-12-14; the price history typically ends 2026-12-02, with 8 symbols behind: 000300.SS, DC=F, LBS=F, USDCNH=X, ZN=F, ZO=F, ^FTSE, ^TOPX.

Ruling: use Yahoo for earnings because the old source refuses and the replacement calendar blocks the app; if wrong: earnings dates go missing and the panel says so.
Ruling: pytest rather than verify.py as the gate because verify.py calls live sources; if wrong: a source break lands unseen until verify.py is run.

Rollback: land --revert 82c194f35d1ad71ef912f45adfdbb5e4dd82547e cutout-z/market-dashboard, then rollout market-dashboard.
