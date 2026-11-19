"""
Multi-user scheduler for DailyNest.

Schedules ONE digest job per household — not per user. For solo households
(everyone today, post-Phase-1 backfill) the run shortcuts to the legacy
per-user path inside run_digest_for_household, so the digest output is
byte-identical. For paired (2+ member) households, only one job exists at
the household's shared digest_time, calling run_digest_for_household which
scans both inboxes, dedups, and sends to every household recipient.

Job id format: `digest_household_<household_id>` (and `digest_household_<id>_2`
for twice-daily). Legacy per-user `digest_<user_id>` ids are torn down on
boot so they can't fire alongside the new household job.

Week Ahead jobs remain per-user for now — they're a future refactor. Likewise
the per-weekday Mon/Wed/Fri split into multiple cron jobs is a Phase 2
follow-up; today a household with `digest_days='weekdays'` gets ONE cron
with `day_of_week='mon-fri'`.
"""

import threading
from datetime import datetime, timedelta
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
import pytz

from database import Database
from token_manager import TokenManager

# Letter crons run in their own pool (see MultiUserScheduler.__init__).
LETTER_EXECUTOR = 'letters'
LETTER_POOL_SIZE = 10
# Misfire grace for jobs that do not set their own (the interval jobs).
MINUTE_JOB_GRACE_SECONDS = 300


class MultiUserScheduler:
    """
    Scheduler that handles digest jobs for multiple households.
    Each household has its own digest time and timezone.
    """

    def __init__(self, db: Database = None):
        self.db = db or Database()
        self.token_manager = TokenManager(self.db)
        # MAINTENANCE_MODE choke point: every job (household digest crons,
        # the interval jobs, the schedule reload) is submitted through this
        # executor, which skips the run with one log line while the pause
        # is on. Same pool size as APScheduler's default executor.
        #
        # LETTERS GET THEIR OWN POOL (2026-11-12, Nov 3 code review). A
        # household's scheduled letter is built inline in whichever pool
        # runs its cron, and it used to share the 10 threads with the
        # once-a-minute jobs (the parked-letter releaser, the watchdog
        # sweep). With every thread busy on a 7am wave the minute jobs sat
        # in the queue, and APScheduler drops a queued run that starts more
        # than its grace late. Same 10 threads for letters as before, so
        # letters are no later; the minute jobs now never wait on them.
        #
        # A FEW MINUTES OF GRACE for the minute jobs: APScheduler's default
        # is one second, so any pause in the process (Nov 8 05:10 UTC: every
        # interval job "missed by 0:00:05.9") silently skipped a releaser
        # tick. Jobs that set their own grace (the letter crons, 3600s) keep
        # it. coalesce keeps several missed ticks to one run.
        from maintenance_mode import MaintenanceAwareExecutor
        self.scheduler = BackgroundScheduler(
            executors={
                'default': MaintenanceAwareExecutor(10),
                LETTER_EXECUTOR: MaintenanceAwareExecutor(LETTER_POOL_SIZE),
            },
            job_defaults={
                'misfire_grace_time': MINUTE_JOB_GRACE_SECONDS,
                'coalesce': True,
            })
        self._running = False
        # Health tracking — surface "scheduler last reloaded" + count of
        # registered jobs on /admin so wedges show up automatically
        # instead of being discovered manually via /admin/scheduler/reload.
        self._last_reload_at = None
        self._last_reload_count = 0

    def start(self):
        """Start the scheduler and load all household jobs."""
        if self._running:
            return

        self.scheduler.start()
        self._running = True
        self._load_household_jobs()

        # Re-read household schedules from the database every 30 minutes so
        # that changes made via Settings or admin endpoints are picked up
        # even if the in-memory refresh failed (e.g. request hit a different
        # worker).
        from apscheduler.triggers.interval import IntervalTrigger
        self.scheduler.add_job(
            func=self._load_household_jobs,
            trigger=IntervalTrigger(minutes=30),
            id='reload_user_schedules',
            name='Reload household schedules from DB',
            replace_existing=True,
        )

        print("Multi-user scheduler started!")

    def stop(self):
        """Stop the scheduler."""
        if self._running:
            self.scheduler.shutdown()
            self._running = False
            print("Scheduler stopped.")

    def _letter_executor(self) -> str:
        """The pool letter crons run in: the letters pool when this
        scheduler has one, else 'default' (a scheduler built without it,
        as some tests do, keeps today's behavior)."""
        try:
            if LETTER_EXECUTOR in getattr(self.scheduler, '_executors', {}):
                return LETTER_EXECUTOR
        except Exception:
            pass
        return 'default'

    # ----------------------------------------------------------------- #
    # BOOT-TIME LOADERS                                                  #
    # ----------------------------------------------------------------- #

    def _load_household_jobs(self):
        """Load digest jobs for all active households.

        Runs at boot and every 30 minutes via the reload interval. Tears
        down any stale legacy per-user `digest_<user_id>` jobs first so
        the household job is the single source of truth.
        """
        # 1. Sweep stale per-user jobs first. If we don't do this before
        #    registering the new household jobs, a residual per-user cron
        #    from a previous deploy would fire alongside the household one.
        self._cleanup_legacy_per_user_jobs()

        households = self.db.get_active_households()
        scheduled_count = 0

        print(f"[Scheduler] Found {len(households)} active households")
        for household in households:
            hh_id = household.get('id')
            try:
                # Only schedule a household that is provably set up. Was
                # gated on the PRIMARY's onboarding_complete alone, which
                # silently skipped (a) provably-served users whose flag
                # never got set by the /onboard/schedule POST (digest
                # delivered via a 'direct'/admin path) and (b) paired
                # partners who onboarded behind a stale-flag primary. Now
                # passes if ANY member onboarded OR a digest was ever sent.
                # See database.household_is_onboarded (2026-06 audit).
                if not self.db.household_is_onboarded(hh_id):
                    continue
                self._schedule_household_digest(household)
                scheduled_count += 1
            except Exception as e:
                print(f"[Scheduler] FAILED to schedule for household {hh_id}: {e}")
                import traceback
                traceback.print_exc()

        print(f"[Scheduler] Scheduled digests for {scheduled_count} households")

        # Stamp the successful-reload timestamp BEFORE catch-up so the
        # admin health badge can distinguish "scheduler is alive" from
        # "catch-up loop hung." Catch-up failures don't invalidate the
        # registration step that just succeeded.
        from datetime import datetime as _dt, timezone as _tz
        self._last_reload_at = _dt.now(_tz.utc)
        self._last_reload_count = scheduled_count

        # Catch up on any missed digests (e.g. after restart or downtime)
        self._catch_up_missed_household_digests(households)

    # Backwards-compatible alias. The admin reload endpoint and any older
    # call sites still reference _load_user_jobs by name.
    def _load_user_jobs(self):
        """DEPRECATED alias — delegates to _load_household_jobs.

        Kept so /admin/scheduler/reload (which calls sched._load_user_jobs())
        keeps working post-deploy without a coordinated edit. Don't add new
        call sites; use _load_household_jobs directly.
        """
        return self._load_household_jobs()

    def _cleanup_legacy_per_user_jobs(self):
        """Remove any in-memory `digest_<user_id>` jobs left over from before
        the household refactor.

        We can't distinguish a "legacy per-user job" from a "household job
        whose id happens to start with digest_" purely by prefix, but the new
        household format is `digest_household_<id>`, so anything matching
        `digest_<uuid>` or `digest_<uuid>_2` that is NOT
        `digest_household_...` is legacy and gets torn down.

        Also clears `week_ahead_<user_id>` jobs (Week Ahead retired May 2026;
        documented in the prior scheduler.py comment).
        """
        try:
            for job in list(self.scheduler.get_jobs()):
                jid = job.id or ''
                if jid.startswith('digest_household_'):
                    continue  # current-format household job, keep
                if jid.startswith('digest_') and jid != 'digest_household_':
                    # legacy per-user digest cron — remove
                    try:
                        self.scheduler.remove_job(jid)
                        print(f"[Scheduler] Removed legacy per-user job {jid}")
                    except Exception:
                        pass
                elif jid.startswith('week_ahead_'):
                    # Week Ahead retired — see comment above
                    try:
                        self.scheduler.remove_job(jid)
                        print(f"[Scheduler] Removed retired week_ahead job {jid}")
                    except Exception:
                        pass
        except Exception as e:
            print(f"[Scheduler] _cleanup_legacy_per_user_jobs error: {e}")

    # ----------------------------------------------------------------- #
    # CATCH-UP                                                           #
    # ----------------------------------------------------------------- #

    def _catch_up_missed_household_digests(self, households: list):
        """For each active household: fire a digest immediately if it
        missed its last scheduled one.

        Mirrors the v1 per-user catch-up but keyed on the household's shared
        digest_time / timezone / billing-cancel state. For solo households
        this preserves byte-identical behavior; for paired households the
        catch-up dispatches run_digest_for_household, not run_digest_for_user.
        """
        # MAINTENANCE_MODE: also reached directly at boot (scheduler.start()
        # -> _load_household_jobs), outside the executor choke point.
        from maintenance_mode import skip as _maintenance_skip
        if _maintenance_skip('catch_up_missed_household_digests'):
            return

        for household in households:
            hh_id = household.get('id')
            primary_uid = household.get('primary_user_id')
            if not primary_uid:
                continue

            try:
                # ORPHANED-HOUSEHOLD GUARD (2026-07-31, belt-and-suspenders):
                # a household whose primary_user_id no longer resolves to a
                # real user should be impossible after the admin_delete_user
                # / delete_user household-cleanup fix (database.py) plus the
                # one-time /admin/repair-orphaned-households sweep, but if a
                # future edge case ever produces one again, skip it here
                # SILENTLY — no dispatched thread, no digest_jobs row, no
                # retry, no admin alert. Without this, an orphaned household
                # can never succeed (the user it would run for is gone), so
                # every 30-minute reload would dispatch another doomed
                # catch-up thread that fails deep inside run_digest_for_user
                # and fires _send_admin_alert (main.py) — exactly the alert
                # storm that surfaced this bug (20+ identical "Digest failed"
                # emails for one deleted user over 2 hours before this fix).
                primary = self.db.get_user(primary_uid)
                if not primary:
                    continue
                # Provably-set-up gate (any onboarded member OR a prior send),
                # not primary-flag-only. See database.household_is_onboarded.
                if not self.db.household_is_onboarded(hh_id):
                    continue
                email_for_log = primary.get('email', primary_uid)

                # FULL-PAUSE SWITCH (DIGESTS_PAUSED, 2026-06-12): while the
                # pause is on, don't catch up non-test-bed households at all
                # — no job row, no thread, no '[digests-paused]' spam every
                # 30-min reload (the run itself would just return early).
                # The moment the env flag is unset, the next interval pass
                # catches everyone up: un-pausing resumes WITH today's
                # digest, not without it.
                import digest_safety_gate as _dsg
                if (_dsg.digests_paused()
                        and not _dsg.is_exempt(primary.get('email'))):
                    continue

                # Explicit cancellations always skip catch-up. Trial-expired,
                # past-due, and never-finished-Stripe-Checkout users used to
                # get their digest regardless; that is now governed by the
                # entitlement gate immediately below (default OFF, so this
                # comment still describes production until the flag is on).
                from billing import get_subscription_status
                billing = get_subscription_status(primary_uid)
                if billing.get('status', '') == 'canceled':
                    continue

                # ENTITLEMENT GATE (default OFF). Same gate as the scheduled
                # path — catch-up must not be a back door that re-sends to an
                # unentitled household the cron just skipped. The skip record
                # is deduped to one row per household per local day, so the
                # 30-minute catch-up loop doesn't spam telemetry.
                if self._skip_for_entitlement(household, primary_uid):
                    continue

                # RE-AUTH RESCUE: don't catch up a user paused for dead Google
                # tokens — no job, no thread, no retry/alert loop until they
                # reconnect (auth callback clears reauth_required_at).
                if self.db.is_reauth_required(primary_uid):
                    continue

                # VACATION PAUSE: while the pause is in effect, skip catch-up
                # ENTIRELY — evaluated in the household's own timezone and gated
                # BEFORE any digest_jobs read or scheduled-time math. This is the
                # explicit guard that a paused day is never retro-sent when the
                # pause lifts: no matter how many days were skipped, catch-up
                # only ever fires today's digest, and while still paused it fires
                # nothing at all. The moment pause_until passes, is_paused() ->
                # False and the normal today's-cron path resumes with today's
                # digest (not the skipped days).
                timezone_str = household.get('timezone') or 'America/New_York'
                try:
                    _today_local = datetime.now(pytz.timezone(timezone_str)).strftime('%Y-%m-%d')
                except Exception:
                    _today_local = datetime.now().strftime('%Y-%m-%d')
                if self.db.is_paused(primary_uid, today_iso=_today_local):
                    continue

                # DIGESTS STOPPED BY ACCOUNT HOLDER (holder unsubscribe
                # ladder, 2026-07-30): skip catch-up ENTIRELY, gated BEFORE
                # the digest_jobs read — the scheduled path records its skip
                # as a 'paused' job row, and without this gate the 30-minute
                # catch-up loop would read that row as "missed" and dispatch
                # a catch-up thread every pass. digests_stopped fails open to
                # False, so a read error never silences a healthy household.
                if self.db.digests_stopped(primary_uid):
                    continue

                # The latest digest job is still scoped per-user in the
                # digest_jobs table (one row per attempt). For a paired
                # household run we attribute to the primary, so this query
                # works in both cases.
                last_job = self.db.get_latest_digest_job(primary_uid)
                if last_job and last_job.get('status') == 'running':
                    continue  # Already in progress

                # A letter that actually went out is the stop, even when
                # the latest digest_jobs row is a later failed/orphan
                # attempt. Catch-up used to read only that latest job, so
                # Blair (already mailed at 15:40) and Jkorver got a second
                # copy after a failed restack made the latest row look
                # like a miss (2026-08-31). Same question recovery asks.
                try:
                    import digest_recovery as _drec
                    if _drec.has_letter_today(
                            self.db, primary, datetime.now(pytz.utc)):
                        print(f"[Scheduler] no catch-up for household "
                              f"{hh_id} ({email_for_log}): already has "
                              f"today's letter")
                        continue
                except Exception as _hist_err:
                    print(f"[Scheduler] today's-letter catch-up guard "
                          f"failed open for household {hh_id}: {_hist_err}")

                # A DAY OFF IS NOT A MISSED LETTER (2026-11-12, Nov 3 code
                # review). The cron for a weekdays family only fires
                # Mon-Fri and a weekly family's only on its one day, but
                # this loop never read those settings: on a Saturday the
                # latest delivered job is Friday's, which is "before today's
                # slot", so every restart and every 30-minute reload mailed
                # a weekdays family a letter on Saturday and Sunday (and a
                # weekly family every day). Ask the same day rule the
                # missed-letter watchdog uses, which mirrors the cron.
                import missed_digest_watchdog as _mdw
                if _mdw.expected_send_local(
                        household, datetime.now(pytz.utc)) is None:
                    continue

                # Figure out when they should have last received a digest.
                digest_time = (household.get('digest_time') or '07:00').split(',')[0].strip()
                tz = pytz.timezone(timezone_str)
                now_user = datetime.now(tz)

                try:
                    h, m = map(int, digest_time.split(':'))
                except (ValueError, TypeError):
                    h, m = 7, 0
                scheduled_today = now_user.replace(hour=h, minute=m, second=0, microsecond=0)

                # If today's cron has not yet fired, wait for it. Catching up
                # now would cause a double-send when the cron fires later
                # today. (May 8 c8ea5a7 cohort got both a 17:29 catch_up and
                # a 19:00 scheduled digest the same evening.)
                if now_user < scheduled_today:
                    continue

                # YOU CANNOT MISS A SEND SCHEDULED BEFORE YOU EXISTED
                # (2026-08-30). Everything below treats "no delivered job at
                # or after today's slot" as a MISSED digest. For a brand-new
                # account there is no delivered job by definition, so a
                # customer who signs up after her own chosen send time was
                # judged to have missed this morning's letter and got an
                # instant catch-up — minutes after signup, while her 30-day
                # backfill was still running. That is how Maisie (signed up
                # 6:52pm, 7:00am slot) and Felicia (10:35pm, 7:00am slot) each
                # got an empty "Quiet so far" as their first-ever impression,
                # on the weekend school starts.
                #
                # UNCONDITIONAL, NOT FLAGGED. The blast radius is provably
                # exactly the broken population: for any account that existed
                # yesterday, created_at is in the past and scheduled_today is
                # today, so this can never fire. It only suppresses a slot
                # that genuinely predates the account.
                #
                # DELIBERATELY NOT the 6:55pm-signup/7:00pm-slot recovery the
                # FIRST_DIGEST_ON_SCHEDULE_ENABLED block below exists to
                # protect: there the slot is AFTER signup, so this guard does
                # not fire and that catch-up still runs.
                #
                # Earliest member, not the primary: on a paired household the
                # primary can be the newer row, and if ANY member existed
                # before the slot the household could really have missed it.
                # Fail-open — an unreadable created_at behaves exactly as
                # before rather than silently withholding a real digest.
                try:
                    # 2026-09-09: was a raw SELECT against a raw SQLite handle
                    # (SQLite-only placeholders); now a real method on both
                    # backends.
                    _born = self.db.household_earliest_active_member_created_at(hh_id)
                    if _born:
                        if isinstance(_born, str):
                            _born = datetime.fromisoformat(_born)
                        if _born.tzinfo is None:
                            _born = pytz.utc.localize(_born)
                        if scheduled_today <= _born.astimezone(tz):
                            print(f"[Scheduler] no catch-up for household "
                                  f"{hh_id} ({email_for_log}): today's "
                                  f"{digest_time} slot is before the account "
                                  f"existed, so nothing was missed")
                            continue
                except Exception as _born_err:
                    print(f"[Scheduler] account-age catch-up guard failed "
                          f"open for household {hh_id}: {_born_err}")

                expected_last = scheduled_today

                # FIRST_DIGEST_ON_SCHEDULE_ENABLED (2026-08-04): the
                # delivered test below must not count NON-SENDING jobs as
                # delivered. An initial_scan job never sends a digest, and a
                # first-send gate skip (status='skipped') is precisely "not
                # delivered yet" — counting either would eat the recovery
                # path (6:55pm signup, 7pm gate skip, 7:10 backfill done,
                # 7:30 catch-up says "up to date", she gets nothing until
                # tomorrow). When the latest job is non-sending, judge
                # delivery off the latest SENDING job instead. Flag OFF =
                # the latest job is used as-is, byte-identical. Fail-open to
                # the unfiltered job on any error.
                delivered_job = last_job
                try:
                    import digest_safety_gate as _dsg_fd
                    _exact_no_send = bool(
                        last_job and last_job.get('trigger_source')
                        == 'horizon_empty')
                    _first_digest_non_send = bool(
                        last_job
                        and _dsg_fd.first_digest_on_schedule_enabled()
                        and (last_job.get('trigger_source') == 'initial_scan'
                             or last_job.get('status') == 'skipped'))
                    if _exact_no_send or _first_digest_non_send:
                        delivered_job = self._latest_sending_digest_job(primary_uid)
                except Exception as fd_err:
                    print(f"[Scheduler] first-digest delivered-check filter "
                          f"failed open: {fd_err}")
                    delivered_job = (
                        None if last_job and last_job.get('trigger_source')
                        == 'horizon_empty' else last_job)

                if delivered_job:
                    last_time = delivered_job.get('created_at')
                    if isinstance(last_time, str):
                        last_time = datetime.fromisoformat(last_time)
                    if last_time.tzinfo is None:
                        last_time = pytz.utc.localize(last_time).astimezone(tz)
                    # 'duplicate_blocked' counts as delivered: Resend 409'd a
                    # RETRY because the first send for that key went through —
                    # the customer has the email. Without this, the 409-FYI
                    # reclassification would make catch-up re-render (new idem
                    # key) and send a REAL duplicate digest.
                    if (delivered_job.get('trigger_source') != 'horizon_empty'
                            and delivered_job.get('status')
                            in ('success', 'duplicate_blocked')
                            and last_time >= expected_last):
                        continue  # They're up to date

                # They missed a digest — catch up.
                # Run in a daemon thread so a hung Gmail/Claude call can't
                # lock the scheduler's reload slot indefinitely. APScheduler
                # uses max_instances=1 by default, and a synchronous catch-up
                # here previously wedged the entire interval reload (along
                # with every other interval job behind it).
                # ONE BUILD PER FAMILY AT A TIME (2026-09-02). Kristin's
                # 7:30pm first letter was still being written at 00:00 UTC
                # when this loop judged her "missed" and started a second
                # build of the same letter beside it; the watchdog then
                # added a third. A running job is not a missed digest.
                try:
                    if self.db.has_running_digest_job(primary_uid):
                        print(f"[Scheduler] no catch-up for household "
                              f"{hh_id} ({email_for_log}): a letter is "
                              f"already being written")
                        continue
                except Exception as _run_err:  # noqa: BLE001
                    print(f"[Scheduler] running-job guard failed open "
                          f"for household {hh_id}: {_run_err}")
                # AN EMPTY LETTER IS NOT RETRIED ENDLESSLY (2026-11-18). A
                # letter held empty re-reads the whole spring in paid calls;
                # one quick retry is allowed, then catch-up spaces them out
                # and stops for the day (empty_letter_limits). Fails open.
                try:
                    import empty_letter_limits as _ell
                    import oneshot_digest as _od
                    _ell_wait, _ell_why = _ell.catch_up_must_wait(
                        primary_uid, _od._family_today_iso(primary))
                    if _ell_wait:
                        print(f"[Scheduler] no catch-up for household "
                              f"{hh_id} ({email_for_log}): {_ell_why}")
                        continue
                except Exception as _ell_err:  # noqa: BLE001
                    print(f"[Scheduler] empty-letter limit failed open "
                          f"for household {hh_id}: {_ell_err}")
                # ONE SHARED LIMIT ON EXTRA BUILDS (2026-11-12, Nov 3 code
                # review). Catch-up starts its letters on threads of its
                # own, outside any pool, so a restart in the middle of a
                # wave could start a dozen full builds on top of the ones
                # already running. While this process is already writing
                # that many letters, wait for the next 30-minute reload,
                # which asks again. Counts live build threads, not
                # digest_jobs rows, so rows a killed process left
                # 'running' never hold catch-up back.
                import send_window as _sw
                _wait, _live = _sw.extra_builds_must_wait()
                if _wait:
                    print(f"[Scheduler] catch-up for household {hh_id} "
                          f"({email_for_log}) waits for the next reload: "
                          f"{_live} letters already being written")
                    continue
                print(f"[Scheduler] Catching up missed digest for household {hh_id} ({email_for_log})")
                job_id = self.db.create_digest_job(primary_uid, trigger_source='catch_up')
                from main import run_digest_for_household
                threading.Thread(
                    target=run_digest_for_household,
                    args=(hh_id,),
                    kwargs={
                        'job_id': job_id,
                        '_job_trigger_source': 'catch_up',
                    },
                    daemon=True,
                ).start()
                print(f"[Scheduler] Catch-up digest dispatched for household {hh_id}")

            except Exception as e:
                print(f"[Scheduler] Catch-up failed for household {hh_id}: {e}")
                import traceback
                traceback.print_exc()

    def _latest_sending_digest_job(self, user_id: str):
        """The most recent digest_jobs row that represents a SENDING attempt:
        excludes trigger_source='initial_scan' (the signup backfill never
        sends a digest) and status='skipped' (the first-send readiness gate's
        marker, main.run_digest_for_household). Used only by the catch-up
        delivered-check when FIRST_DIGEST_ON_SCHEDULE_ENABLED is on and the
        unfiltered latest job is one of those non-sending shapes.

        2026-09-09: was inline SQL against a raw SQLite handle (a
        SQLite-only row_factory); now database.py/database_pg.py's
        get_latest_sending_digest_job, which deliberately skips
        get_latest_digest_job's expire_stale_digest_jobs side effect --
        that sweep already ran when the caller fetched the unfiltered
        latest job. Returns a dict or None; raises to the caller, which
        fails open."""
        return self.db.get_latest_sending_digest_job(user_id)

    # ----------------------------------------------------------------- #
    # ENTITLEMENT GATE                                                   #
    # ----------------------------------------------------------------- #

    def _skip_for_entitlement(self, household: dict, primary_uid: str) -> bool:
        """True iff this household's scheduled send should be skipped because
        the HOUSEHOLD is not entitled (no live subscription on any active
        member or on the household row, nobody grandfathered, trial over)
        AND ENTITLEMENT_ENFORCEMENT_ENABLED is on.

        Shipped dark (2026-07-29). Flag OFF -> always False, i.e. today's
        behavior byte-identical. Flag ON -> the send is skipped and ONE
        digest_quality_events row per household per local day records why, so
        the skip is never silent. Fully fail-open: any error returns False
        (send it). Never deactivates, never emails, never mutates the user.

        The predicate itself is entitlement.entitled_sql(), shared with
        Database.disengaged_winback_segment — one definition, no drift. It is
        evaluated at HOUSEHOLD level (any entitled active member keeps the
        send) because a paired household's subscription can sit on either
        member's row.

        THE WARNING INTERLOCK (2026-08-07): should_skip_send now refuses to
        skip an account we cannot prove was warned first, so this returns
        False for them and we record WHY the skip didn't happen — otherwise
        an override would itself be silent.
        """
        try:
            import entitlement
            if not entitlement.should_skip_send(
                    self.db, primary_uid, household_id=household.get('id')):
                entitlement.record_override_if_applicable(
                    self.db, primary_uid,
                    household_id=household.get('id'),
                    timezone_str=household.get('timezone'))
                return False
        except Exception as e:                    # noqa: BLE001 — fail-open
            print(f"[Scheduler] entitlement gate error for household "
                  f"{household.get('id')} (sending anyway): {e}")
            return False

        email = ''
        try:
            email = (self.db.get_user(primary_uid) or {}).get('email') or ''
        except Exception:                         # noqa: BLE001 — fail-soft
            pass
        try:
            entitlement.record_skip(
                self.db, primary_uid,
                household_id=household.get('id'),
                timezone_str=household.get('timezone'),
                user_email=email,
            )
        except Exception as e:                    # noqa: BLE001 — fail-soft
            print(f"[Scheduler] entitlement skip-record failed: {e}")
        print(f"[Scheduler] Skipping household {household.get('id')} "
              f"({email or primary_uid}): not entitled (no live subscription, "
              f"not grandfathered, trial ended)")
        return True

    # ----------------------------------------------------------------- #
    # HOUSEHOLD SCHEDULING                                               #
    # ----------------------------------------------------------------- #

    def _schedule_household_digest(self, household: dict):
        """Schedule (or re-schedule) a digest cron for one household.

        Idempotent: tears down the existing `digest_household_<id>` and
        `digest_household_<id>_2` jobs before adding the new ones. Also
        tears down any leftover per-user `digest_<member_id>` jobs for
        members of this household so they can't fire alongside.
        """
        hh_id = household.get('id')
        if not hh_id:
            return

        # Default 07:00 (7 AM) for households with no time set.
        digest_time = household.get('digest_time') or '07:00'
        timezone_str = household.get('timezone') or 'America/New_York'
        digest_frequency = household.get('digest_frequency') or 'daily'
        digest_days = household.get('digest_days') or 'everyday'

        try:
            tz = pytz.timezone(timezone_str)
        except Exception as e:
            print(f"[Scheduler] Error parsing timezone for household {hh_id}: {e}")
            return

        # Parse times: single "19:00" or twice-daily "07:00,19:00"
        times = [t.strip() for t in digest_time.split(',')]
        parsed_times = []
        for t in times:
            try:
                h, m = map(int, t.split(':'))
                parsed_times.append((h, m))
            except (ValueError, TypeError):
                print(f"[Scheduler] Error parsing time '{t}' for household {hh_id}")
                continue

        if not parsed_times:
            parsed_times = [(7, 0)]

        job_id = f'digest_household_{hh_id}'
        job_id_2 = f'digest_household_{hh_id}_2'

        # Remove existing household jobs if any (idempotent reschedule)
        for jid in [job_id, job_id_2]:
            if self.scheduler.get_job(jid):
                self.scheduler.remove_job(jid)

        # Also tear down any legacy per-user jobs for this household's
        # members so they can't fire alongside the new household job.
        try:
            members = self.db.fetch_active_users_for_household(hh_id)
        except Exception:
            members = []
        for member in members:
            for legacy_jid in (
                f'digest_{member["id"]}',
                f'digest_{member["id"]}_2',
                f'week_ahead_{member["id"]}',
            ):
                if self.scheduler.get_job(legacy_jid):
                    try:
                        self.scheduler.remove_job(legacy_jid)
                    except Exception:
                        pass

        # Determine day_of_week for the cron trigger.
        if digest_frequency == 'weekly':
            valid_days = {'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'}
            day_of_week = digest_days if digest_days in valid_days else 'mon'
        elif digest_days == 'weekdays':
            day_of_week = 'mon-fri'
        else:
            day_of_week = '*'

        # Schedule primary job with first time.
        # misfire_grace_time: if the scheduler was down when the job should
        # have fired, run it anyway as long as we're within 60 minutes of
        # the scheduled time.
        hour, minute = parsed_times[0]
        self.scheduler.add_job(
            func=self._run_household_digest,
            trigger=CronTrigger(hour=hour, minute=minute, day_of_week=day_of_week, timezone=tz),
            args=[hh_id],
            id=job_id,
            name=f"Digest for household {hh_id}",
            replace_existing=True,
            misfire_grace_time=3600,
            executor=self._letter_executor(),
        )

        # For twice_daily, schedule a second job.
        if digest_frequency == 'twice_daily':
            if len(parsed_times) >= 2:
                hour2, minute2 = parsed_times[1]
            else:
                hour2, minute2 = (hour + 8) % 24, minute
            self.scheduler.add_job(
                func=self._run_household_digest,
                trigger=CronTrigger(hour=hour2, minute=minute2, day_of_week=day_of_week, timezone=tz),
                args=[hh_id],
                id=job_id_2,
                name=f"Digest (2nd) for household {hh_id}",
                replace_existing=True,
                misfire_grace_time=3600,
            executor=self._letter_executor(),
            )

        print(
            f"[Scheduler] Scheduled household {hh_id} at {digest_time} "
            f"{timezone_str} ({digest_frequency}, {digest_days})"
        )

    # ----------------------------------------------------------------- #
    # JOB CALLABLES                                                      #
    # ----------------------------------------------------------------- #

    def _run_household_digest(self, household_id: str):
        """APScheduler-fired callable. Runs one digest for one household.

        For a solo household, run_digest_for_household internally shortcuts
        to run_digest_for_user (byte-identical to the v1 path). For a paired
        household it merges + dedups across all member inboxes and sends to
        the full recipient roster.
        """
        try:
            print(f"\n[Scheduler] Running digest for household {household_id}")

            household = self.db.fetch_household(household_id)
            if not household:
                print(f"[Scheduler] Household {household_id} not found, skipping")
                return

            primary_uid = household.get('primary_user_id')
            if not primary_uid:
                print(f"[Scheduler] Household {household_id} has no primary, skipping")
                return

            # ORPHANED-HOUSEHOLD GUARD (2026-07-31, mirrors the same guard in
            # _catch_up_missed_household_digests): primary_uid is SET but no
            # longer resolves to a real users row. Without this, the daily
            # scheduled callback sails past into get_subscription_status /
            # create_digest_job / run_digest_for_household, which can only
            # ever fail deep inside run_digest_for_user and fire a spurious
            # admin alert. Skip silently — no job row, no alert — same as
            # the catch-up path.
            if not self.db.get_user(primary_uid):
                print(f"[Scheduler] Household {household_id}: primary "
                      f"{primary_uid} no longer exists, skipping")
                return

            # Explicit cancellations always skip the digest. Trial-expired
            # and past-due used to send regardless; that is now governed by
            # the entitlement gate immediately below (default OFF, so this
            # comment still describes production until the flag is flipped).
            from billing import get_subscription_status
            billing = get_subscription_status(primary_uid)
            if billing.get('status', '') == 'canceled':
                print(f"[Scheduler] Skipping household {household_id}: subscription canceled")
                return

            # ENTITLEMENT GATE (default OFF, ENTITLEMENT_ENFORCEMENT_ENABLED).
            # The comment above used to end "...Trial-expired and past-due
            # users still receive it" — that stance is what kept 14 expired
            # trials receiving digests for 30+ days. With the flag on, an
            # unentitled household is skipped here, recorded, and left
            # otherwise untouched.
            if self._skip_for_entitlement(household, primary_uid):
                return

            # RE-AUTH RESCUE: a user paused for re-auth (dead Google tokens)
            # used to be skipped entirely — no job row, no retry, no founder
            # alert loop — until they reconnect. Since 2026-11-01 (Alix:
            # never go silent) the slot still runs: the build fails on the
            # dead token as before, the pause handler keeps the job
            # 'skipped_reauth' and alerts once per episode, and then mails
            # the family a briefing from the store with the reconnect block
            # on top (reconnect_letter.py). RECONNECT_LETTER=0 restores the
            # skip.
            if self.db.is_reauth_required(primary_uid):
                import reconnect_letter
                if not reconnect_letter.enabled():
                    print(f"[Scheduler] Skipping household {household_id}: "
                          f"primary {primary_uid} paused for re-auth")
                    return
                print(f"[Scheduler] Household {household_id}: primary "
                      f"{primary_uid} paused for re-auth; building the "
                      f"reconnect letter from the store")

            # VACATION PAUSE: the household's state-owner (primary) set a
            # pause_until date via /settings/pause. While it's in the future we
            # skip the scheduled send entirely — no job row, no send. Evaluated
            # in the household's own timezone so "today" matches the customer's
            # day, not UTC. When pause_until passes, the next cron fires
            # normally with no action needed (Resume just clears the column).
            timezone_str = household.get('timezone') or 'America/New_York'
            try:
                today_local = datetime.now(pytz.timezone(timezone_str)).strftime('%Y-%m-%d')
            except Exception:
                today_local = datetime.now().strftime('%Y-%m-%d')
            if self.db.is_paused(primary_uid, today_iso=today_local):
                print(f"[Scheduler] Skipping household {household_id}: "
                      f"paused until {self.db.get_pause_until(primary_uid)}")
                return

            # Create a tracked digest job attributed to the primary
            # (digest_jobs is per-user; the primary owns household-level
            # writes).
            job_id = self.db.create_digest_job(primary_uid, trigger_source='scheduled')

            # Import here to avoid circular dependency
            from main import run_digest_for_household
            run_digest_for_household(
                household_id, job_id=job_id,
                _job_trigger_source='scheduled')

        except Exception as e:
            print(f"[Scheduler] Error running digest for household {household_id}: {e}")
            import traceback
            traceback.print_exc()
            try:
                # Best-effort: mark the job failed so the digest_jobs row
                # doesn't sit in 'running' forever.
                if 'job_id' in locals() and job_id:
                    self.db.complete_digest_job(job_id, status='failed', error=str(e))
            except Exception:
                pass

    def _run_user_digest(self, user_id: str):
        """DEPRECATED — legacy per-user callable.

        Kept so any in-flight APScheduler jobs scheduled by the previous
        deploy keep firing through their natural lifecycle until cleanup
        sweeps them. New jobs always go through _run_household_digest.
        """
        try:
            print(f"[Scheduler] Legacy _run_user_digest called for user {user_id}")
            user = self.db.get_user(user_id)
            if not user:
                return
            hh_id = user.get('household_id')
            if hh_id:
                # Forward to the household path so dedup still applies if
                # the user is paired.
                return self._run_household_digest(hh_id)

            # Pre-migration fallback: no household_id (shouldn't happen
            # post-deploy thanks to backfill_households + create_user
            # auto-create). Run the legacy per-user path.
            from billing import get_subscription_status
            billing = get_subscription_status(user_id)
            if billing.get('status', '') == 'canceled':
                return
            recipients = self.db.get_user_recipients(user_id)
            recipient_emails = [r['email'] for r in recipients]
            if user.get('email') and user['email'] not in recipient_emails:
                recipient_emails.insert(0, user['email'])
            if not recipient_emails:
                return
            job_id = self.db.create_digest_job(user_id, trigger_source='scheduled')
            from main import run_digest_for_user
            run_digest_for_user(
                user_id, recipient_emails=recipient_emails, job_id=job_id,
                _job_trigger_source='scheduled')
        except Exception as e:
            print(f"[Scheduler] Legacy _run_user_digest error for {user_id}: {e}")
            import traceback
            traceback.print_exc()

    # ----------------------------------------------------------------- #
    # EXTERNAL ENTRY POINTS                                              #
    # ----------------------------------------------------------------- #

    def update_user_schedule(self, user_id: str):
        """Backwards-compat wrapper. Resolves the user's household and
        delegates to update_household_schedule.

        Web routes (`/billing/success`, `/admin/scheduler/reload`, etc.) still
        call this. We keep the signature stable.

        For pre-migration users with NULL household_id (should not exist
        post-deploy thanks to backfill_households + auto-create in
        create_user), falls back to the legacy per-user path so they don't
        silently lose their schedule.
        """
        user = self.db.get_user(user_id)
        if not user:
            return
        if not user.get('is_active'):
            return

        hh_id = user.get('household_id')
        if hh_id:
            # The authoritative onboarding gate lives in
            # update_household_schedule (household_is_onboarded). Don't
            # block here on this single user's onboarding_complete flag —
            # a provably-served household with a stale-flag member would be
            # wrongly skipped (the carraway.heather case, 2026-06 audit).
            return self.update_household_schedule(hh_id)
        # Legacy NULL-household fallback below still needs the per-user flag
        # since there's no household to consult.
        if not user.get('onboarding_complete'):
            return

        # Fallback: pre-migration user without a household. Schedule legacy
        # per-user job to avoid silently dropping their cron.
        return self._schedule_user_digest_legacy(user)

    def update_household_schedule(self, household_id: str):
        """Schedule (or re-schedule) a household's digest cron.

        Reads the household row for time/timezone/frequency/days and
        registers `digest_household_<id>` (and `_2` for twice-daily). Tears
        down any legacy per-user jobs for the household's members so they
        can't fire alongside.

        No-ops silently if the household doesn't exist or isn't active.
        """
        household = self.db.fetch_household(household_id)
        if not household:
            return
        # Don't schedule inactive households (post-cancel webhook)
        is_active = household.get('is_active')
        if is_active is not None and not is_active:
            return
        # Only schedule a provably-set-up household: any onboarded member OR
        # a prior successful send. Was primary-flag-only, which skipped
        # provably-served stale-flag households + onboarded partners behind a
        # stale-flag primary. See database.household_is_onboarded (2026-06 audit).
        if not self.db.household_is_onboarded(household_id):
            return
        self._schedule_household_digest(household)

    def _schedule_user_digest_legacy(self, user: dict):
        """Pre-migration fallback for users with NULL household_id. Schedules
        the old-format `digest_<user_id>` cron calling _run_user_digest (which
        itself forwards back to the household path once household_id is
        populated).

        Should not be reached in practice post-deploy — backfill_households
        runs on every boot and create_user auto-creates one. Kept defensively.
        """
        user_id = user['id']
        digest_time = user.get('digest_time') or '07:00'
        timezone_str = user.get('timezone') or 'America/New_York'
        digest_frequency = user.get('digest_frequency') or 'daily'
        digest_days = user.get('digest_days') or 'everyday'

        try:
            tz = pytz.timezone(timezone_str)
        except Exception:
            return

        times = [t.strip() for t in digest_time.split(',')]
        parsed_times = []
        for t in times:
            try:
                h, m = map(int, t.split(':'))
                parsed_times.append((h, m))
            except (ValueError, TypeError):
                continue
        if not parsed_times:
            parsed_times = [(7, 0)]

        job_id = f'digest_{user_id}'
        job_id_2 = f'digest_{user_id}_2'
        for jid in [job_id, job_id_2]:
            if self.scheduler.get_job(jid):
                self.scheduler.remove_job(jid)

        if digest_frequency == 'weekly':
            valid_days = {'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'}
            day_of_week = digest_days if digest_days in valid_days else 'mon'
        elif digest_days == 'weekdays':
            day_of_week = 'mon-fri'
        else:
            day_of_week = '*'

        hour, minute = parsed_times[0]
        self.scheduler.add_job(
            func=self._run_user_digest,
            trigger=CronTrigger(hour=hour, minute=minute, day_of_week=day_of_week, timezone=tz),
            args=[user_id],
            id=job_id,
            name=f"Legacy per-user digest for {user.get('email', user_id)}",
            replace_existing=True,
            misfire_grace_time=3600,
            executor=self._letter_executor(),
        )

        if digest_frequency == 'twice_daily':
            if len(parsed_times) >= 2:
                hour2, minute2 = parsed_times[1]
            else:
                hour2, minute2 = (hour + 8) % 24, minute
            self.scheduler.add_job(
                func=self._run_user_digest,
                trigger=CronTrigger(hour=hour2, minute=minute2, day_of_week=day_of_week, timezone=tz),
                args=[user_id],
                id=job_id_2,
                name=f"Legacy per-user digest (2nd) for {user.get('email', user_id)}",
                replace_existing=True,
                misfire_grace_time=3600,
            executor=self._letter_executor(),
            )

    # ----- legacy per-user method kept for any caller that monkeypatches ---
    def schedule_user_digest(self, user: dict):
        """DEPRECATED — kept as a thin compat shim. Routes household-aware
        users through update_household_schedule; falls back to the legacy
        per-user path for NULL-household_id users.
        """
        hh_id = user.get('household_id') if user else None
        if hh_id:
            return self.update_household_schedule(hh_id)
        if user:
            return self._schedule_user_digest_legacy(user)

    def remove_user_schedule(self, user_id: str):
        """Called when user is deactivated or deleted. Tears down both the
        legacy per-user jobs AND — if this user was the primary on a 1-person
        household — the household job.
        """
        # Legacy per-user job ids
        for prefix in ['digest_', 'week_ahead_']:
            job_id = f'{prefix}{user_id}'
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)
        job_id_2 = f'digest_{user_id}_2'
        if self.scheduler.get_job(job_id_2):
            self.scheduler.remove_job(job_id_2)

        # If this user was on a household, also remove the household job
        # ONLY if no active members remain. For paired households where the
        # other member is still active, we leave the household job in place
        # (it'll re-resolve recipients on the next run).
        try:
            user = self.db.get_user(user_id)
        except Exception:
            user = None
        if user:
            hh_id = user.get('household_id')
            if hh_id:
                try:
                    remaining = self.db.fetch_active_users_for_household(hh_id)
                except Exception:
                    remaining = []
                if not remaining:
                    for jid in (f'digest_household_{hh_id}', f'digest_household_{hh_id}_2'):
                        if self.scheduler.get_job(jid):
                            self.scheduler.remove_job(jid)

        print(f"Removed schedule for user {user_id}")

    def get_scheduled_jobs(self) -> list:
        """Get list of all scheduled jobs."""
        return [
            {
                'id': job.id,
                'name': job.name,
                'next_run': job.next_run_time
            }
            for job in self.scheduler.get_jobs()
        ]


# Global scheduler instance
_scheduler: Optional[MultiUserScheduler] = None


def get_scheduler() -> MultiUserScheduler:
    """Get the global scheduler instance."""
    global _scheduler
    if _scheduler is None:
        _scheduler = MultiUserScheduler()
    return _scheduler


def start_multi_user_scheduler():
    """Start the multi-user scheduler."""
    scheduler = get_scheduler()
    scheduler.start()
    return scheduler
