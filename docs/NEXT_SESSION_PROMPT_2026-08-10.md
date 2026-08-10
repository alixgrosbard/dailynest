# Next-session prompt — paste the block below into a fresh Claude Code session

Written 2026-08-09 at the end of an expensive session (~$960 of Claude Code
spend in one night, vs $42.52/day for the product itself). Keep the next one
short and focused. Everything needed is written down; nothing lives only in a
transcript.

---

## PASTE FROM HERE

You are working on DailyNest. Read `CLAUDE.md` first, then
`docs/OVERNIGHT_PLAN_2026-08-09.md`, then this prompt's task list.

### THE GOAL — why any of this matters

DailyNest reads a parent's inbox and sends one daily briefing of what their
kids actually need. The product lives or dies on the quality of that briefing.
Two failures matter more than everything else combined:

1. **A confident, specific, WRONG claim about a named child.** ("Register
   Harrison for adult beginner tennis" — real, 2026-08-07.) This is the worst
   thing the product can do, because a parent trusts a named claim.
2. **Silently losing something real.** An item that vanishes with no trace is
   worse than one that renders imperfectly. The north star is: never filter
   plausible kid content. A parent's own kid's school in the hidden list is a
   blocking defect, not a precision tradeoff.

Everything below serves those two. When in doubt, prefer "renders slightly
wrong" over "disappears," and prefer "we abstained" over "we guessed a kid."

### HARD RULES (non-negotiable)

- **Deploys are MANUAL.** Pushing to `main` ships nothing. Saving an env var in
  Render DOES restart the service (= a brief outage). Never say something is
  "live" without checking `curl https://dailynest.io/health` for the commit.
- **Single gunicorn worker.** One slow request takes the WHOLE SITE down. We
  caused three outages in 24h doing this (75s bench call; a 4-5 min outage from
  `/admin/grade-rescue-sweep`; and one at 10:16 UTC, 44 minutes before an
  11:00 UTC send window). Heavy admin calls ONLY in the 02:00-08:00 UTC quiet
  window, health-check 200 before and after, and never load `/admin` (heavy
  full-page render) — use `/admin/sql` (read-only, `mode=ro`) instead.
- **Send windows to avoid:** 11:00 UTC (26 users) and 23:00 UTC (20 users).
- **Every new flag: default OFF, read at call time, OFF proven byte-identical
  BY A DIFF TEST (not claimed), with a stated sunset condition.**
- **No `git stash` / `reset` / tree-wide `checkout --` in the shared checkout.**
  Use `git worktree add` or agent `isolation: "worktree"`.
- **Do NOT wire the sender-kid binding aggregator.** Standing blocker: its
  dry-run would have bound a mother's work correspondent to her 10-year-old.
- **Verification standard for anything touching model/attribution behavior:**
  tests passing is explicitly INSUFFICIENT. Prove it against the real model
  with real specimens via the bench before shipping.

### NOTION — BOTH DATABASES, EVERY SESSION, WITHOUT BEING ASKED

This is a standing founder rule, not optional and not batched to the end.

- **Production Log** — data source `1d889967-162c-40b5-9aec-e5140265dda3`.
  One row per shipped change, written WHEN IT LANDS. Fields: `What`,
  `date:Date:start`, `Type` (Fix shipped / Revert / Data cleanup / Diagnosis /
  Discovery), `Status`, `Commit`, `Theme` (JSON array), `AI Summary` (why +
  what), `Needs verification`. Add a `Recurrence check` SQL (a
  `SELECT count(*)` returning 0 when healthy) when the fix is DB-observable —
  verify it parses against the real schema first.
- **Roadmap** — data source `b9c83210-b7a4-4ecb-972e-e8d127fd81ec`. READ IT
  FIRST (several rows below are already filed with full detail). Tick `Done`
  = `__YES__`, set `Status` = `Shipped` and `date:Date Shipped:start` when you
  finish something. ADD a row for anything named but not done. `Killed` +
  reason for anything decided against. Do not restructure her board or rewrite
  her titles.
- `Phase` must be one of: Reframe / Kid Timeline / Year-in-Review / Onboarding
  / Launch / Infrastructure. ("Admin tools" is NOT a valid Phase — it's a
  Theme.)

### THE WORK, IN PRIORITY ORDER

**1. Ship the attribution fix (P0 — the wrong-kid class).**
Built and tested on branch `feat/attribution-abstention` (worktree
`.claude/worktrees/agent-a14ccdd9973441776`), 4 commits, NOT pushed, nothing
flipped. 61 new tests pass; OFF-state byte-identity proven by diff against a
pre-change export; full suite 11,905 passed / 15 pre-existing failures
(identical on the base commit).

What it does: three functions in `claude_parser.py`
(`_enforce_school_promotion`, `_enforce_sender_history_routing`,
`_enforce_activity_routing`) promote an Unknown/Family item to a specific kid
on a single keyword match with no check that the content suits that kid. They
run unflagged for 100% of users and can OVERRULE a correct model abstention.
The fix makes the model's judgment authoritative.

Remaining steps:
  a. **Fix nothing, run the bench.** `/admin/activity-routing/bench` (async:
     it returns a `run_id`, poll `/admin/activity-routing/bench/status`).
     Quiet window only. The bench's date-rot was fixed (specimens are now
     relative to run date), so **re-baseline with flags OFF first** — the
     2026-08-08 baseline (1/4 PASS) is NOT comparable any more.
  b. Add the two real Piedmont specimens from the 2026-08-09 report (Roadmap
     row "Confirm: the lcfreeman news-item MIS-ATTRIBUTION...") — this tells
     you FOR FREE whether the wrong-kid half of that bug is already fixed.
  c. If green: merge, then flip IN THIS ORDER, one at a time:
     `DEDUP_SCOPE_ASYMMETRY_GUARD=1` → `SHARED_PROGRAM_CONTEXT=1` →
     `PROMOTION_RESPECTS_ABSTENTION=1`. The first one is a SHIP BLOCKER for
     the third: without it, a de-promoted item can fold into a sibling's
     already-dismissed twin and vanish with no trace (never stored, never
     hidden, never in the footer). Order is a safety property.
  d. `MODEL_ABSTENTION_POLICY` is a one-constant switch (does `Family` count
     as abstention, or only `Unknown`?). It was deliberately left undecided —
     decide it on the shadow `would_withhold` numbers the OFF state logs, not
     on argument.

**2. Retro preview, then founder approval (recovers real lost items).**
Fixes only apply forward; whatever a broken rule already hid stays hidden.
`RETRO_REPLAY_ENABLED` is already ON in prod. Two READ-ONLY dry-runs, quiet
window, one at a time, health-check between:
  - `/admin/grade-rescue-sweep?key=...&mode=both`
  - `/admin/retro-replay?key=...&reason=family_noise`
Summarize in plain language: how many wrongly-hidden items, across how many
families, with example titles. **DO NOT pass `execute=1`.** The un-hide waits
for the founder's explicit yes on the numbers. (The grade sweep caused a 4-5
minute outage on 2026-08-08 when run outside the quiet window — respect it.)

**3. Check amycherie738's first scheduled digest** (Roadmap row "CHECK
2026-08-10"). After 12:00 UTC. Did an email actually reach her AND did a
`digest_jobs` row with `trigger_source='scheduled'` appear? Those are two
different things; the second is what reveals whether the scheduler ever
registered her.

**4. The news-bulletin classification bug** (Roadmap, P1). A town news
headline became a personal "Due tomorrow" task. Do item 1's bench FIRST — it
may already fix the attribution half, leaving only the classification half.
Length-capping the SMS is the WRONG fix: the house rule is that a due-tomorrow
text names every item and never says "plus N more."

**NOT NOW, deliberately:** B1 Phase 3 (the weekly-number repoint — it has
three hard gates filed on the Roadmap, and a bare import swap would publish
false-reassuring zeros); the Sonnet 5 comparison (needs the grader baseline
first, plus founder budget sign-off ~$150-250); prompt caching on the judge
(re-measure first — `JUDGE_RENDER_ENABLED=0` was flipped 2026-08-09 and should
have removed most of the volume).

### COST DISCIPLINE (the founder raised this directly)

The last session cost ~$960 in one night, against a product baseline of
$42.52/day. Drivers: very long sessions (every turn re-bills the whole
transcript), several parallel agents (each is a full session), reading huge
files, and pasting large query results into the conversation.

So: **prefer one agent at a time and only when the work is genuinely hard.
Query for a number rather than dumping a table. Read the specific lines you
need, not whole 33,000-line files. End the session when the work is done
rather than letting it run.** Verify `JUDGE_RENDER_ENABLED` is still off and
report the new 24h product spend once (one `/admin/sql` call) so the saving
is confirmed with data.

### STYLE (founder's standing instruction)

Short sentences. No preamble, no narration, no em dashes. Run the tools, then
give the result. Report ONLY when something is COMPLETE or you need a decision
from her — not a running commentary. Explain like she's five: plain words,
lead with the answer. If you get something wrong, say so plainly and correct
it; do not quietly move on.

## PASTE TO HERE
