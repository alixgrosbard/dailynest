# DailyNest — Builder's Brief

*Orientation for a new agent or engineer joining to build and to check.*

**Compiled 28 Aug 2026 from `main` @ `7634109`, the Production Log, the Roadmap board, and `CLAUDE.md`.**

> `CLAUDE.md` is the long-form contract and is more current than any summary.
> **When this file and `CLAUDE.md` disagree, `CLAUDE.md` wins.** This brief exists to
> get someone productive in twenty minutes, not to replace it.

---

## 1. The product in one screen

DailyNest reads a parent's Gmail, finds the school and activity mail buried in it, and
sends one clean briefing every morning: what's happening today, what needs them, what's
coming. Kids aged 5–12. Suburban moms in NYC, LA, DC. $240/year, 30-day free trial. Live
at **dailynest.io**.

The customer is a tired parent at 7am. She is not going to audit anything. She reads the
letter, does the one thing, and closes it.

> **Dropping a real kid item is the cardinal sin. A duplicate to-do is annoying. A missed
> field-trip form loses the customer.**

That rule has a name in the codebase — `north-star-never-filter-plausible-kid-content` —
and it settles most arguments. Precision is worth having; it is never worth a missing
item. When you're weighing a fix, the question is which direction the failure runs.

---

## 2. Two engines, mid-cutover

This is the single most important thing to hold. There are **two ways a letter gets
written**, and which one a family is on changes what code even runs.

### 1.0 — the filter pile (legacy, shrinking)

A classifier decides if each email is kid-related, a parser extracts events and to-dos,
then a long chain of promoters, guards and filters shapes the result before a renderer
builds the HTML.

It works, but it accreted about thirty behavior switches. The rule moratorium in
`docs/CONVERGENCE_PLAN.md` is still in force for it: **do not add a new scanner tier.**

### 2.0 — "oneshot" (the future, most families now)

One model call reads a window of the actual inbox and writes the whole briefing. No
parser, no promoters, no filter chain. Then a second model from a *different vendor*
reads the letter back before it sends.

| Stage | What happens |
|---|---|
| **Gather** | Pull the inbox window. Plus card images when the email text has no date. A family's first letter looks back to May 1. |
| **Write** | Grok writes the briefing (`grok-4.6`, via `ONESHOT_XAI_ENABLED`). **Not deterministic** — two runs 8 minutes apart produced 16 rows and 15. |
| **Check** | A different house reads it back. ChatGPT `gpt-5.6-sol` by default (`CHECK_VENDOR`). Runs inline, in seconds, before persist. Grok must never grade Grok. |
| **Act** | Each finding carries its own action: relabel · fold · undate · hide-recoverably · demote. **Never delete.** |
| **Grade** | Score it, repair it, then promote the family. Nightly waves move families 1.0 → 2.0, capped at 12/day, targeting 2 September. |

Two properties of the checker are load-bearing and easy to break:

1. **It fixes, it never blocks.** There is no waiting room and no human in the loop —
   that was cut on 16 Aug, deliberately. Do not rebuild it.
2. **A wrong kid blanks the name tag; it does not delete the row.** A checker that
   responds to "wrong kid" by removing a real event is the cardinal sin firing on the
   most common failure class.

---

## 3. Where things live

179 Python modules at the root, 805 test files. Flat and grep-able rather than deeply
structured — that's a choice, keep it. `web_server.py` is 46,434 lines and 455 routes;
verify with `wc -l` before quoting a number, it grows weekly.

| File | What it does |
|---|---|
| `oneshot_digest.py` | Digest 2.0. The writer prompt, the checker, the rubric. **Start here.** |
| `digest_sender.py` | Builds the letter HTML. The renderer 1.0 and 2.0 share. |
| `main.py` | Per-user pipeline entry (`run_digest_for_user`). Where the two engines fork. |
| `web_server.py` | Every Flask route — dashboard, onboarding, billing, and all admin tooling. |
| `database.py` | SQLite schema and access. Migrations live inline in `_init_db()`. |
| `llm_client.py` | Vendor routing. Writer vs checker houses. |
| `letter_grader.py` | Mechanical grading — dupes, truncation, wrong kid, grade bands. |
| `letter_repair.py` | Fixes what the grader finds, in the store, recoverably. |
| `oneshot_cutover.py` | The nightly grade-then-promote waves. |
| `flag_rollout.py` | The flip plan: what's on, what's next, what we're waiting for. |
| `digest_policy_gate.py` | Compare four downstream policies on one frozen real-mail letter, without sending. |
| `wrong_hide_audit.py` | Measures what we *miss*, not what's wrong in the letter. |
| `claude_parser.py` | 1.0 extraction. Legacy, but still live for un-migrated families. |
| `smart_scanner.py` | 1.0 first-pass classifier. Under the rule moratorium. |
| `CLAUDE.md` | The long-form contract. Every flag, every sunset, every scar. |

---

## 4. Rules, and the incident that bought each one

None of these are style preferences. Each was paid for by a specific failure, so the
reason is attached — violate one and you will reproduce the incident.

### Never deploy inside a send window

Briefings run in daemon threads inside the web box. A restart kills them mid-letter with
nothing recorded — graceful timeouts do not help. Avoid **11:00–12:00 UTC** (26 families)
and **23:00–00:00 UTC** (20 families). Clear: 02:00–08:00 UTC, minus 07:15–07:50. Check
`/deploy-safety` first; a letter in flight outranks the clock in both directions.

> **26 Aug** — Three deploys landed at 11:05, 11:23 and 11:31. The founder's own briefing
> was killed, its retry was killed too, and nobody was told for 29 minutes.

### Deploys are batched. A merged fix is not live

Auto-deploy is off on purpose — the box has a disk, so every deploy takes the site down
for ~90 seconds. Push as you go, deploy once per bundle. **Never call something live
because it merged:** `/health` returns the deployed SHA, check it against `origin/main`.
Saving a Render env var also restarts the box, so a flag flip is the same check.

### Every flag is born OFF, and OFF is byte-identical

Read at call time so a flip needs no redeploy. One-flip rollback. Pin OFF-is-identical
with a test. And state the **sunset** at birth — what makes it safe to delete — because
nothing ever retires otherwise.

> **4 Aug** — An outside review counted ~30 flags added in one week against a stated
> moratorium. Roughly seventeen added, zero deleted.

### `/admin/flags` is the only truth about what's on

Never state a flag's live state by reading its `os.environ.get(..., default)` line — the
code default is not the prod value, and chained gates resolve in ways the source doesn't
show. If you can't reach the page, say you can't verify it. This has been gotten wrong
repeatedly.

### Grade the Resend HTML. Never the plain-text part

Gmail renders the HTML. The text part is a different renderer and can dump the whole store
("found 98 things") while the real letter is clean. Pull Resend `get-email` and read the
HTML — never a local preview, never `digest_history`. If you can't get it, say the letter
is unmeasured.

> **25 Aug** — A session graded a customer's Saturday letter from the plain-text dump and
> reported a problem that did not exist in what she actually received.

### No `git stash`, `git reset`, or tree-wide `git checkout --`

This is a shared checkout with several agents in it. Save state with local commits on your
own branch.

> **19 Jul** — A stash-stack shift wiped another session's uncommitted work.

### Never commit a live token

Letter fixtures carry real `/email/?u=&t=` and `/track?...&t=` links — plain HMACs over
`SECRET_KEY` with no expiry. A test now blocks every tracked text file. A token already
pushed is already exposed; rotating `SECRET_KEY` is the only thing that invalidates one.

> **27 Aug** — Twice in one night, the second time after a sanitizer existed and the README
> said to run it. Widening the pattern then found 41 more in a fixture already declared
> clean — one of them sitting on `main`.

### Migrations go inline in `database.py:_init_db()`

`CREATE TABLE IF NOT EXISTS` plus `try/except SELECT col` for new columns. No migrations
framework. Both DB backends share predicates by **import**, never by re-implementation —
the tests assert import identity so the two can't drift.

### Don't reformat unrelated code

`web_server.py` is long but flat. Keep it that way. Small, minimal diffs — the failure or
the comment, no more. Don't widen a PR on your own.

### Write the Notion boards as you work, not at the end

Three databases, every session, without being asked: **Cursor Tasks** (what's in flight),
the **Production Log** (one row per shipped change), and the **Roadmap** (tick `Done`, add
rows for anything deferred). Title and summary in words the founder would say to a friend
— no flag names, no file paths. Skipping them is a shipping defect.

---

## 5. Where we're pointed

### From patching rules to building instruments

The old habit was a new rule per defect, and it produced the filter pile. The current call
is **build a harness, not patches**. Almost nothing shipped in the last week was a rule —
it was measuring tools: one that tests a switch on real mail before a customer sees it,
one that says when to flip what, one that measures what we miss. An audit that needs a
spare afternoon never happens; an instrument runs.

### Review means fix, not wait

There is no human review step and there is not going to be one. The checker runs inline,
in seconds, before the letter is saved — so it can act inside the gap. **A review window
is only worth having if the fixer can act inside it.** Don't rebuild the old waiting room;
it waited 45 minutes and shipped the same letter.

### From "what's wrong in the letter" to "what's missing"

Every quality surface — checker, grader, spot-check — runs one direction: catching things
that shouldn't be there. Nothing asked whether something she *needed* failed to reach her.
In this system a miss is almost always a hide, since 2.0 routes junk to a recoverable
footer rather than deleting it. That pile has never been read. This is the newest and most
important direction.

### The letter is growing a memory

Measured on six families' real delivered mail: **about 27% of rows vanish overnight** with
nobody tapping anything — two of them were literally "First Day of School". Each morning
starts from a blank page. That number is what the memory work has to move.

### New, and genuinely novel: other AIs are writing into our input

Google Labs runs a daily-brief assistant that emails summaries into the parent's own
Gmail. It resurrected a July thread as today's fact and we repeated it; it also invented a
camp date. **The inbox is no longer just humans and schools.**

Worse, and unresolved: that assistant re-emitted *other customers'* children's names into
one parent's inbox. If our writer ever ingests one, we could show one family another
family's child.

---

## 6. The queue

| When | What |
|---|---|
| **Tonight** | Ship the pile in the quiet window — four merges are unshipped (double-clock-time fix, first-day-of-school, two careful-read PRs). Turn `FIRST_DAY_CONSERVE` on fleet-wide in the same restart. |
| **Tomorrow AM** | Grade the morning's letters against the live site, Resend HTML only. The 1:00am ET wave is the proof the cutover repair worked. |
| **This week** | Count the forgetting properly. Resend HTML, no title-only matching (it overcounts). Must land before anything gets frozen. |
| **This week** | Near-term events losing their dates — next build on the current engine, deliberately *not* bundled with the memory work. |
| **This week** | Write each letter ~15 minutes early so the fixer has a real gap. Touches the scheduler; never deploy it inside a send wave. |
| **This week** | Stop the grader blessing a hidden item. Must ship *after* the visible-coverage switch is confirmed on, or it makes families stick instead. |
| **This week** | Skip the machine round-up emails at gather. The shipped fix only helps when the assistant doesn't name the thing. It named Theme Day. |
| **After Labor Day** | The ledger — yesterday's letter becomes today's starting point. Spec on branch; step one is built and tested. |

### Standing risks worth knowing before you touch anything

- **A deploy can still kill a letter.** The retry and recovery pass are a net under the
  hole, not the hole closed. The real fix is moving briefing work off the web box.
- **The recoverable-hide promise is false for dated events.** A wrongly-hidden event is
  hard-deleted 3 days past its date; a to-do survives 30. A parent who doesn't open the
  digest in time has lost it permanently and untraceably.
- **The 2.0 writer is not deterministic.** Any A/B or grading comparison must run one
  briefing through two checks, never two briefings.
- **Half the fleet has no kid grades on file.** Every grade-scoped attribution fix is
  structurally inert for them.

---

## 7. Working here

**Reviews are wanted, not tolerated.** Two agents work this repo in parallel and review
each other, and in a single recent day each caught real defects in the other's code — a
diagnostic that could have altered a live customer's letter, a verification step
certifying evidence it couldn't trust, a guard that walked past 41 live tokens.
Adversarial reading of a diff is the highest-value thing you can do here.

**Prove it before you push.** Reproduce the failure first, then show the same check
passing. Run the repo's own fast checks. Re-read your diff looking for what would make CI
reject it. One validated push beats three speculative ones.

**Measure, don't assert.** "Fixed, don't worry" is not a status report here. Status leads
with a number from delivered mail. If you can't measure something, say it's unmeasured — a
claim nobody can check is worse than an admitted gap, and several defects hid for days
precisely because a silent failure looked identical to a clean pass.

**Write for the founder, not for engineers.** Plain words, lead with the answer, no jargon
she didn't use first. Board rows and summaries say what a parent would notice — never a
flag name or a file path.

---

## Where to go next

1. `CLAUDE.md` — the contract. Long, but every paragraph was bought.
2. `docs/DIGEST_THAT_WORKS_2026-08-14.md` — why 2.0 exists.
3. `docs/CONVERGENCE_PLAN.md` — the diagnosis, and the rule moratorium.
4. `docs/handoffs/` — the newest `SESSION_HANDOFF_*.md` is the real end-of-session record.
5. The Notion **Production Log** — one row per shipped change, the only complete
   engineering record.
