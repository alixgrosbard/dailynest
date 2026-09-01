# Evening handoff, 2026-09-01

Continues `SESSION_HANDOFF_2026-09-01_DELAYED_DIGESTS.md`. Read that
first for the morning's work; this covers the afternoon and evening.

---

## Live in production right now

| What | How | When |
|---|---|---|
| **Memory 2GB → 8GB** (`2c-8g`) | Render service update | 18:07 |
| **Pre-building every letter** | `FREEZE_COHORT_HOURS=0..23`, `FREEZE_LEAD_HOURS=5` | 16:35 |
| **Watchdog patience honoured everywhere** | `STALE_DIGEST_JOB_MINUTES=75` | 18:14 |
| **See email link repair** | `61fec7a` (other session) | 18:18 |
| **URL clicking PAUSED** | `CAMP_LINK_FETCH_ENABLED=0` | 19:33 |

Running commit: `61fec7a`. **Do not deploy inside a send window** —
11:00–12:00 and 23:00–00:00 UTC are the busy ones. Check
`https://dailynest.io/deploy-safety` first; saving a Render env var
restarts the box too.

## The evening's decisions, in order

**1. Pre-building works.** First fleet-wide night. Letters dispatched
4–5 hours early and PARKED rather than mailed — holds 272–275, releasing
23:01 and 00:01. The skreismann early-send bug from this morning did not
recur. First parked letter took 16 minutes end to end, against 30–58
minute builds earlier the same day.

**2. The watchdog was still killing working letters.** Becky's build
died at 45 minutes with the patience set to 75. The knob was wired into
`web_server.py:431` and NOT into `get_digest_job` / `get_latest_digest_job`
in either backend, which used the module default of 40. Her job did not
have to reach the watchdog to be killed; it only had to be looked up.
Fixed, with a test that greps both backends for a bare call.

**3. URL clicking is paused, and this is the open question.** The link
reader followed up to eight links per email, was six days old, and had
never once logged whether any of it reached a parent. Measured inside
one live build it was reading Pottery Barn, Wayfair, Ulta, and
DailyNest's own past briefings. Founder: *"we don't need all these
links!! did we ever even check them at all before?"* — the answer was
no. Paused via the pre-existing kill switch.

## Built, tested, pushed, NOT merged

All on branch `claude/meg-roth-digest-delay-uhrgcf`. Nothing here is
live. It exists so the decision below can be made with something in
hand rather than from scratch.

- **A tightened gate** — only the SENDER or the SUBJECT may trigger a
  fetch; body text may not. Adds a school branch (there was none — the
  reader was camp-only). Excludes our own digest address. Kill switch
  `CAMP_LINK_TRUSTED_ONLY`.
- **Two bugs caught by watching it on real mail** — `back-to-school` was
  in the school word list, so Kohl's, Hibbett and a lesson-plan shop
  sailed through and pulled 5,510 / 8,491 / 11,822 characters; and
  `McKinney ISD <noreply@mckinneyisd.net>` was refused, which is exactly
  the mail the reader exists for. Both fixed.
- **`link_value.py`** — log-only instrument answering "did a followed
  link ever reach a parent?" Records tokens unique to the fetched page,
  checks the finished rows for them. Labelled `stage=writer_rows` and
  `earned_upper_bound` because it reads the writer's list, one step
  before the shipped letter. Per the house rule, any earned hit must be
  confirmed against the delivered **Resend HTML**; `wasted` is the
  trustworthy half.
- **Registered schools count, not just registered camps** — the
  enrolled-newsletter follow (a *separate*, still-running path gated by
  `NEWSLETTER_LINK_FOLLOW`) asked only about `children.camp` and
  detected camp domains. A family's own school was refused twice. Now
  `children.school` matches the same way, and the language gate accepts
  school wording in sender or subject. Generic words still cannot carry
  a match — "Riverside School" must match on *riverside*. Kill switch
  `ENROLLED_LINK_SCHOOLS`.

## FIRST THING IN THE MORNING (decided 2026-09-01 evening)

**Ship the registered-schools change.** Founder agreed schools should
count alongside camps in the enrolled-org gate, and agreed to hold it
overnight rather than take a fourth restart. It is committed and tested
on `claude/meg-roth-digest-delay-uhrgcf`; merge to `main` and deploy in
the quiet window (02:00-08:00 UTC, minus 07:15-07:50).

Until that ships, the one path still following links clicks for
**registered camps only** — a family's own school is still refused. That
is not a decision, it is a leftover.

Ship this one alone. The tightened trigger, the two retail/ISD fixes and
`link_value.py` are a separate call, below.

---

## The decision someone has to make

**Gate link-following to the family's OWN school and camps, or delete
the reader.** We already store both — `children.school` from signup,
camps detected from the inbox. That is a fact about the family, not a
guess from words in a marketing email. Deleting it outright is a real
option and is not failure.

Roadmap row: *"Decide: gate link-clicking to this family's own SCHOOL
and camps, or delete it"* — P1, This Week.

**Do not leave it paused for months with the code still in the tree.**

**Risk while paused:** a school newsletter whose content sits behind a
"view in browser" link, or a camp that puts dates only on a linked page.
Attachments — PDFs, calendars, pictures of calendars — are unaffected
and still read. If a parent reports a missing date, or you see a row
that is just a newsletter title with no substance, flip
`CAMP_LINK_FETCH_ENABLED=1`.

## Also worth knowing

- **The exit-255 "crashes" are not crashes.** See
  `CRASH_DIAGNOSIS_2026-09-01_EXIT_255.md`. Gunicorn labels every child
  process it cleans up a "Worker". No letter was ever lost to them. Do
  not hunt a memory leak on the strength of those lines.
- **`alixanfang@gmail.com` has a dead Gmail token** and cannot get a
  letter. Six other families are in the same state. Separate session;
  prompt is in `PROMPT_GMAIL_DISCONNECTED_2026-09-01.md`.
- **Three restarts inside twelve minutes** (18:07, 18:12, 18:17) each
  killed in-flight builds. Nobody lost a letter, because pre-building
  gives ~5 hours of runway — that is the safety net proving itself, not
  a reason to keep doing it.
- A check is scheduled for 23:20 UTC to confirm the parked evening
  letters RELEASE from parked bytes rather than getting rebuilt at send
  time. If they rebuild, pre-building is not actually taking effect.

## Boards

Written today: Production Log rows for the pre-builder, the watchdog
knob, the link tightening, the paused clicking, and the crash finding;
Cursor Tasks cards for each; Roadmap rows for the link decision (P1),
the dead Gmail tokens (P0), Postgres (P1), and the downgraded crash
question (P2). Do not duplicate them.
