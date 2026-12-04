# Handback: history-splices (2026-12-04)

PR: cutout-z/market-dashboard#19, merged e6c01b6, rolled out. Review: claude-fable-5-2, effort high, full, round 1, "changes" (two M, no H); M1 fixed in 3ea8426 (lead-checked), M2 rejected (the reviewer read a stale working clone of land.json). See the PR's review-record comment.

## Done
Backfill downloads each symbol's whole adjusted history and replaces its stored rows; unit slips rescaled (open/high/low only where nearer the fixed close); guard test reads the committed file. History regenerated: 952,442 rows, 138 symbols, 1927-12-30 to 2026-12-03.

## Verified
Gate 97 passed on 3ea8426; red on main for each new test; scripts/verify.py PASS 27/1/0 (worker run on 68a2d35).

## noticed:
- Review Ls and stale symbols (tracked: vault OPEN_LOOPS "market-dashboard review leftovers from #17", item (8))
- NAS copy updates only on its next backfill run (tracked: same loop, item (2))

## outstanding:
- none
