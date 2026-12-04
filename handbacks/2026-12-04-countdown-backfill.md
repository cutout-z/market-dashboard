# Handback: countdown-backfill (2026-12-04)

PR: cutout-z/market-dashboard#18, merged fbf6440. Review: claude-fable-5-2, effort high, full, round 1 (see the PR's review-record comment).

## Done
Vol countdown counts down to a UTC instant (data-event-start), shows --:--:-- when it is missing; backfill handles one-symbol MultiIndex batches. Rolled out (fbf6440); live timer checked in a Perth-zone browser.

## Verified
Gate 88 passed; Playwright: 3h 00m 25s/24s/23s in Perth/New York/London for an event 3 h ahead; live page 1h 45m 40s to 13:30Z.

## noticed:
- NAS container is not in rollout.json; it shows --:--:-- until restarted (tracked: "Agent backlog batch 1 review leftovers")
- L2 one-symbol backfill without --incremental truncates prices.parquet; L3 lower-case symbol returns nothing; L4 test pins a 2099 instant; L5 AGENTS.md Tests row stale (rule sentence: owner's yes); L6 sidebar label has no ET mark; L7 setInterval leak on HTMX swap (tracked: same loop)

## outstanding:
- none
