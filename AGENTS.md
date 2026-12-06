# Design-pass contract — market-dashboard

**Applies to every agent session in this repo** (Claude Code, Hermes, Codex, or a human).
Read it before changing anything. Read the Facts block at the bottom for this repo's specifics.

<!-- BEGIN agent-contracts:family -->
<!-- source: family/AGENTS.family.md sha256:38f7d7ed6209 — edit in cutout-z/agent-contracts, not here -->
## Family conventions (every repo, every agent)

*Generated from `agent-contracts/family/AGENTS.family.md`. Edit it there, never here: a drift check
reports any local edit.* These apply to every agent (Hermes, Claude Code, Codex or any other),
whatever app drives it. Where this repo's own rules (above or below this block) are stricter, they
win. Machine-specific conventions (which checkout is which, the lane runtime, where memory lives)
are in the owner's private contract, which reaches agents through their user-level instructions
where a harness supports it.

### Branches, concurrency, cleanup

- Work in a working clone, on a branch, never in a live or serving checkout: a live checkout is what
  serves or publishes, so an edit there goes out unreviewed. Merge to `main` only if this repo's
  contract says the agent may; otherwise push the branch and hand back for review.
- Other agents may be working in this repo right now. Fetch before you act. If a branch moved
  unexpectedly, or files you didn't touch changed, stop and report rather than reconcile.
- Use a worktree for parallel work, not a second clone. The exception is a live checkout: use a
  separate clone, because adding a worktree writes into the live checkout's `.git`. At session end,
  remove the worktrees you created and leave each checkout on the branch it was on when you arrived:
  a leftover worktree pins its branch, and a checkout left on your branch changes what the next
  agent, or a server running from it, sees.
- Push every branch you want kept. An unpushed branch is one disk failure from gone.

### Instructions and automation

- **`AGENTS.md` is the only instruction file.** `CLAUDE.md`, or any other harness-specific file, holds
  just a comment line and `@AGENTS.md`. Other harnesses never read those files, so a rule or fact put
  there reaches only one agent.
- **Nothing you depend on lives only in one harness or app.** Hooks, slash commands, plugins, app
  quick actions and app-scheduled tasks may speed things up. The only copy of any automation or rule
  goes in this repo (scripts, `AGENTS.md`) or the owner's scheduler, because the harness or app may be
  swapped.
- **Name the tier, not the model.** Briefs, skills and procedures say a tier and an effort (tier 0
  mechanical, 1 routine, 2 standard, 3 hard or review, 4 vision); `agent-contracts/tiers.yaml` maps
  each tier to a model per harness. Models change often, so a name in a skill goes stale.
- **A fact other agents need goes where they load it**: this repo's `AGENTS.md` Facts, with source
  and date. If it applies across repos, propose it for the shared facts block in your handback. Your
  own memory or skills are invisible to the other agents.

### Standing permissions and the owner's decisions

The owner's instruction in the current session covers that action only, not similar later ones:
the yes was for what the owner saw, not for what follows. A repo contract may record a standing
permission (e.g. "the agent merges to `main` once `check.sh` is green"). It counts only for the
actions and the agents it names, only in the repo whose contract records it, and only as that text
stands on `origin/main` when you start. It never covers adding, widening or rewording a standing
permission, or any other change to `AGENTS.md` or this block: those need the owner's yes in the
current session, and so does any widening of a harness's permissions. One kind of change
needs no yes: outside the stamped blocks, correcting a statement of fact in `AGENTS.md`, a README or
any other doc (a count, a path, a name, a version, a file layout, a deploy trigger, what code does
today) to match what you checked by running or reading the code or the live state, with that check
in the commit message. A line describing an instrument (a gate, a test, a verify step) or a
scheduled job's timing stays outside this: it changes with the instrument or the job, the way that
kind of change lands. Make the correction whenever you find the mismatch, as part of your change or
a small one of its own; the owner ruled on 2026-12-06 that these fixes are always a yes, so they are
never a decision to raise. A sentence that says what an agent, a tool or a check does or may do is a
rule, even when it reads as a fact, and a rule needs the yes.

**Fix on sight.** A defect you notice while working that one small commit fixes (a stale fact, a
typo, a broken link) goes into the change you are making, before that change's review, and lands
the way its kind of change lands (below). When it needs the owner's yes, raise it in the same turn,
the way the owner's private contract says decisions reach them (with none, a question in your
reply). An instrument you find wrong is the exception: say so and leave it, as below. Being outside
the task or the approved edit is a reason to ask, never a disposition.

The owner wants to decide, not approve. Finish the work, land it and roll it out yourself where the
owner's private contract or the repo contract says you may, and bring the owner only a **decision**:
a choice between materially different outcomes, a matter of taste, or a scope change. Put each one
where the owner reads decisions (the private contract says where), with the options and your pick,
and carry on with everything that doesn't depend on it. Never choose a default for a decision you
raised: the work that depends on it waits. The owner's private contract names the landing and
rollout scripts; an agent without it pushes the branch and hands back, as "Branches" above says.

Some things keep a condition however the work is landed, and some stay the owner's. Name each one
you touch in the handback:

- **Publishing**: anything that changes what other people can see (`main` on a published repo,
  Pages, public data files) lands only through the landing script with a reviewer's verdict on
  record.
- **Data and ETL**: data files, pipeline code and data contracts (columns, keys, paths, schemas)
  land only with a reviewer's verdict on record (the landing script takes it, quoted from the review that ran, never written for the flag). Lanes, dashboards
  and other repos read them, and a change breaks them silently.
- **The instruments**: `check.sh`, guard tests, audit and verify scripts. They are how anyone,
  including you, knows a change works. Never weaken one to make something pass. If one is wrong,
  say so and leave it.
- **Another agent's state**: another agent's memory, config or notes, and the vault notes other
  agents are generated from. The owner says which of these any agent may change without asking; the
  rest wait for the owner's yes. The owning agent can't see your edit, so commit it where it's
  visible, and edit the source rather than a generated copy.
- **Backups and the owner's media**: never touched by any agent, and never a target of a cleanup,
  sync or delete.
- **Scheduled jobs and services** change through the rollout script where one covers them; a job the
  script doesn't know waits for the owner.

Never read, quote or commit secrets (`.env`, auth files, keys, tokens): repos, transcripts and
handback notes get copied and published.

### Verification standard

- A change is done when you have seen the evidence yourself, in this turn: name the command that
  proves it, run it, and read its full output and exit code (tests: exact counts, failures named,
  pre-existing failures shown to exist on `main`; UI: a real browser render, or a plain statement that
  it wasn't rendered and why). "Should work" is not a status (adapted from obra/superpowers
  `verification-before-completion`).
- For a fix, show its test fails with the fix reverted and passes with it applied; otherwise nothing
  shows the test exercises the fix. Run the reverted side in a scratch worktree at the base commit
  with only the new test copied in, and leave your working copy as it is: a file swapped behind the
  edit tool makes its next write fail with "File has been modified since read".
- Don't relay another agent's or subagent's numbers. Re-run or read the evidence yourself: a relayed
  number can't be traced, and you are the one signing the handback.
- A repo's **verify recipe** is the end-to-end check its `AGENTS.md` names: the steps that run the
  real app or pipeline and inspect the result. Run it before you call a change done. When a repo has
  none and you worked out how to run it, put those steps in the handback as a proposed recipe.
- Three fix attempts on the same failing check is the limit, unless a narrower one applies (a
  review's round cap). An attempt is a change made as the fix; a diagnostic probe is not one. When the
  third still fails, the cause isn't understood: stop fixing and bring the owner a decision, with
  options and your pick, the failing output and what each attempt changed (the private contract says
  where; with none, a question in your reply).
- A flaky test is a defect to report. Re-run it to show the flake and report every run, green and
  red, on the base as well as on your change: a test that flakes only with your change is your
  change's failure. Then trace the cause. In the code under test, it is a defect to fix like any
  other; in the test itself, it is an instrument found wrong: say so and record it where it will be
  picked up. A failure shown flaky on the base doesn't block your change. A retry, sleep or skip added
  to the code or config hides the failure from every later run.

### Attribution and handback

- **Every commit names its agent** in a trailer, so audits and the owner's digest can tell which agent
  made each change, whatever app drove it: `Co-Authored-By: <Agent> <model> <email>`, e.g.
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. `<Agent>` is one word (`Claude`,
  `Codex`, `Hermes`, …); `<model>` is the model name without a provider prefix (e.g. `Opus 5.5`,
  `deepseek-v4.1-flash`). The email goes in angle brackets: Claude `noreply@anthropic.com`, Hermes
  `noreply@nousresearch.com` (as in existing commits), any other agent `<agent>@agents.invalid`.
  Audits match the key case-insensitively and the first word of the value.
- **Commit with the repo's configured identity.** Never set or override `user.name` or `user.email`,
  and never pass `--author`: on a public repo, author fields are published.
- **End every piece of work with a handback note.** It is the durable record; app session lists and
  an agent's memory are not, and both may be swapped. Use the repo's own path and branch convention
  if it has one; it wins, including whether notes merge. Otherwise use
  `handbacks/<YYYY-MM-DD>-<topic>.md`. On a repo whose `main` is published (a public repo, or one that
  deploys or builds a site from `main`), commit the note on its own branch, `handback/<your-branch>`:
  push it, and never merge or delete it, so the record survives the work branch's merge without
  landing on `main`. On a public repo every pushed branch is public too, so keep notes there free of
  private details. The frontmatter goes above the first line of any repo template:

  ```yaml
  ---
  project: <project name as on the owner's dashboard>
  agent: <the trailer's Agent, lowercase: claude, codex, hermes, …>
  branch: <branch>
  pr: <owner/repo#number, one per PR; or none>
  status: <one line>
  closes: []                      # dashboard To-Do ids (c + 16 hex) this work finishes
  noticed:                        # everything seen and not finished; [] when nothing was
    - "<item> -> done: <evidence>"
    - "<item> -> tracked: <where it will be picked up>"
    - "<item> -> decision: <the card>"          # `-> card:` means the same
    - "<item> -> blocked: <what blocks it>"
  outstanding:                    # only decisions and items blocked outside the session
    - "decision: <the choice, where the card is>"
    - "to-do [mac-local] <item>; blocked on: <what>"   # the words `blocked on:` literally; [mac-local] = the owner's hands or login
  ---
  ```

  **A finished To-Do closes with the work.** When your work finishes a To-Do on the owner's dashboard,
  name its id (`GET /api/capture` lists the open ones): a line `Closes To-Do: <id>` in the PR body, and
  the id in `closes:`. The landing script closes each one when the PR merges; with no PR to land, close
  it yourself (`POST /api/capture/<id>/close` with an `X-Requested-With` header). A To-Do the work only mentions stays open.

  Then cover what changed, the evidence, what's left, and any decision the brief didn't cover. A
  `noticed:` item without one of the four dispositions, or an `outstanding:` item that names no
  blocker, is the mistake the drift scan flags on every note that has no `merged:` line (the field
  this schema replaced).
<!-- END agent-contracts:family -->

## The five hard rules

1. **Branch, never main.** Do design/UI work on `design/<topic>`. `main` stays deployable:
   here a push to `main` can redeploy the public site (Facts). If the work isn't finished and verified,
   it stays on the branch.
2. **Presentation only — never touch a data contract.** No changes to CSV columns, JSON keys,
   DB schemas, file paths, or anything an ETL job / lane / monitor reads or writes. If a design
   change seems to require a data change, stop and write it in the handback note instead.
3. **No secrets, no private artifacts in the repo.** Never commit `.env`, keys, tokens,
   credentials, or private snapshots. Secrets live outside the repo, never in plaintext. `.gitignore`d private files stay ignored.
4. **Never invent data.** Every number rendered must trace to a real, named source (API,
   filing, report, the repo's own data files). No interpolation, no estimates presented as
   facts, no placeholder values that could be mistaken for real ones.
5. **Verify, then push.** Run this repo's tests (below) green, and confirm the change renders
   in a real browser/UI. An HTTP 200 or a green grep proves nothing about a visual change.

## Finishing a design pass (the handback)

End every session with **all four**:

- [ ] Working tree clean; all work committed **on the branch**.
- [ ] Branch pushed: `git push -u origin design/<topic>`.
- [ ] `docs/design-pass-<YYYY-MM-DD>.md` written — what changed (files + visual summary),
      how it was verified, what was deliberately **not** touched, and any invariant you
      suspect you bent. This file is how the next agent (or the owner) reconstructs intent
      without the session transcript.
- [ ] If the change needs the live service restarted, say so in the handback; restarting it needs the owner's yes.

If you run out of time mid-change: commit what works, leave the branch pushed, and say
clearly in the handback note what is half-done. **Never leave a half-finished change
uncommitted in the working tree** — an end-session sweep will commit it as one opaque blob.

## Working alongside Hermes

This repo is worked by more than one agent. Rules that keep that safe:

- The branch convention above is the boundary — two agents editing the same *files* on
  different branches is fine; on the same branch it is not.
- Don't delete or rewrite the other agent's files to make room for yours; extend instead.
- `AGENTS.md` is the one contract for every agent; `CLAUDE.md` only imports it (`@AGENTS.md`).
  Put rules and repo facts here, never in `CLAUDE.md`.
- Read `docs/design-pass-*.md` before starting — it is the record of what changed last time.

## Facts — market-dashboard

| | |
|---|---|
| Default branch | main |
| Remote | https://github.com/cutout-z/market-dashboard.git |
| Served / deployed by | **public:** Render (`render.yaml`; README "Current Runtime"). **private:** the owner's own server plus a local service on port 8060 (`app/config.py` `PORT`, `Dockerfile`). VERIFY which is live before restarting anything. |
| Push semantics | treat `main` as **PUBLISHED**: a push can redeploy the public Render site (`render.yaml` does not set `autoDeploy`, and Render's default is to deploy on every push; check in Render) and is pulled by the private runtime (unverified: not in this repo). `deploy/*` (`market-backfill.service`, `market-backfill.timer`, `market-dashboard.service`, `setup.sh`) are rollback artifacts only (README "Current Runtime"); container build present (`Dockerfile` / `docker-compose.yml`) — a change may need a rebuild, not just a restart |
| Tests (run before commit) | `python3 -m pytest -q tests` (needs `requirements-dev.txt`): a TestClient smoke of every GET route, offline, plus unit tests for the Polymarket subprocess reaping, the forex year index and the httpx log filter; no gate runs it yet. Also verify a UI change by running the app on a review port and checking it in a browser |
| Verify recipe (run before calling a change done) | `/opt/anaconda3/bin/python scripts/verify.py` from a working clone or worktree: runs the tests, starts the real app on review port 9215 with a fresh cache, and checks every source, page, partial and chart in headless Chromium; exits non-zero on failure. A pass does not replace your own look at the pages you changed (hard rule 5; `--keep` saves a screenshot per page). Steps, expected results and gaps: `docs/verify.md` |
| Preview locally | `uvicorn app.main:app --host 127.0.0.1 --port 9215` — 8060 is the live instance. Run the design copy on a free port in **9200–9249** (9215 is the default here; pick another in that range if it is taken; never 9250–9259); never restart the live service to test a design change. |
| Data contracts you must not change | `app/data/` (.json, .parquet) |
| Automated writers | the private runtime (unverified: not in this repo); an end-session sweep that commits and pushes dirty repos has been reported (unverified: not in this repo), so leave nothing uncommitted |

### What it is

Market monitoring dashboard: a Bloomberg morning-stack (GMM/TOP/BTMM) concept built from free data sources.
Install dependencies with `pip install -r requirements.txt`; the app is `app.main:app` (see Preview locally above).

- **FastAPI + HTMX + Jinja2** — multi-page with sidebar nav, per-panel auto-refresh
- **Plotly.js** — interactive charts (yield curve, etc.)
- **Tailwind CSS** — dark theme; Tailwind, HTMX and Plotly are vendored under `app/static/vendor/`
- **Yahoo spark API** (primary) — async batch quotes/returns
- **yfinance** (secondary) — fundamentals (`Ticker.info`), options chains, the movers screener, and the `etl/backfill.py` history backfill
- Other: FRED API, Polymarket API, Google News RSS, ForexFactory JSON, central bank CSVs

### Pages

| Page | Route | Data Source | Refresh |
|------|-------|-------------|---------|
| Indices | /indices | Yahoo spark — world indices by region + S&P sectors + Defense indexes | 120s |
| Futures | /futures | Yahoo spark — 4 categories (currency, world indices, interest rates, shipping) | 120s |
| Forex | /forex | Yahoo spark — pairs table + NxN heatmap + 90-day pair correlations | 120s |
| Bonds | /bonds | Yahoo spark + FRED API — US yields, yield curve, spreads, MOVE index | 60s |
| Economy | /economy | Reference data + FRED historical charts (GDP, inflation, unemployment, rates) | hourly/6h |
| Macro Pulse | /pulse | Yahoo spark — HUD tiles, commodity ratios, sector rotation, correlation matrix | 120s |
| Commodities | /commodities | Yahoo spark — 36 commodities across 10 sectors with descriptions, market lens, forward curve, research panel | 120s |
| Mag 7 | /mag7 | Yahoo spark (prices) + yfinance (PE/EPS/fundamentals) | 120s |
| Movers | /movers | yfinance screener — top gainers, losers, most active | 5min |
| News | /news | Google News RSS + Polymarket API + ForexFactory economic calendar | 2-5min |
| AI Bubble Tracker | /bubble | Static reference — benchmarks (MMLU, GPQA, SWE-Bench), context windows, milestones | daily |
| Source Health | /api/sources | Live source freshness (21 sources), cache age, symbol coverage | 30s |

Also routed (see `app/routes/pages.py`): `/positioning`, `/health`, `/shocks`, `/signals`, `/analysis`.

### Key files

- `app/config.py` — all ticker lists, categories, refresh intervals, commodity drivers
- `app/sources/yahoo_quotes.py` — **core data fetcher** — async Yahoo spark API, batch quotes/returns
- `app/sources/` — one module per data domain (21 sources, base ABC + implementations)
- `app/sources/returns.py` — legacy yfinance returns module (kept for reference, no longer imported)
- `app/routes/pages.py` — page routes (one per section)
- `app/routes/partials.py` — HTMX partial endpoints
- `app/templates/base.html` — layout with sidebar navigation
- `app/templates/pages/` — page templates
- `app/templates/partials/` — HTMX partial templates
- `app/data/cache/` — JSON cache files (gitignored)

### Data sources

| Source | Module | Notes |
|--------|--------|-------|
| Yahoo spark API | yahoo_quotes.py → indices, futures, forex, bonds, pulse, commodities | Primary |
| yfinance Ticker.info | mag7.py (fundamentals only) | PE/EPS/market cap |
| yfinance options | options.py | SPY IV skew |
| yfinance screener | movers.py | |
| FRED API | fred.py | yield curve, economic indicators |
| ForexFactory JSON | calendar.py | rate-limited API |
| Google News RSS | news.py | |
| Polymarket API | polymarket.py | direct API, DNS fallback |
| Central bank CSVs | intl_bonds.py | RBA, ECB, Japan MoF |

Live per-source status: `/api/sources`.

### Key indicators

- **MOVE Index** (`^MOVE`) — bond market volatility, leads equity vol
- **2Y Yield** — via FRED DGS2 (yfinance 2YY=F delisted)
- **2s10s Spread** — 10Y minus 2Y, recession indicator
- **3M/10Y Spread** — alternative curve shape measure
- **DXY** (`DX-Y.NYB`) — US Dollar Index
- **Commodity Ratios** — Gold/Silver (risk), Copper/Gold (growth)

### Autoresearch layers

Three autoresearch layers follow the Karpathy pattern: mutate params → evaluate → log → repeat.

| Layer | Directory | Mutation Surface | Evaluation Metric | CLI |
|-------|-----------|-----------------|-------------------|-----|
| 1. Signal Backtesting | `signals/` | Strategy params (thresholds, lookbacks, hold periods) | Sharpe ratio vs backtest | `python -m signals.autoresearch` |
| 2. News Classification | `news_classification/` | Per-category weight multipliers + thresholds (14 params) | Accuracy + weighted F1 vs labeled headlines | `python -m news_classification.autoresearch` |
| 3. Data Source Quality | `data_quality/` | Scorer weights (success, data, latency, streak) | Composite reliability score | `python -m data_quality.run_eval --snapshot` |

Layer 2 classifies news headlines into 8 categories: geopolitical, macro, trade, earnings, tech, energy, crypto,
market. The dashboard (`app/sources/news.py`) auto-loads the best-known params from
`news_classification/findings.jsonl` (gitignored; defaults apply when it is absent). Template color coding:
red=geo, amber=macro, orange=trade, green=earnings, purple=tech, yellow=energy, cyan=crypto, blue=market.

### Performance notes

- Refresh tasks staggered by 2s each at startup to avoid thundering herd
- Yahoo spark endpoint: 20 symbols/batch, all batches concurrent via asyncio.gather
- Return periods: 24h, 1W, 1M, 3M, 1Y, 5Y, 10Y (all 7 periods fetched via 10Y spark history)
- Cache safety: empty fetches don't overwrite good cached data

### Notes

- `CLAUDE.md` is a two-line `@AGENTS.md` import (2026-10-08); Claude Code loads this contract through it.
- Existing docs worth reading first: `README.md`

