# Fix duplicate briefings — three separate holes, one function

Copy everything below into a new session.

---

## What you are fixing

On **2026-08-31, eleven customers got the same briefing more than once.** Some got it
four times. This is the second day running. Two fixes already shipped and neither
covers what is left, so read "Already done" before writing code.

Measured from Resend (every send on Aug 31, tallied per recipient):

| Who | Copies | Times (UTC) | Cause |
|---|---|---|---|
| beckykatzdavis | 4 | 22:22, 22:33, 23:07, 23:53 | **A** |
| lcfreeman | 3 | 13:24, 13:51, 14:18 | **C** |
| skreismann | 3 | 04:37, 11:17, 21:08 | **B** |
| alixgrosbard | 2 | 04:37, 11:17 | **C** |
| aarongrosbard | 2 | 04:37, 11:17 | **C** |
| blairfrosenberg | 2 | 15:40, 19:04 | **C** |
| felicia.me3 | 2 | 09:32, 19:47 | **B** |
| maisiedority.ugc | 2 | 10:11, 16:26 | **B** |
| allison.hamilton33 | 2 | 22:58, 23:54 | **A** |
| patryfa | 2 | 14:01, 14:12 | unverified |
| jkorver79 | 2 | 11:22, 19:48 | possibly legitimate |

~9 households out of ~50. Several second copies carry a `· Aug 31` suffix — that is the
repeat-subject stamp, so the system knew it was resending the same subject and sent anyway.

---

## The three causes

All three live around `main._already_sent_recently` (main.py ~line 863) and
`_DUP_GUARD_TRIGGERS = ('scheduled', 'catch_up')` (main.py ~line 843).

### A. Admin/manual sends skip the duplicate guard entirely

`_already_sent_recently` reads the job's `trigger_source` and returns `False`
immediately unless it is `scheduled` or `catch_up`. `/admin/send-digest/<email>`
(web_server.py:39920) creates its job with `trigger_source='admin'`. So an
admin-triggered send has **no duplicate protection at all**.

The comment says this is deliberate — "Manual / direct / initial_scan sends are
deliberate and never skipped" — and for a human clicking once that is right.

**It is not a human.** Verified in the logs: an automated client
(`User-Agent: Python-urllib/3.12`, via Cloudflare IPs) is hitting
`/admin/customer/<email>` and `/admin/send-digest/<email>` in a loop across multiple
customers. For Allison: `GET /admin/send-digest/allison.hamilton33@gmail.com` at
22:29:12 → job `72f98efa` → real email at 22:58. Her `/admin/customer/` page was
polled at 22:26, 22:26, 22:29, 22:39, 22:43 ×2, 22:51, 22:51, 22:52, 22:59, 23:00,
23:03, 23:17.

Becky had **six overlapping admin-triggered jobs** chained by orphan-retries from
20:15 onward; three of them finished and each mailed her.

**Ask Alix what that script is before assuming it is safe to keep running.** It is
not the Claude sessions doing this. Fixing the guard is still correct regardless.

### B. The 6-hour window is shorter than a day

When the guard *does* apply, it only skips if a letter went out in the last
**6 hours** (`_DUP_GUARD_WINDOW_HOURS = 6`). A catch-up that fires late in the day
falls outside it.

Felicia: real morning briefing at 09:32. At 19:23 the watchdog gave up on a stale
`catch_up` job ("this family has no letter unless recovery sends one"). At 19:38
`[Scheduler] Catching up missed digest` started a fresh job → second copy at 19:47.
**10 hours after the first**, so the window had long expired.

Same shape: maisiedority (6h15m), jkorver79 (8h), skreismann (6h40m).

The right question is not "in the last 6 hours" but **"already today, in the
family's own timezone"**. `digest_recovery.has_letter_today` already asks that
question — reuse it rather than writing a second one (measurement-parity rule).

### C. The send is not recorded until every recipient is mailed

`digest_sender.generate_and_send` loops recipients, then calls `db.log_digest(...)`
(digest_sender.py ~line 5358) **after the loop**. `digest_history` is the only
evidence `_already_sent_recently` and the watchdog's success-check read.

If the process dies between "Resend accepted it" and `log_digest`, the letter is in
the customer's inbox and **the system has no idea**. Every guard then reads "never
sent" and sends again.

Proof: Blair's 15:40 copy reached her but her co-parent Matt never got that one —
the worker died mid-loop. No `Email sent to` log line for it either. Same for
Lauren's 13:24 copy.

**Fix: record the send as soon as the first recipient succeeds**, not after all of
them. A crash after that leaves evidence. Be careful — `log_digest` returns the row
id used by the render-manifest persist, and it stores `primary_resend_id_to_log`
from the first recipient, so an early write needs to keep both working.

---

## Already done — do not redo

- **PR #278** (merged, live): "See email" links resolve by subject proof, not the
  model's email index. Working — `[source-link]` logs show 100% resolved, 0 unresolved.
- **PR #282** (merged, live, commit `29ea1a9`): watchdog fixes —
  success-check spans the job's whole life (was a 15-min window),
  `STALE_DIGEST_JOB_MINUTES` 25→40 (measured: letters take up to 24.1 min),
  and every state transition is an atomic claim so overlapping sweeps cannot each
  spawn a retry. **This is working** — you will see
  `[Watchdog] Job … auto-resolved from digest_history` in the logs, and orphan kills
  dropped from constant to ~4/hour.
- **Instance raised 1c-2g → 2c-4g** by the founder.

**Known gap in #282, worth fixing here:** auto-resolving a job marks the database
row, but does **not** stop the already-running thread. Becky's 23:07 copy came from
job `77862247` which was auto-resolved at 23:00:00 and mailed her seven minutes later.

---

## Still open, NOT in scope for this task (leave alone, they are on the Roadmap)

- **Memory leak.** On the 4 GB box memory climbed 1.9 GB → 2.75 GB in one hour
  overnight and never came back down; workers still died ~18 times between 22:56 and
  23:42 (`Worker (pid:N) exited with code 255`, no traceback). 4 GB bought hours, not
  a fix. This is what keeps causing the kills behind cause C. Separate task.
- `get_digest_job` / `get_latest_digest_job` both call `expire_stale_digest_jobs` and
  throw away the retry it returns, so a dashboard poll can silently eat a stuck job's
  one retry. Pre-existing, leans toward too few letters. Roadmap P2.

---

## How to work

- Branch off latest `main`. Do **not** push to `main` directly.
- `python3 -m pytest tests -q --ignore=tests/test_blog_publish_now.py`.
  **31 failures are pre-existing** in this container (missing `psycopg`,
  `apscheduler`, `PIL`). Verify by running the same files in a clean worktree at
  `origin/main` and diffing the failure lists — do not assume, and do not "fix" them.
- Any change to `database.py` must be mirrored in `database_pg.py`, with a test that
  greps both (measurement-parity rule — see `tests/test_watchdog_orphan_claim.py`).
- Write tests that **fail on `main`**. Prove it by running them in a worktree at
  `origin/main` before you claim the fix works.
- **Never `git stash` / `git reset` / tree-wide `git checkout --`** — shared checkout,
  house rule.

## Deploying

- Auto-deploy is OFF. Merging does not ship. Use Render MCP `trigger_deploy`.
- **Never deploy inside a send window.** 11:00–12:00 UTC (26 families) and
  23:00–00:00 UTC (20 families) are the two waves. A restart kills every letter being
  written — that is cause C firing on purpose.
- Before restarting, check Render logs for in-flight `[oneshot] LIVE path for` with no
  matching `Email sent to` yet. Killing a job that has **not** sent costs a delay;
  killing one that **has** sent creates a duplicate.

## Verifying it worked

Grade the next 7am ET wave (11:00–12:00 UTC) from **Resend**, not from tests:
1. Any recipient with two briefings? Name them.
2. `[Watchdog] … marked orphan` count, and no job id appearing twice.
3. `[dup-send-guard] SKIP` lines — after this fix there should be *more* of them.
4. Confirm `[source-link] … unresolved=0` still holds.

## Boards (required, not optional)

Cursor Tasks (`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`) card before code.
Production Log (`collection://1d889967-162c-40b5-9aec-e5140265dda3`) row the day it
ships. Roadmap (`collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec`) for anything
named and not done. Plain English, no flag names, no file paths.

## The bar

A parent getting the same letter twice is worse than getting it late. But a parent
getting **nothing** is worse than both — `DIGEST_RETRY_LADDER` exists because a
killed retry once left a family with no letter at all. Do not close the duplicate
hole by making silence more likely. Where you must choose, prefer one late letter
over either a duplicate or a silence, and say plainly which trade you made.
