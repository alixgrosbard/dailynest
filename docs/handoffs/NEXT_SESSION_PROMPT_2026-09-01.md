# Copy-paste prompt for the next session

> Scope note: the **dead Gmail connections** and the **Postgres migration**
> have their own sessions. This prompt deliberately does not cover them —
> if you start on either you will collide with someone. The Gmail one is
> `docs/handoffs/PROMPT_GMAIL_DISCONNECTED_2026-09-01.md`.

---

Read `docs/handoffs/SESSION_HANDOFF_2026-09-01_DELAYED_DIGESTS.md` first,
then `docs/handoffs/CRASH_DIAGNOSIS_2026-09-01_EXIT_255.md`. Everything
below assumes you have read both.

## Your job

**Prove the pre-builder worked, or find out how it didn't.** That is the
whole remit. It shipped to every family on 2026-09-01 after a same-day
rollback, and nobody has yet read a full night of it. Nothing else on the
list matters until this is answered.

## What changed and why

Customers were losing whole briefings, not just getting them late.
Letters were written at send time, writing takes 7–15 minutes, and
anything that restarted the box in that window destroyed the letter —
digests run in daemon threads, so gunicorn's graceful timeout does
nothing for them. Meg Roth's letter was built and killed four times in
one evening and she got nothing.

Fixed by building every letter 4–5 hours early, checking it, parking it,
and mailing those exact bytes at the family's slot:

| Setting | Value | What it does |
|---|---|---|
| `FREEZE_COHORT_HOURS` | `0..23` | Which local send hours pre-build. Empty = old behaviour, the rollback |
| `FREEZE_LEAD_HOURS` | `5` | How early. A 7am slot builds from ~2am |
| `STALE_DIGEST_JOB_MINUTES` | `75` | Watchdog patience. Was a hardcoded 40 and was killing slow-but-working letters |
| `DIGEST_MAX_ORPHAN_RETRIES` | `4` | Was 2. Meg died at exactly "gave up after 2" |

Alix accepted the freshness trade explicitly: *"It's ok to miss emails."*

## How to actually check it

Not by vibes, and not from an absence of alarms.

1. **Did each family's letter come from parked bytes?** A released freeze
   mints a `digest_jobs` row with `trigger_source='freeze_release'`
   (`web_server.py:_release_expired_review_holds`). A family with a
   letter today and no such row was built fresh at their slot — the old
   way — and that is a miss even though they got mail.
2. **Did anything send early?** The Sep 1 bug. Look for
   `[freeze] build dispatched for <email>` followed by
   `Email sent to <same address>` within minutes instead of hours. If you
   see it, set `FREEZE_COHORT_HOURS=""` immediately and tell Alix; that
   is a customer getting a letter hours before their slot.
3. **Did anyone get nothing?** Cross the active roster against
   `digest_history` for today in each family's own timezone. Watch new
   signups especially — their first two letters take a different path
   (`FIRST_LETTER_FREEZE`, first two only).
4. **Was the content still good?** Grade the **Resend HTML**. Never the
   plain-text part, never `digest_history`, never a local preview — the
   text part is a different renderer and lies. If you cannot pull the
   Resend HTML, say it is unmeasured rather than guessing.
5. **Was anything held?** `/admin/freeze?key=…` lists parked letters.
   `POST /admin/freeze/discard` rejects a bad one without a restart —
   that route exists precisely so you are not forced to deploy at a
   forbidden hour.

Report the count, not an impression: how many families, how many from
parked bytes, how many late, how many missing.

## What is NOT verified

- **That pre-building parks fleet-wide.** Turned on 16:35 UTC Sep 1,
  hours after being rolled back the same day for mailing one family's
  letter five hours early. The fix is tested; the night is not.
- **That the link fix is invisible to parents.** It only skips following
  links inside bulk marketing mail, but it shipped the same day, so the
  morning carries two changes. If a camp row loses detail it used to
  have, suspect it: `CAMP_LINK_SKIP_MARKETING=0`.
- **That letters are on time.** There is still no measurement of lateness
  below the 30-minute alarm. Sep 1's median was +25 minutes and nothing
  reported it. "No alarms" is not evidence.

## The rest of the open list — smaller than it looks

1. **The "site keeps dying" P0 is closed. Do not reopen it.** Those
   exit-255 lines are a gunicorn log artifact: the arbiter logs
   `Worker (pid:N) exited with code 255` for *any* child it reaps, before
   checking whether that pid was ever one of its workers. In the
   80-minute window carrying 22 of them there is not one `Booting worker`
   line and `/health` never gapped. The worker never died and no letter
   was ever lost to them. What is left is P2: find which dependency forks
   the children, then stop counting these as crashes. **Do not hunt a
   memory leak or tune gunicorn timeouts on the strength of these lines.**
2. **P2 — no lateness measurement.** See above. Probably the highest-value
   thing to build once verification is done, because without it every
   future "is it fixed?" is guesswork.
3. **P3 — `test_event_vs_task.py`** 3000-char budget test fails on certain
   dates. Pre-existing; fails on untouched `origin/main` too.

## Rules that bit last time

- **Never deploy or save a Render env var inside a send window.** Both
  restart the box and kill every letter mid-flight. Check
  `https://dailynest.io/deploy-safety` (no key needed) — a briefing in
  flight outranks the clock in both directions. Busy: 11:00–12:00 UTC
  (26 families) and 23:00–00:00 UTC (20). Clear: 02:00–08:00 UTC minus
  07:15–07:50.
- **A quiet log is not a hung job.** Model calls go silent 20+ minutes.
  Last session killed a customer's fifth letter by reading 17 quiet
  minutes as dead, after promising to wait.
- **Merged is not live.** Auto-deploy is off. `curl
  https://dailynest.io/health` returns the running SHA; compare it to
  `git rev-parse origin/main`.
- **Widen every gate together.** The Sep 1 early-send bug was two of
  three gates moved. If you widen a flag's scope, test the *end* of the
  path, not just the entrance — the old suite covered both dispatch gates
  and never the park path, which is exactly where the bug lived.
- **Tests passing is not safety.** They passed on the change that mailed
  a letter five hours early.
- No `git stash`, `git reset`, or tree-wide `git checkout --` in this
  checkout. Save state with local commits.
- Never paste `ADMIN_KEY` into git or chat.

## Notion, every session, without being asked

`CLAUDE.md` standing rule. Three boards, written **when the thing
happens**, not at the end — last session wrote two of them late and it is
recorded as a miss.

- **Cursor Tasks** `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee` —
  a card *before* the code, updated when a PR exists, when it merges, and
  when `/health` says it is live.
- **Production Log** `collection://1d889967-162c-40b5-9aec-e5140265dda3`
  — one row per shipped change, same day. A record of what is **done**;
  anything with work left is a Roadmap row instead.
- **🗺️ Roadmap** `collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec` —
  tick `Done` on anything finished, add a row for anything named and not
  done so it does not live only in Alix's head.

Rows already written for the Sep 1 work are in Part 7 of the handoff doc.
Do not duplicate them.

**Talk to Alix like she's 5. Answer only. A few short sentences. Never a
play-by-play.**
