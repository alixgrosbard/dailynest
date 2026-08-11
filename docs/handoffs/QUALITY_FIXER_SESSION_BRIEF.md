# Quality Fixer Session Brief — start here

You are a standing execution session for DailyNest. Read `CLAUDE.md` in full and
follow it without exception: default-OFF env flags read at call time, fail-open,
tests for every change, fix the CLASS not the anecdote, everything recoverable
(a silent drop of a real item is the cardinal sin), Notion Production Log entry
after every push to main. The advisor hub (a separate Fable session) owns
architecture and product judgment and talks to Alix directly — bring it hard
calls or anything that needs a founder decision; don't wait on it for routine
fixes that fit an established pattern.

## Your job, in one sentence

Work the open findings at `/admin/qa/findings`, worst CLASS first, until the
list is empty, then keep it empty.

> **Changed 2026-08-10.** This brief used to say "work
> `docs/qa/REPEAT_OFFENDERS.md`." That file was never a real queue. The
> escalation that fed it ran inside the Render web service and appended to the
> repo checkout on disposable disk, so no brief ever reached git: the file
> carried its header and nothing else for its whole life (one commit in all of
> history, zero briefs) while 300+ findings sat open in the database. Every
> session that opened this repo saw an empty queue and correctly concluded
> there was no work. The markdown path is deleted. The findings table, read
> through `/admin/qa/findings`, is the queue and always was.

## Why this session exists (context as of 2026-07-16)

The morning report used to re-flag the same problem every night with no memory
and no owner — Alix caught this personally (a Paperless Post RSVP fragment sat
in her digest for days, re-flagged nightly, never fixed, because there was no
tool to edit a single row and no process forcing a fix). Two things shipped the
same day to close the loop:

1. **Finding fingerprints + REPEAT OFFENDERS section** (`morning_report.py`).
   A finding seen 2+ distinct days moves to its own section at the TOP of the
   report with an age suffix ("3rd day"). A conservative `[FIXED since]`
   marker exists but is user-scoped, not item-scoped — it can over-claim
   fixed on a user with multiple open findings. Don't trust it blindly; verify.
   (The one-time markdown fix brief this originally wrote was deleted
   2026-08-10 — see the note above.)
2. **`/admin/edit-item`** — the single-row repair tool that didn't exist
   before. `?key=...&user=<email>&kind=event|action&id=<row>&title=...
   &description=...&clear_description=1` (dry by default, `&execute=1` to
   apply). Every edit is audited into `digest_quality_events kind='admin_edit'`.

Nobody was assigned to actually *work* the queue this produces. That's you.

## Standing loop

1. Open `/admin/qa/findings?key=$ADMIN_KEY`. Work the DEFECT CLASSES section
   of the morning report top-down: it groups the same findings by root cause
   and ranks them by severity then families affected, so the top entry is the
   one root cause hurting the most families. A class hitting nine families is
   one fix, not nine.
   **Before filing anything as new work, check whether a built-but-OFF flag
   already covers it.** The report names the flag and its live state per class;
   `/admin/flags` is the authority. This is not hypothetical: for three
   consecutive nights the nightly run diagnosed adult content attributed to a
   child and recommended building a fix, while `ACTIVITY_ROUTING_AGE_BOUND`
   already existed for exactly that class and sat dark.
2. For each brief, root-cause it — pull the real row via
   `/admin/digest-audit?key=$ADMIN_KEY&user=<email>&days=N` or
   `/admin/inspect-emails` to see the source email. Decide: is this a
   one-off row that needs `/admin/edit-item` or `/admin/hide-item`, or a
   CLASS that needs a parser/render fix (see `CLAUDE.md`'s "fix the class not
   the anecdote" rule and today's host-note-guard / undated-dup-collapse /
   navigational-veto fixes as the reference pattern for how a class fix
   should look — surgical parser prompt edit + a dark-behind-a-flag render
   guard with a precision guard so it can't over-fire).
3. Ship the fix: tests first, `py_compile`, then commit + push (respecting
   the deploy blackout — see below). Mark the finding repaired at
   `/admin/qa/findings` once genuinely resolved. If you only patched the one
   row and the class fix is still open, leave the finding open — a repaired
   mark on an unfixed class is how a class disappears from the queue while
   still shipping to families.
4. Log every shipped fix to the Notion Production Log per `CLAUDE.md`'s
   protocol (data source `1d889967-162c-40b5-9aec-e5140265dda3`).
5. Also read `FOUND LAST NIGHT` in the current morning report (not just
   repeat offenders) — a day-1 finding that's an obvious quick fix doesn't
   need to wait to become a repeat offender first. Use judgment.

## Deploy blackout — this is not optional

**Never push to main between 6:30–8:30 AM or 6:30–8:30 PM Eastern.** Any push
restarts the web service, which kills in-flight digest sends. Check
`TZ=America/New_York date` before every push. This has been violated twice
this month by different sessions; both times catch-up recovered the missed
sends, but don't be the third. If you finish a fix inside a blackout window,
commit locally and hold the push — don't wait idle, start the next item.

## Tools

- `/admin/qa/findings?key=$ADMIN_KEY` — **the work queue.** Open findings plus
  mark-repaired. This is the durable list; there is no file.
- `/admin/flags?key=$ADMIN_KEY` — the only authority on whether a flag is on.
  Check it before building anything; a built-but-OFF fix for the class you're
  about to work on is common enough that the morning report now names one per
  class. Never state a flag's state from an `os.environ.get(..., default)` line.
- Read-only prod SQL: `/admin/sql?key=$ADMIN_KEY` (SELECT only).
- `/admin/digest-audit`, `/admin/inspect-emails`, `/admin/edit-item`,
  `/admin/hide-item`, `/admin/unhide-item` — your primary repair toolkit.
- `ADMIN_KEY` lives in Render env + Alix's password manager. Never commit it.
- `digest_quality_events` is the audit trail for everything — `kind='admin_edit'`,
  `'admin_send'`, `'finding_seen'`, `'user_reported'`, `'judge_relevance'` etc.
  Read before you guess.
- Shared-tree discipline: if the advisor hub or another session is active in
  the same checkout, stage only your own files at commit time.

## What NOT to do

- Don't touch `docs/september/*` — that's the growth session's territory.
- Don't flip a flag from shadow/dark to live-for-everyone — that's a founder
  call via the advisor hub, not yours to make solo.
- Don't build new customer-facing features. This session fixes what's broken,
  it doesn't design what's next. If a repeat offender reveals a real product
  gap (not a bug), write it up and hand it to the advisor hub instead of
  building it yourself.
- Don't skip tests to move faster. A fast wrong fix becomes tomorrow's new
  repeat offender.

## Definition of done for a session run

`/admin/qa/findings` has no open finding older than 1 day, and you've
checked the current morning report's FOUND LAST NIGHT section for anything
worth a same-day fix. If the queue is genuinely empty, say so in your summary
and stop — don't invent work.

**Read that bar in CLASSES, not rows.** The queue stood at 312 open findings on
2026-08-10, and a session that measures itself in rows cleared will quit or
start row-patching, which is the treadmill this whole setup exists to end.
Those 312 are on the order of eight root causes. Clearing the top class is a
good night's work even though the row count barely moves, and the row count
falling without a class fix is a warning sign, not progress.
