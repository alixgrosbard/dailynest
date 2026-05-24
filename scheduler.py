"""
Multi-user scheduler for DailyNest.
Manages digest scheduling for multiple users.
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


class MultiUserScheduler:
    """
    Scheduler that handles digest jobs for multiple users.
    Each user can have their own digest time and timezone.
    """

    def __init__(self, db: Database = None):
        self.db = db or Database()
        self.token_manager = TokenManager(self.db)
        self.scheduler = BackgroundScheduler()
        self._running = False
        # Health tracking — surface "scheduler last reloaded" + count of
        # registered jobs on /admin so wedges show up automatically
        # instead of being discovered manually via /admin/scheduler/reload.
        self._last_reload_at = None
        self._last_reload_count = 0

    def start(self):
        """Start the scheduler and load all user jobs."""
        if self._running:
            return

        self.scheduler.start()
        self._running = True
        self._load_user_jobs()

        # Re-read user schedules from the database every 30 minutes so that
        # changes made via Settings or admin endpoints are picked up even if
        # the in-memory refresh failed (e.g. request hit a different worker).
        from apscheduler.triggers.interval import IntervalTrigger
        self.scheduler.add_job(
            func=self._load_user_jobs,
            trigger=IntervalTrigger(minutes=30),
            id='reload_user_schedules',
            name='Reload user schedules from DB',
            replace_existing=True,
        )

        print("Multi-user scheduler started!")

    def stop(self):
        """Stop the scheduler."""
        if self._running:
            self.scheduler.shutdown()
            self._running = False
            print("Scheduler stopped.")

    def _load_user_jobs(self):
        """Load digest jobs for all active users who have completed onboarding."""
        users = self.db.get_active_users()
        scheduled_count = 0

        print(f"[Scheduler] Found {len(users)} active users")
        for user in users:
            onboarded = user.get('onboarding_complete')
            print(f"[Scheduler] User {user.get('email')}: onboarding_complete={onboarded}, digest_time={user.get('digest_time')}")
            if not onboarded:
                continue
            try:
                self.schedule_user_digest(user)
                scheduled_count += 1
                print(f"[Scheduler] Scheduled digest for {user.get('email')}")
            except Exception as e:
                print(f"[Scheduler] FAILED to schedule for {user.get('email')}: {e}")
                import traceback
                traceback.print_exc()

        print(f"[Scheduler] Scheduled digests for {scheduled_count} users")

        # Stamp the successful-reload timestamp BEFORE catch-up so the
        # admin health badge can distinguish "scheduler is alive" from
        # "catch-up loop hung." Catch-up failures don't invalidate the
        # registration step that just succeeded.
        from datetime import datetime as _dt, timezone as _tz
        self._last_reload_at = _dt.now(_tz.utc)
        self._last_reload_count = scheduled_count

        # Catch up on any missed digests (e.g. after restart or downtime)
        self._catch_up_missed_digests(users)

    def _catch_up_missed_digests(self, users: list):
        """Check each user and fire digest immediately if they missed their last one."""
        for user in users:
            if not user.get('onboarding_complete'):
                continue
            try:
                user_id = user['id']
                email = user.get('email', user_id)

                # Only explicit cancellations skip catch-up. Trial-expired,
                # past-due, and never-finished-Stripe-Checkout users still
                # get their digest — we'd rather over-send than gate value
                # on payment state during early growth.
                from billing import get_subscription_status
                billing = get_subscription_status(user_id)
                if billing.get('status', '') == 'canceled':
                    continue

                # Get their last successful digest
                last_job = self.db.get_latest_digest_job(user_id)
                if last_job and last_job.get('status') == 'running':
                    continue  # Already in progress

                # Figure out when they should have last received a digest.
                # Default 07:00 (7 AM) for users who never picked a time —
                # matches the onboarding form's recommended morning slot.
                digest_time = user.get('digest_time', '07:00').split(',')[0].strip()
                timezone_str = user.get('timezone', 'America/New_York')
                tz = pytz.timezone(timezone_str)
                now_user = datetime.now(tz)

                h, m = map(int, digest_time.split(':'))
                scheduled_today = now_user.replace(hour=h, minute=m, second=0, microsecond=0)

                # If today's cron has not yet fired, wait for it. Catching up
                # now would cause a double-send when the cron fires later
                # today. Backstory: May 8 c8ea5a7 cohort got both a 17:29
                # catch_up and a 19:00 scheduled digest the same evening.
                if now_user < scheduled_today:
                    print(f"[Scheduler] Catch-up skipping for user_id={user_id} ({email}): today's cron at {digest_time} has not yet fired")
                    continue

                expected_last = scheduled_today

                # Check if they got a successful digest since then
                if last_job:
                    last_time = last_job.get('created_at')
                    if isinstance(last_time, str):
                        last_time = datetime.fromisoformat(last_time)
                    # DB timestamps are UTC — convert to user's timezone
                    if last_time.tzinfo is None:
                        last_time = pytz.utc.localize(last_time).astimezone(tz)
                    if last_job.get('status') == 'success' and last_time >= expected_last:
                        continue  # They're up to date

                # They missed a digest — catch up.
                # Run in a daemon thread so a hung Gmail/Claude call can't
                # lock the scheduler's reload slot indefinitely. APScheduler
                # uses max_instances=1 by default, and a synchronous catch-up
                # here previously wedged the entire interval reload (along
                # with every other interval job behind it).
                print(f"[Scheduler] Catching up missed digest for {email}")
                job_id = self.db.create_digest_job(user_id, trigger_source='catch_up')
                from main import run_digest_for_user
                threading.Thread(
                    target=run_digest_for_user,
                    args=(user_id,),
                    kwargs={'job_id': job_id},
                    daemon=True,
                ).start()
                print(f"[Scheduler] Catch-up digest dispatched for {email}")

            except Exception as e:
                print(f"[Scheduler] Catch-up failed for {user.get('email', '?')}: {e}")
                import traceback
                traceback.print_exc()

    def schedule_user_digest(self, user: dict):
        """Schedule a digest job for a specific user."""
        user_id = user['id']
        # Default 07:00 (7 AM) for users who never picked a time. Matches
        # the onboarding form's recommended morning slot — flipped from
        # 7 PM to 7 AM May 3 2026 (memory: onboarding_default_time_7am.md)
        # because the path-of-least-resistance was driving 7 PM, which
        # contradicts DailyNest's morning-briefing positioning.
        digest_time = user.get('digest_time', '07:00')
        timezone_str = user.get('timezone', 'America/New_York')
        digest_frequency = user.get('digest_frequency', 'daily')
        digest_days = user.get('digest_days', 'everyday')

        try:
            tz = pytz.timezone(timezone_str)
        except Exception as e:
            print(f"Error parsing timezone for user {user_id}: {e}")
            return

        # Parse times: single time "19:00" or twice-daily "07:00,19:00"
        times = [t.strip() for t in digest_time.split(',')]
        parsed_times = []
        for t in times:
            try:
                h, m = map(int, t.split(':'))
                parsed_times.append((h, m))
            except (ValueError, TypeError):
                print(f"Error parsing time '{t}' for user {user_id}")
                continue

        if not parsed_times:
            parsed_times = [(7, 0)]  # fallback to 7 AM (matches onboarding default)

        job_id = f'digest_{user_id}'
        job_id_2 = f'digest_{user_id}_2'

        # Remove existing jobs if any
        for jid in [job_id, job_id_2]:
            if self.scheduler.get_job(jid):
                self.scheduler.remove_job(jid)

        # Determine day_of_week for the cron trigger
        if digest_frequency == 'weekly':
            # Use the user's chosen day from digest_days; fall back to Monday for
            # legacy weekly users whose digest_days is 'everyday' or unset.
            valid_days = {'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'}
            day_of_week = digest_days if digest_days in valid_days else 'mon'
        elif digest_days == 'weekdays':
            day_of_week = 'mon-fri'
        else:
            # Default to every day — 'everyday', unset, or any unexpected value
            day_of_week = '*'

        # Schedule primary job with first time
        # misfire_grace_time: if the scheduler was down when the job should have
        # fired, run it anyway as long as we're within 60 minutes of the scheduled time.
        hour, minute = parsed_times[0]
        self.scheduler.add_job(
            func=self._run_user_digest,
            trigger=CronTrigger(hour=hour, minute=minute, day_of_week=day_of_week, timezone=tz),
            args=[user_id],
            id=job_id,
            name=f"Digest for {user.get('email', user_id)}",
            replace_existing=True,
            misfire_grace_time=3600,
        )

        # For twice_daily, schedule second job with second time (or +8 hours fallback)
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
                name=f"Digest (2nd) for {user.get('email', user_id)}",
                replace_existing=True,
                misfire_grace_time=3600,
            )

        # Legacy Week Ahead job (Sun 6 PM hardcoded) is RETIRED. Sunday
        # Lookahead — a forward-looking format that auto-replaces the
        # Sunday daily digest at the user's chosen digest_time — is the
        # current product. We defensively remove any in-memory Week Ahead
        # job carried over from a previous deploy so the duplicate 6 PM
        # send doesn't keep firing for already-loaded users.
        week_ahead_job_id = f'week_ahead_{user_id}'
        if self.scheduler.get_job(week_ahead_job_id):
            self.scheduler.remove_job(week_ahead_job_id)

        print(f"Scheduled digest for {user.get('email', user_id)} at {digest_time} {timezone_str} ({digest_frequency}, {digest_days})")

    def _run_user_digest(self, user_id: str):
        """Run digest for a specific user, sending to all active recipients."""
        try:
            print(f"\n[Scheduler] Running digest for user {user_id}")

            # Only explicit cancellations skip the digest. Trial-expired
            # and past-due users still receive it — we'd rather over-send
            # than gate value on payment state during early growth.
            from billing import get_subscription_status
            billing = get_subscription_status(user_id)
            status = billing.get('status', '')
            if status == 'canceled':
                user = self.db.get_user(user_id)
                print(f"[Scheduler] Skipping digest for {user.get('email', user_id)}: subscription canceled")
                return

            # Get all active recipients for this user
            recipients = self.db.get_user_recipients(user_id)
            recipient_emails = [r['email'] for r in recipients]

            # Also include the user's own email as a recipient
            user = self.db.get_user(user_id)
            if user and user.get('email'):
                user_email = user['email']
                if user_email not in recipient_emails:
                    recipient_emails.insert(0, user_email)

            if not recipient_emails:
                print(f"[Scheduler] No recipients for user {user_id}, skipping digest")
                return

            # Create a tracked job for the scheduled digest
            job_id = self.db.create_digest_job(user_id, trigger_source='scheduled')

            # Import here to avoid circular dependency
            from main import run_digest_for_user
            run_digest_for_user(user_id, recipient_emails=recipient_emails, job_id=job_id)

        except Exception as e:
            print(f"[Scheduler] Error running digest for user {user_id}: {e}")
            import traceback
            traceback.print_exc()

    def _run_week_ahead(self, user_id: str):
        """Run the Week Ahead email for a specific user."""
        try:
            print(f"\n[Scheduler] Running Week Ahead for user {user_id}")

            # Only explicit cancellations skip Week Ahead.
            from billing import get_subscription_status
            billing = get_subscription_status(user_id)
            status = billing.get('status', '')
            if status == 'canceled':
                user = self.db.get_user(user_id)
                print(f"[Scheduler] Skipping Week Ahead for {user.get('email', user_id)}: subscription canceled")
                return

            from main import run_week_ahead_for_user
            run_week_ahead_for_user(user_id)

        except Exception as e:
            print(f"[Scheduler] Error running Week Ahead for user {user_id}: {e}")
            import traceback
            traceback.print_exc()

    def update_user_schedule(self, user_id: str):
        """Called when user updates their digest time."""
        user = self.db.get_user(user_id)
        if user and user.get('is_active') and user.get('onboarding_complete'):
            self.schedule_user_digest(user)

    def update_household_schedule(self, household_id: str):
        """Household-level façade over update_user_schedule.

        v1 LIMITATION (DELIBERATE): for a 1-person household — which is everyone
        today — this is byte-identical to update_user_schedule(primary_user_id).
        The proper per-household job rewrite (new job_id format
        `digest_household_<household_id>`, one job per household calling
        run_digest_for_household, legacy job cleanup) happens in Phase 5 when
        paired households actually exist.

        No-ops silently if the household doesn't exist or has no primary.

        See: docs/superpowers/plans/2026-05-24-multi-account-household.md (Task 2.4).
        """
        household = self.db.fetch_household(household_id)
        if not household:
            return
        primary_user_id = household.get('primary_user_id')
        if not primary_user_id:
            return
        self.update_user_schedule(primary_user_id)

    def remove_user_schedule(self, user_id: str):
        """Called when user is deactivated or deleted."""
        for prefix in ['digest_', 'week_ahead_']:
            job_id = f'{prefix}{user_id}'
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)
        # Also remove secondary digest job
        job_id_2 = f'digest_{user_id}_2'
        if self.scheduler.get_job(job_id_2):
            self.scheduler.remove_job(job_id_2)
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
