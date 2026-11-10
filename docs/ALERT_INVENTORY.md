# Founder alert inventory (2026-09-02)

Every place in the codebase that can send NOTIFY_EMAIL (default
alixgrosbard@gmail.com) an alert, found by grepping `*.py` (excluding
`tests/`) for `_send_admin_alert`, `send_admin_alert`, `send_alert_email`,
`NOTIFY_EMAIL`, and `alixgrosbard@gmail.com`. Two funnels do almost all of
it:

- `web_server._send_admin_alert(subject, details)` — wraps `email_service.send_email`,
  prefixes the subject `[DailyNest Alert]`. No built-in dedup; every call site
  that wants "once per day/episode" implements its own marker.
- `notifications.send_alert_email(subject, body, recipient=None)` — the same
  underlying send, recipient defaults to `NOTIFY_EMAIL` /
  `alixgrosbard@gmail.com`. Same story: no built-in dedup, callers own it.

One line per sender below: subject pattern, module/function, firing
condition, dedup behavior.

## Digest send-hold / safety-gate (digest_safety_gate.py, send_hold_review.py)

| Subject | Module.function | Fires when | Dedup |
|---|---|---|---|
| `DailyNest HELD a digest: {email} — {check}` | `digest_safety_gate._hold` | A digest fails a hold-tier check on its first attempt | One row per hold; a second failed attempt on the SAME open hold does not re-alert here |
| `DailyNest digest STILL HELD: {email} (hold N)` | `digest_safety_gate.process_stale_holds` | A held digest is still `held` after its one auto-rerun is spent | One reminder per hold (`reminder_sent_at`). **Fixed this session**: was also firing for a `first_letter_freeze` hold whose `release_at` was still in the future — see "Fixes shipped" below |
| `DailyNest digest sent with issues: {email}` | `digest_safety_gate.evaluate_and_act` | ALERT/MAJOR tier finding — digest sends anyway | Once per user per UTC day (`gate_alert_sent_today`) |
| `Resolved itself: {email} (hold N)` | `digest_safety_gate._process_resolved_followups` | A held digest released within `HOLD_RESOLVED_FOLLOWUP_MIN` of its STILL-HELD reminder | Once per hold (`resolved_followup_sent_at`) |
| `[DailyNest] N briefing(s) waiting for review` | `send_hold_review.notify_roster` | Unannounced `manual_review_hold` rows inside the review window (1.0 only; silent when `AI_REVIEW_REPLACES_HOLD` is on) | Per-hold `reminder_sent_at` claim |
| timeout_unreviewed_subject(n) | `send_hold_review.notify_timeout_unreviewed` | A review hold times out and sends unreviewed | Fires once per releaser pass for that batch |
| `[DailyNest Alert] send-hold N is empty` | `web_server._alert_founder_empty_hold` | A held digest has no recipients/HTML at release time | None (rare edge; status flips to `release_failed_empty` so a retry sweep won't re-trigger the same row) |
| `[DailyNest Alert] held digest N has an unresolved delivery` | `web_server._note_stuck_hold` → `_alert_held_delivery_failure` | A parked letter is more than `STUCK_HOLD_ALERT_MINUTES` (15) past its release time and still will not release. Added 2026-09-22 after hold 1429 retried once a minute for three hours with nobody told | The `letter_outage_pager` decides: first household emails, a second household on the same class the same day starts a Cursor agent and goes quiet. Deduped per household per category per Eastern day |
| ALARM: many dates changed in letters | `letter_change_alarm.run_alarm_tick` | Today's acting date changes hit 5+ in one letter, or 10+ total and 3x the usual day (PR 593, 2026-10-05) | At most one email a day; watch-only changes are reported in the morning report but never page |
| `[DailyNest] A letter did not arrive: {email}` | `safety_net_alarms.note_delivery_event` (called from the Resend webhook) | A customer letter (subject starts `DailyNest:`, `The week ahead` or the reconnect letter) gets a bounced, failed, suppressed or complained event. Founder mail and `[`-subject test mail are skipped. Added 2026-11-10: the send job stays "success" when a letter bounces after Resend accepts it, so nobody was told which family | Once per address per Eastern day (`safety_net:not_delivered:{email}:{date}`). Kill switch `SAFETY_NET_ALARMS=0` |
| `[DailyNest] A connected inbox has gone quiet: {email}` | `safety_net_alarms.run_quiet_inbox_tick` (hourly scheduler job) | A family's last 3 letters (over 2+ days, newest within 48 hours) each read 0 emails while their earlier letters usually read 5 or more, and their Gmail is still connected (not cut off, stopped or inactive). Added 2026-11-10 | Once per episode (`safety_net:quiet_inbox:{user_id}:{first zero day}`). Kill switch `SAFETY_NET_ALARMS=0` |

## Missed/failed digest watchdog (missed_digest_watchdog.py, web_server.py, database.py/database_pg.py)

| Subject | Module.function | Fires when | Dedup |
|---|---|---|---|
| `Action needed: N household(s) missed today's briefing` | `missed_digest_watchdog.check_missed_digests` → `_send_alert` | An active household is more than the late-letter grace past its own expected send with no success job today. **2026-09-26 (`late_letter_guard.py`)**: grace is 15 minutes by default (`LATE_LETTER_GUARD` unset=ON), was 30 (`LATE_LETTER_GUARD=0` restores 30 byte-for-byte). Also: a family whose letter is PARKED (first-letter-freeze) no longer exempts forever — it stays exempt only while its own `release_at` is still in the future, plus 15 minutes of releaser slack; past that it alerts like any other missed digest. Commit 288e0dd9 had made "parked" mean "fine" with no upper bound, which is how ypearse went 27 hours with no letter and no alert (2026-09-21/22). **2026-11-01**: a hold parked more than 36 hours out, or any source-contract review hold, never exempts (`first_letter_freeze.parked_too_far_out`); jfasbender's hold parked a year out hid 13 days with no letter. The founder's own test accounts (`founder_quiet_accounts.py`, today `alix@luckieluckie.org`) never alert here or in the could-not-prepare email | Once per household per local day (`digest_missed_alert` quality event) |
| `Digest failed for {email}` | `main.py` (~line 5299) | `run_digest_for_user` raises | None — fires every failure |
| `Week Ahead failed for {email}` | `main.py` (~line 5982) | Week-ahead job raises | None |
| `Digest paused for re-auth: {email}` | `main.py` / `drip_scheduler.py` | A user's Gmail token is confirmed dead and the account is auto-paused | Implicitly once — only fires the moment `mark_reauth_required` transitions the account |
| `DailyNest: a paying member did not get today's digest` | `main.py` (~line 5062) | Paired-household "member dark" check | Per invocation, no persisted marker found |
| `Digest timed out for {email} (retry also stuck)` | `database.py` / `database_pg.py` stale-job expiry | A watchdog RETRY job also gets stuck past the stale threshold | Muted by default (`ONESHOT_FAILCLOSED_ALERTS`, default OFF) |
| `May 1 backfill failed for {email}` / `First digest failed for {email}` | `web_server.py` (~3878, ~3908) | Signup backfill or first-digest send raises | None |
| `Scheduler failed to start` | `web_server._launch_scheduler_background` | APScheduler init raises | None |

## Digest 2.0 (oneshot_digest.py, oneshot_cutover.py, first_letter_freeze.py, digest_recovery.py)

| Subject | Module.function | Fires when | Dedup |
|---|---|---|---|
| `May-1 mail sweep failed for {email}` | `oneshot_digest.py` (~10783) | The one-time May 1 lookback errors | None |
| various fail-closed subjects | `oneshot_digest.maybe_alert_failclosed` | A 2.0 letter can't be written | First family emails. Same error on a second family starts a Cursor agent (`letter_outage_pager`) and then goes quiet. Shadows are not clustered. Transient + automatic recovery still muted |
| cutover wave subject | `oneshot_cutover.py` (~1761) | Daily grade-then-promote wave report / halt | Once per wave run |
| exhausted-family subject | `digest_recovery._alert_exhausted` | A named recovery family spends all attempts with still nothing sent | Once per family per local day (`EXHAUSTED_KIND` quality event) — deliberately NOT on `ONESHOT_FAILCLOSED_ALERTS` |
| `School calendar found: {school} ({n} dates)` | `school_calendar._notify_calendar_found` (via `ensure_calendars_for_user`) | Built for a live build's own calendar lookup, but **OFF in practice**: `ensure_calendars_for_user` calls it with `notify=None`, and that function stays quiet whenever `notify` is `None` (commit 20c1c6e). Nobody gets a note per school from the ordinary live-build path. Still wired for tests/previews/manual callers that pass `notify=` explicitly | N/A — see the nightly report below for what actually tells the founder |
| `[Test: simple letter] could not be built today` / `... built, but may not have arrived` / `... none made it this morning`, and the same three under `[Test: today's letter by Claude]` for the second test letter | `simple_letter_daily` (`run_for`, `_give_up`, `_missed`) | The once-a-day founder-only test letters (`SIMPLE_LETTER_DAILY`, unset = ON; the simple letter and today's letter written by Claude, one lane each) could not be built, was built but its send never confirmed after three tries (it may not have arrived), or the day was still unfinished after 05:59 on her clock. Sent only to `NOTIFY_EMAIL`, so a morning with no test letter is never silent. The test letter itself is not an alert | Once per local day per kind per lane: each note has its own stable Resend idempotency key (`<lane day key>:note`, `:gaveup`, `:missed`; the current lane's day key has `current:` in it) and the lane's day state (`started:N`, `built:N`, `yielded:N`, `sent`, `noted`, `gave_up`, `missed`) ends it |

## Scheduled reports (no incident, informational)

| Subject | Module.function | Cadence | Dedup |
|---|---|---|---|
| Nightly QA / regression selfcheck | `web_server.py` `/admin/qa/spot-check` | Nightly, quiet-window-gated | One per run |
| `[DailyNest] N regression check(s) failing` | `web_server.py` regression-checks route | Daily cron | No dedup — chronic failures alert once/day by design |
| Digest 2.0 scoreboard | `oneshot_qa.send_oneshot_qa_report` | Daily 12:15 UTC | Gated on `ONESHOT_QA_REPORT_ENABLED` |
| Parked-letter review drawer | `parked_letter_review.send_report` | Twice daily, 09:30/21:30 UTC | Gated on `PARKED_LETTER_REVIEW_ENABLED` |
| Coverage sweep report | `coverage_sweep.send_coverage_sweep` | On demand / daily tick | Gated on `COVERAGE_SWEEP_ENABLED` |
| `School calendar search: N saved, M needs you` | `school_calendar_search.send_report` | Nightly tick, 20-min interval, one run per night (quiet-window-gated, day-claimed) | Gated on `SCHOOL_CALENDAR_WEB_SEARCH`; sends nothing on a night with nothing to say |
| `[DailyNest] Board tidy: fixed N, M for you` | `board_tidy.run_scheduled` | Nightly 08:10 UTC (4:10am ET) | Only when it moved a card, a board was unreadable, or the list of judgement calls changed since the last email; same list two nights running is silent. Kill switch `BOARD_TIDY_ENABLED` |
| Blog/content pipeline notices | `notifications.py` (draft ready, publish reminder, this-week's-post, post-live) | Various cron | Per-event, own flags |

## Billing / account (billing.py, deletion_flow.py)

| Subject | Fires when | Dedup |
|---|---|---|
| `URGENT: retention coupon failed to apply` | Free-year retention offer accepted but coupon apply fails | None — real money, meant to always fire |
| `Account deleted in a paired household - review billing` | Deletion of one member of a paired household | None |
| `URGENT: Stripe cancel failed during account deletion` | Stripe cancel API call fails during deletion | None |

## Misc

| Subject | Module | Fires when |
|---|---|---|
| `DailyNest SMS: a user said something is wrong` | `sms_inbound.py` | A parent's inbound text reads as a complaint |
| `DailyNest assembly-contract {mode} violation: {email}` | `digest_sender.py` | The rendered letter fails its own row-count/assembly contract | Daily throttle marker (`record_contract_alert`) |
| `Couldn't publish — GitHub token missing` | `blog_publisher.py` | Auto-publish can't reach GitHub |

---

## Fixes shipped this session

1. **`DailyNest digest STILL HELD: {email} (hold N)`** — `digest_safety_gate.process_stale_holds`
   treated every row in `held_digests` the same way, including
   `first_letter_freeze` pre-builds that are correctly parked and waiting on
   their own `release_at`. Once a freeze hold crossed the 2-hour stale
   threshold (its normal build lead is 3 hours) it triggered an unwanted
   auto-rerun and, on the next sweep, a STILL HELD alert — even though the
   letter was exactly where it belonged. Fired tonight for
   `norafmurphy@gmail.com` (hold 271) and `karyn.marciniak@gmail.com` (hold
   272). Fixed: the sweep now skips a freeze hold entirely while its
   `release_at` is still in the future; once overdue it falls back to the
   normal stale-hold handling. See `tests/test_digest_safety_gate.py`.

2. **`DailyNest watchdog: N household(s) missed today's digest`** —
   `missed_digest_watchdog._check_household` had three problems:
   - It never checked for an open, not-yet-due `first_letter_freeze` hold,
     so a parked-but-not-yet-released letter read as "no success job today"
     and false-alarmed, the exact same class as fix 1 above.
   - Its "sent today" / "still running" checks used "since local midnight"
     instead of the per-SEND-SLOT window (`digest_recovery.slot_window_start_utc`),
     so a stale job that succeeded just after local midnight for a PRIOR
     slot could be misread against a LATER slot's own check.
   - It deliberately alerted on `reauth_required` (dead/expired Gmail),
     documented at the time as "exactly the silently-dark class this
     watchdog exists for." That is intentional quiet in
     `digest_recovery._intentionally_quiet`'s own terms ("needs to
     reconnect Gmail") and already has its own reconnect-rescue emails —
     alerting here was a second, noisier page for the same known state.

   Fixed: added the parked-letter skip, switched the sent/running checks to
   the slot window, and changed `reauth_required` from an alert reason to a
   skip reason. See `tests/test_missed_digest_watchdog.py`
   (`test_parked_freeze_letter_does_not_false_alarm`,
   `test_freeze_letter_past_release_still_alarms`,
   `TestSlotWindow`, `test_reauth_household_stays_quiet`).

## Suspected false alarms (not changed)

None found with concrete evidence beyond the two fixed above. Two callers
worth watching if they start firing on real accounts, left alone for now
because there's no evidence they're wrong tonight:

- **`Digest timed out for {email} (retry also stuck)`**
  (`database.py`/`database_pg.py` stale-job expiry) — this alert predates
  the 2026-08-31 atomic-claim fix for `expire_stale_digest_jobs`, which
  was the actual source of that night's spurious retries (a job claimed
  four times by overlapping sweeps). It's already muted by default
  (`ONESHOT_FAILCLOSED_ALERTS` OFF); no evidence it's currently
  mis-firing, but it's the same *shape* of bug (watchdog sweep + stale-job
  timing) as both fixes above, so it's worth a look if it starts paging.
- **`Digest paused for re-auth: {email}`** (`main.py` / `drip_scheduler.py`)
  is a real, once-only transition alert (not a repeat-per-sweep alarm like
  the two fixed above), so it wasn't touched — but it's adjacent to the
  `reauth_required` change in fix 2, and worth confirming it isn't ALSO
  duplicated by anything else that pauses the same account.
