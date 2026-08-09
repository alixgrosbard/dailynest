# First-send quality plan — 2026-08-09

**Executor:** a Sonnet session, on a separate branch (`fix/first-send-quality`),
NOT on main until reviewed. Deploys are manual (founder policy); nothing here is
live until the founder deploys.

**Founder directives driving this plan (2026-08-08/09):**
1. "Someone clicking 'send digest' when it's their first time MUST trigger the
   AI quality check."
2. "Fix any errors found in this session that haven't been addressed."

## Context — what the 2026-08-08 investigation established

Three new signups (meg.r.roth, kwalsh686, tlesnick) plus one revived account
(amycherie738) exercised the first-touch redesign in prod. Findings, verified
in Render logs (not inferred):

- **Meg** tapped the dashboard "Send Digest Now" button (`POST /trigger-digest`)
  one minute before her digest went out, while her 30-day backfill was still
  running (backfill finished 75 min later). Her first digest was built from
  partial data. The first-digest AI review DID run on it
  (`[safety-gate] first-digest AI review: consuming 0 pre-computed finding(s)`
  + `PASS` in logs) — the review mechanism works on the manual path when a
  real digest renders.
- **Amy (amycherie738)** signed up email-first days earlier, never clicked the
  mailed connect link, and returned through the ordinary Google door. That path
  ADOPTS her half-finished account (`auth.py:_adopt_unclaimed_account`) and
  **never fires `_fire_first_digest_async`** → no 30-day backfill, no NewSignup
  founder alert. She then tapped "Send Digest Now"; the 24h scan found 0 kid
  emails; the **quiet-start branch replaced the empty digest and returned
  BEFORE the pre-send safety gate**, so neither the gate nor the first-digest
  AI review evaluated the send. Her actual 30 days held **150 kid-related
  emails** (hand-run backfill 2026-08-09 proved it) — "Quiet so far" was false.
- No other customer received a quiet-start/empty digest in the 30-day log
  window. The QA-report definition fix (quiet-start counts as received) already
  shipped as `a03ae26`.

## The requirement, precisely

Today the first-digest AI review runs on every first send **that renders a real
digest** (any trigger source — the sentinel is "no digest_history row", set in
`main.run_digest_for_user` via `_first_send_gate_sentinel`). The ONLY bypass is
the quiet-start branch, and the only way a first send produces a wrong
quiet-start is sending before the backfill has populated the account. Close
those two holes and directive #1 holds on every path.

## Work items (in order)

### Item 1 — Adoption path fires the first-digest pipeline
**Bug.** `auth.py:handle_oauth_callback`: the `adopted_id` branch (~line 401)
schedules drips but never fires `_fire_first_digest_async`. The
`is_connect_attach` branch in `web_server.py` (~line 3170) is the only
attach-time fire.

**Fix.** Return `is_adopted: True` in the callback result dict (alongside the
existing `is_new_user` computation, ~line 561). In `web_server.py`'s callback
handling, treat an adopted account exactly like `is_connect_attach`: fire
`_fire_first_digest_async(_uid, source='connect_attach')` (reuse the existing
source — it is the same "account first has an inbox" moment; a new source
string would re-open the multi-identity watchdog-race class the redesign
closed). The existing mailbox guard, atomic claim, and NewSignup alert inside
`_fire_first_digest_async` handle double-fires and not-yet-onboarded accounts —
do not duplicate those checks at the call site.

**Flag.** `ADOPTED_ACCOUNT_FIRST_DIGEST_FIRE`, default OFF, read at call time.
OFF = byte-identical current behavior. Sunset: pure bug fix — once ON 2 clean
weeks, delete the flag and make it the default.

**Tests.** New `tests/test_adopted_account_first_digest.py`: adopted+onboarded
fires exactly once (claim honored); adopted mid-onboarding follows the same
semantics as connect_attach; ordinary existing-user login never fires; flag OFF
is byte-identical.

### Item 2 — "Send Digest Now" waits for the first backfill
**Bug.** `web_server.py:/trigger-digest` (~line 9316) calls
`run_digest_for_user` directly, bypassing the first-send readiness gate that
lives in `run_digest_for_household`. A brand-new customer can trigger a
first digest mid-backfill (Meg: thin digest) or pre-backfill (Amy: false
quiet-start).

**Fix.** In the `/trigger-digest` route, BEFORE creating the job, when the user
has no `digest_history` row (same predicate as the sentinel — one indexed
EXISTS):
- If an `initial_scan` job for this user is `status='running'` → do not send;
  flash "We're still reading your last 30 days of email — your first briefing
  will arrive as soon as that finishes." and redirect. (The catch-up loop
  already delivers post-backfill; do not build a new queue.)
- If the user has NO initial_scan job at all AND has tokens (the Amy hole,
  pre-Item-1 accounts) → kick `_fire_first_digest_async(uid,
  source='connect_attach')` and show the same flash.
- Otherwise (backfill complete) → proceed exactly as today; the pre-render AI
  review + gate already run on this path (proven by Meg's logs).

Existing customers (any digest_history) are untouched. Fail-open: any error in
these checks sends as today.

**Flag.** `FIRST_SEND_BUTTON_AWAITS_BACKFILL`, default OFF, read at call time.
Sunset: once ON 2 clean weeks with no founder complaint about the flash
message, delete and make default.

**Tests.** New-user + running backfill → no job created, flash shown;
new-user + no backfill ever → backfill fired, no digest job; new-user +
completed backfill → sends (and the sentinel/AI-review wiring is asserted on
the DigestSender); existing user → unchanged; flag OFF → all paths unchanged.

### Item 3 — Quiet-start refuses to fire before the account has been read
**Bug.** `digest_sender.py:_maybe_send_quiet_start` (~line 3416, branch at
~3775) can claim "Quiet so far" for an account whose 30-day backfill never ran
or is still running — the Amy failure. It also returns before the safety gate
(~3856), so the send skips gate + review consumption.

**Fix (two parts).**
(a) Guard: inside `_maybe_send_quiet_start`, before claiming, return False
(fall through to normal handling) when the user has no COMPLETED
`initial_scan` job in `digest_jobs`. Never assert quiet before we have
actually looked. With Item 2 this is defense in depth (scheduled sends can
still race a slow backfill).
(b) Hygiene: when the quiet-start branch DOES fire, call
`digest_safety_gate.consume_first_digest_ai_findings(user_id)` and discard,
with a log line — the pre-render pass may have stashed findings for the
replaced render, and an orphaned stash must never be half-trusted later (the
1-hour TTL + per-run overwrite makes this currently-safe, but rely on
explicit consumption, not timing).

**Flag.** Part (a) behind `QUIET_START_REQUIRES_BACKFILL`, default OFF, read at
call time; sunset same as Item 2. Part (b) is unconditional hygiene (no
behavior change on any send that exists today).

**Tests.** Extend the quiet-start tests: no completed initial_scan → quiet-start
declines and normal empty handling proceeds; completed initial_scan + truly
empty → quiet-start fires as today; stash is consumed+discarded when it fires.

### Item 4 — Retire the `sync=1` admin-send footgun
**Error observed.** `/admin/send-digest/<email>?sync=1` runs the full
Gmail+Claude pipeline in the request thread of the single gunicorn sync worker;
on 2026-08-05 this failed Render's health check and 502'd the whole site.
(Separately observed: ordinary scheduled digests also block health checks —
that is an architecture question for the founder, NOT in scope here.)

**Fix.** Rename the param to `unsafe_sync=1` and have `sync=1` return
`{'error': 'sync mode blocks the only web worker; use unsafe_sync=1 only if
you accept a site-wide stall'}`. Grep for internal callers first
(`rg 'sync=1' --type py docs/`) and update any found.

**Tests.** Route test: `sync=1` → 400-with-explanation; `unsafe_sync=1` → old
behavior; async default unchanged.

### Item 5 — Verification gate for the branch
- Full test run of every touched file's test modules plus:
  `tests/test_first_digest_on_schedule.py`,
  `tests/test_first_digest_coverage_gate.py`,
  `tests/test_first_digest_ai_review.py`, `tests/test_layout_refresh_allowlist.py`,
  `tests/test_gate_selectors_dual_variant.py`.
- dn-principal review, then dn-redteam on Items 2+3 (send-path changes; the
  redteam question is "can any first send still reach a customer without the
  AI review having run or the quiet-start guard consulted?").
- Do NOT merge to main until review passes. After merge, log ONE Production Log
  row (Type: Fix shipped) covering the branch, tick the existing Roadmap row
  "Fire the first-digest pipeline on the adopted-unclaimed-account path", and
  add Roadmap rows for any follow-up named but not built.

## Explicitly out of scope (do not do)
- Reordering quiet-start after the full safety gate (the gate's selectors are
  meaningless on a static template; the guard in Item 3 is the correct fix).
- Touching the scheduler, `run_digest_for_household`'s readiness gate, or the
  watchdog — they are correct and proven this week.
- Any scanner tier/filter/prompt change (rule moratorium in force).
- Deploying. The founder deploys manually.

## Standing ops items for the founder (not for the executor)
- Rotate `ADMIN_KEY` (pasted in chat 2026-08-05; still pending) and update all
  cron services (count them in render.yaml when rotating).
- Deploy main to pick up `a03ae26` (QA definition fix) plus this branch when
  merged.
