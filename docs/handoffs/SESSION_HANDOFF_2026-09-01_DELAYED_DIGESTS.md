# Delayed and lost digests: what happened, what shipped, what's still open

**2026-08-31 evening through 2026-09-01 midday.** Written to be read cold
by the next session. Everything below was measured from production logs,
Resend, and the Render API — no claim here is from memory.

---

## The one paragraph

A customer's letter is written at the exact minute it is due, and writing
takes 7–13 minutes. Anything that interrupts those minutes destroys the
letter. On 2026-08-31 Meg Roth's 8pm letter was built and killed **four
times** and she received nothing. The next morning the first day of school
roughly **doubled the mail per family**, builds crossed the watchdog's
40-minute patience, and the watchdog began killing *live, working* letters
and restarting them into the same wall. The fix is to stop writing letters
at send time: build them hours early, park the exact bytes, and mail the
finished copy at the slot. That is live as of 2026-09-01 15:43 UTC.

---

## Part 1 — What we found, with evidence

### 1.1 Meg Roth's letter died four times in one evening

Slot 19:00 America/Chicago (00:00 UTC). Every attempt reached the model
and then died:

| Attempt | Started | Ended |
|---|---|---|
| 1 scheduled | 00:00:05 | worker crash |
| 2 retry | 00:42:01 | box restarted 00:55:08, **6 seconds** before her letter finished |
| 3 retry | 01:25:39 | watchdog gave up 02:05:34 "after 2 retries" |
| 4 catch-up | 02:25:42 | killed by a manual deploy at 02:26:44, 62 seconds in |
| 5 (admin) | 03:03:30 | **killed by this session's env-var restart at 03:32:46** |
| 6 | 04:3x | delivered 04:46 and again 05:30 UTC |

She got her Monday letter at 12:46am her time, and a **second copy** at
1:30am. Two lessons: the fifth kill was ours (see §4), and widening
retries produced a duplicate.

### 1.2 The worker crashes are chronic, not new

`Worker (pid:N) exited with code 255`, no traceback, no gunicorn timeout
message, memory fine (2.9 GB of 4 GB):

| Window | Crashes |
|---|---|
| Aug 30 (all day) | 50+ |
| Aug 31 09:00–09:30 UTC | 13, then a container restart |
| Aug 31 11:00–11:40 UTC (7am ET wave) | 15+ |
| Sep 1 00:00–02:15 UTC (Meg's evening) | 7 |

**Still undiagnosed.** Gunicorn reaches `sys.exit(-1)` (→255) only after
logging "Exception in worker process" with a traceback; that line does not
appear anywhere in the logs. No `os._exit` or `multiprocessing` in the
codebase. This is the root cause of everything else and it is open.

### 1.3 First day of school doubled the work

Same account, same scan, two days apart:

```
Aug 30  [Scanner] scan stats user=154623a7 listed=38 fetched=38
Sep 1   [Scanner] scan stats user=154623a7 listed=82 fetched=82
```

Blair Rosenberg's own build time, same slot every day:

| Aug 27 | Aug 28 | Aug 29 | Aug 30 | Aug 31 | Sep 1 |
|---|---|---|---|---|---|
| 7m31s | 8m23s | 7m51s | 6m27s | 11 attempts / 7 hrs | 3 attempts, finally 13:36 UTC |

**Ruled out** as causes: fleet growth (the 7am wave went 15 → 18
households, +20%); the link-fetch waste (already present Aug 30); a code
regression (Aug 31's separate chaos was the 2 GB OOM thrash, ~49 kills in
2.5 hours, already fixed by the instance raise to 2c-4g).

### 1.4 The watchdog was killing live jobs

`STALE_DIGEST_JOB_MINUTES` was raised 25 → 40 on Aug 31 from a measured
max of 24 minutes — on **half** the current mail volume. At 40, Blair
looped: build → killed at 40 min → rebuild → killed at 40 min, forever.

### 1.5 Timing of the 2026-09-01 7am wave (from the 11:00:00 UTC slot)

First letter +7 min · median ~+25 min · last +51 min · ~18 households
delivered · 1 failed. **Nobody received a letter at 7:00.**

### 1.6 Seven families have dead Gmail connections

Surfaced by the new pre-builder's own first log line:
`timjasoncc`, `indigodymond`, `linzkgeorge`, `kevin.p.king`,
`kalyanivasan`, `stegman223`, plus `alixanfang` (`RefreshError: The
credentials do not contain the necessary fields need to refresh the
access token`, failing since Aug 29 — a signup that has **never** received
a digest). `REAUTH_RESCUE_ENABLED` exists and is off. Nobody is telling
these customers.

---

## Part 2 — What is LIVE

Deployed 2026-09-01, commits `8c8d13b`, `87362ab`, `e02807f`, merged
`4f34e04`.

| Change | Setting | Effect |
|---|---|---|
| **Pre-build every digest** | `FREEZE_COHORT_HOURS=0..23` | Every family's letter is built 4–5h early and parked; the slot does a mail-out, not a 13-minute render |
| **Build lead time** | `FREEZE_LEAD_HOURS=5` | 7am slot builds from ~2am. Founder accepted the freshness trade ("It's ok to miss emails") |
| **Watchdog patience** | `STALE_DIGEST_JOB_MINUTES=75` | Now a knob, not a constant. Stops killing slow-but-working letters |
| **Retries** | `DIGEST_MAX_ORPHAN_RETRIES=4` | Was 2. Meg died at exactly "giving up after 2 retries" |
| **Reject a parked letter** | `POST /admin/freeze/discard` | North star §10: was only possible via an env var, i.e. a restart, at the hour a restart is forbidden |

**Rollback:** unset `FREEZE_COHORT_HOURS`. Every guard in
`first_letter_freeze.eligible()` fails toward building at the slot, so the
floor is the old behaviour.

### Two bugs the tests caught before production

- `in_cohort()` would have swept every family with a **blank
  `digest_time`** into the 7am wave, because `scheduled_send_local()`
  silently defaults a missing time to 07:00. Now requires a stored slot.
- The first-letters-only deep-lookback rescue would have fired for
  established families. Gated.

---

## Part 3 — What is BUILT but NOT shipped

**The link reader stops fetching retail ad pages.** On the branch, tested
(22 tests), deliberately **not** deployed so tonight's pre-builder run has
one variable.

The camp gate falls through to a text search over subject+body, so any
marketing blast containing the word "camp" (DICK'S sells camping gear)
bought up to 8 web fetches. One morning, 2026-08-30, inside letters being
written on the single worker:

```
Ulta Beauty        168,677 chars over 8 fetches
Urthy (candles)    153,026
Travelzoo           96,414
Shutterfly          82,669
DICK'S Clearance         0, after 8 requests that all returned 403
```

The fix refuses the fetch **only** when the camp signal came from body
text alone AND the sender is bulk-mail marketing. A real camp's own
domain, display name, or booking platform still fetches, including on bulk
mail. Schools (`.edu`/`.org`) are exempt. Kill switch
`CAMP_LINK_SKIP_MARKETING=0`.

Note: `attribution_rules.is_marketing_sender` **misses these senders**
(`e.dcsg.com`, `em.shutterfly.com`, `eml.walgreens.com`) — its prefix list
lacks `e.`/`em.`/`eml.`. A local, broader check lives in `link_fetcher`
on purpose: the shared one also gates smart_scanner Tier 2.1 where a false
positive **drops an email**, and school newsletters ship on Mailchimp.

---

## Part 4 — Mistakes made during this session

Recorded because they are the same class as the bugs being fixed.

1. **This session killed Meg's fifth letter.** Applied an env-var change
   at 03:32:46 while her job was alive, after explicitly saying it would
   wait. 17 quiet minutes were read as "hung"; model calls go silent for
   20+. Same mistake as the 02:26 deploy, made an hour after diagnosing it.
2. **Said the pre-builder would deploy before 7am, then didn't.** Code
   merged to main at 04:30 and left dark. The 7am wave ran the old way.
3. **Fixed the wrong half first.** Raising retries 2 → 4 helps a letter
   that is *dying*; for one that is merely *slow* it just buys more
   40-minute loops. The threshold was the real lever.
4. **Two wrong readings, corrected by measurement:** claimed Meg's account
   was inherently slow (it wasn't — mis-read which log line ended the
   scan), then over-corrected to "it's all queueing" (also wrong — her
   scan really was ~8 min baseline).

---

## Part 5 — Still open

| # | Item | Priority |
|---|---|---|
| 1 | **Worker crashes, exit 255, undiagnosed.** Dozens/day. Root cause of everything above | **P0** |
| 2 | **7 families with dead Gmail tokens** getting nothing, nobody told. `REAUTH_RESCUE_ENABLED` is off | **P0** |
| 3 | **Capacity.** One process writes every letter (flock in `_start_scheduler`). More gunicorn workers do NOT help | P1 |
| 4 | **Postgres.** Rehearsal paused since Aug 3, died on `claude_calls` (~155k rows), diagnostics added, never re-run. Blocks the worker split — Render disks are 1:1 with a service, so a second service cannot open the SQLite file | P1 |
| 5 | Ship the link-reader fix after one clean pre-builder day | P2 |
| 6 | No visibility into *lateness* below the 30-min alarm. Today's median was +25 min and nothing reported it | P2 |
| 7 | `test_event_vs_task.py` 3000-char budget test fails on certain dates (fails on untouched `origin/main` too) | P3 |

---

## Part 6 — How to verify the pre-builder worked

1. `[freeze] build dispatched for <email> (job …) — parks for review, sends at their slot`
   in the hours before a wave.
2. At the slot: a `freeze_release` job and a send within ~1 minute of the
   scheduled time, **not** +7 to +51 minutes.
3. `[freeze] tick checked=N dispatched=M` runs every 5 minutes and prints
   a reason per skipped family.
4. Grade the **Resend HTML**, never the plain-text twin
   (`.cursor/rules/grade-shipped-letters.mdc`).

## House rules that bit during this work

- **Never deploy or restart inside a send window.** Digests run in daemon
  threads; `--graceful-timeout` does nothing for them. `curl
  https://dailynest.io/deploy-safety` first.
- **Saving a Render env var restarts the box and deploys the branch tip of
  `main`** — not the running commit. Confirmed twice today.
- Send waves (UTC): 11:00 = 26 households, 23:00 = 20, plus 10:00, 12:00,
  13:00, 14:00, 16:00, 21:00. Genuinely clear: 02:00–08:00 minus
  07:15–07:50.
