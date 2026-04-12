"""
Multi-user scheduler for DailyNest.
Manages digest scheduling for multiple users.
"""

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
            if onboarded:
                try:
                    self.schedule_user_digest(user)
                    scheduled_count += 1
                    print(f"[Scheduler] Scheduled digest for {user.get('email')}")
                except Exception as e:
                    print(f"[Scheduler] FAILED to schedule for {user.get('email')}: {e}")
                    import traceback
                    traceback.print_exc()

        print(f"[Scheduler] Scheduled digests for {scheduled_count} users")

    def schedule_user_digest(self, user: dict):
        """Schedule a digest job for a specific user."""
        user_id = user['id']
        digest_time = user.get('digest_time', '19:00')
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
            parsed_times = [(19, 0)]  # fallback to 7pm

        job_id = f'digest_{user_id}'
        job_id_2 = f'digest_{user_id}_2'

        # Remove existing jobs if any
        for jid in [job_id, job_id_2]:
            if self.scheduler.get_job(jid):
                self.scheduler.remove_job(jid)

        # Determine day_of_week for the cron trigger
        if digest_frequency == 'weekly':
            day_of_week = 'mon'
        elif digest_days == 'weekdays':
            day_of_week = 'mon-fri'
        else:
            # Default to every day — 'everyday', unset, or any unexpected value
            day_of_week = '*'

        # Schedule primary job with first time
        hour, minute = parsed_times[0]
        self.scheduler.add_job(
            func=self._run_user_digest,
            trigger=CronTrigger(hour=hour, minute=minute, day_of_week=day_of_week, timezone=tz),
            args=[user_id],
            id=job_id,
            name=f"Digest for {user.get('email', user_id)}",
            replace_existing=True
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
                replace_existing=True
            )

        print(f"Scheduled digest for {user.get('email', user_id)} at {digest_time} {timezone_str} ({digest_frequency}, {digest_days})")

    def _run_user_digest(self, user_id: str):
        """Run digest for a specific user, sending to all active recipients."""
        try:
            print(f"\n[Scheduler] Running digest for user {user_id}")

            # Check billing status — skip digest if trial expired and no subscription
            from billing import get_subscription_status
            billing = get_subscription_status(user_id)
            status = billing.get('status', '')
            if status in ('trial_expired', 'canceled', 'past_due'):
                user = self.db.get_user(user_id)
                print(f"[Scheduler] Skipping digest for {user.get('email', user_id)}: billing status is '{status}'")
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

    def update_user_schedule(self, user_id: str):
        """Called when user updates their digest time."""
        user = self.db.get_user(user_id)
        if user and user.get('is_active') and user.get('onboarding_complete'):
            self.schedule_user_digest(user)

    def remove_user_schedule(self, user_id: str):
        """Called when user is deactivated or deleted."""
        job_id = f'digest_{user_id}'
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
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
