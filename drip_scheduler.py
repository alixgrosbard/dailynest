"""
Drip email scheduler for DailyNest trial nurture sequence.
Handles scheduling, querying, and sending drip emails based on user signup dates.
"""

from datetime import datetime, timedelta
from typing import List, Dict, Optional

from database import Database
from drip_emails import get_drip_email, DRIP_SCHEDULE
from token_manager import TokenManager
from gmail_client import GmailClient


def schedule_drip_emails(user_id: str, signup_date: datetime = None, db: Database = None):
    """
    Schedule all drip emails for a new trial user.
    Called once when a user first signs up.
    """
    db = db or Database()
    if signup_date is None:
        signup_date = datetime.now()

    db.schedule_user_drips(user_id, signup_date)


def get_pending_drips(current_time: datetime = None, db: Database = None) -> List[Dict]:
    """
    Return all drip emails that are due to be sent (scheduled_at <= current_time and not yet sent).
    """
    db = db or Database()
    if current_time is None:
        current_time = datetime.now()

    return db.get_pending_drips(current_time)


def send_drip(user_id: str, drip_number: int, db: Database = None) -> bool:
    """
    Generate and send a single drip email to a user.
    Pulls real stats from the database and sends via the user's Gmail API credentials.
    Returns True on success, False on failure.
    """
    db = db or Database()

    user = db.get_user(user_id)
    if not user:
        print(f"[Drip] User {user_id} not found, skipping drip {drip_number}")
        return False

    if not user.get('is_active'):
        print(f"[Drip] User {user_id} is inactive, skipping drip {drip_number}")
        db.mark_drip_sent(user_id, drip_number)
        return False

    # Don't send drips to users who haven't completed onboarding or received a digest
    if not user.get('onboarding_complete'):
        print(f"[Drip] User {user_id} hasn't completed onboarding, skipping drip {drip_number}")
        return False  # Don't mark sent — retry later when they finish onboarding

    user_stats = _get_user_stats(user_id, db)
    if user_stats['digests_sent'] == 0 and drip_number > 1:
        print(f"[Drip] User {user_id} has received 0 digests, skipping drip {drip_number}")
        return False  # Don't mark sent — retry later when they get a digest

    # Check if user already has a paid subscription (skip drip if so)
    if user.get('stripe_subscription_id'):
        print(f"[Drip] User {user_id} already subscribed, skipping drip {drip_number}")
        db.mark_drip_sent(user_id, drip_number)
        return False

    # Pull real stats from the database
    user_stats = _get_user_stats(user_id, db)

    # Generate the email content
    email = get_drip_email(
        drip_number=drip_number,
        user_stats=user_stats,
        user_name=user.get('display_name', '')
    )

    if not email:
        print(f"[Drip] No template for drip {drip_number}, skipping")
        return False

    try:
        from email_service import send_email as sendgrid_send
        sendgrid_send(
            to=user['email'],
            subject=email['subject'],
            html_body=email['html_body'],
            text_body=email['text_body'],
            extra_headers={
                'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
            }
        )
        db.mark_drip_sent(user_id, drip_number)
        print(f"[Drip] Sent drip {drip_number} to {user['email']}")
        return True

    except Exception as e:
        print(f"[Drip] Failed to send drip {drip_number} to {user['email']}: {e}")
        return False


def process_pending_drips(db: Database = None):
    """
    Check for and send all pending drip emails. Called periodically by the scheduler.
    """
    db = db or Database()
    pending = get_pending_drips(db=db)

    if not pending:
        return

    print(f"[Drip] Processing {len(pending)} pending drip(s)")
    for drip in pending:
        send_drip(drip['user_id'], drip['drip_number'], db=db)


def process_coparent_reminders(db: Database = None):
    """
    Check for and send co-parent reminder emails to eligible users.
    Sends once to users who signed up 5+ days ago, have completed onboarding,
    have received at least 1 digest, and have 0 digest recipients.
    Called periodically by the scheduler alongside drip processing.
    """
    db = db or Database()

    try:
        eligible_users = db.get_coparent_reminder_eligible_users()
    except Exception as e:
        print(f"[CoparentReminder] Error querying eligible users: {e}")
        return

    if not eligible_users:
        return

    print(f"[CoparentReminder] Found {len(eligible_users)} eligible user(s)")

    from email_service import send_coparent_reminder

    for user in eligible_users:
        try:
            send_coparent_reminder(
                to_email=user['email'],
                user_name=user.get('display_name', '')
            )
            db.mark_coparent_reminder_sent(user['id'])
        except Exception as e:
            print(f"[CoparentReminder] Failed to send to {user['email']}: {e}")


def process_abandoned_billing_emails(db: Database = None):
    """Send the abandoned-billing follow-up email.

    Sends once to users who completed onboarding 24+ hours ago, are not
    grandfathered, and never finished Stripe Checkout (no stripe_customer_id).
    Called periodically by the scheduler alongside drip processing.
    """
    db = db or Database()

    try:
        eligible_users = db.get_abandoned_billing_eligible_users()
    except Exception as e:
        print(f"[AbandonedBilling] Error querying eligible users: {e}")
        return

    if not eligible_users:
        return

    print(f"[AbandonedBilling] Found {len(eligible_users)} eligible user(s)")

    from email_service import send_abandoned_billing_email

    for user in eligible_users:
        try:
            send_abandoned_billing_email(
                to_email=user['email'],
                user_name=user.get('display_name', '')
            )
            db.mark_abandoned_billing_email_sent(user['id'])
        except Exception as e:
            print(f"[AbandonedBilling] Failed to send to {user['email']}: {e}")


def process_customization_nudges(db: Database = None):
    """Check for and send 'Make DailyNest Yours' customization nudges.

    Sends once to users who signed up 3+ days ago, completed onboarding,
    received at least 1 digest, and haven't added kids or priorities yet.
    Called periodically by the scheduler.
    """
    db = db or Database()

    try:
        eligible_users = db.get_customization_nudge_eligible_users()
    except Exception as e:
        print(f"[CustomizationNudge] Error querying eligible users: {e}")
        return

    if not eligible_users:
        return

    print(f"[CustomizationNudge] Found {len(eligible_users)} eligible user(s)")

    from email_service import send_customization_nudge

    for user in eligible_users:
        try:
            send_customization_nudge(
                to_email=user['email'],
                user_name=user.get('display_name', '')
            )
            db.mark_customization_nudge_sent(user['id'])
        except Exception as e:
            print(f"[CustomizationNudge] Failed to send to {user['email']}: {e}")


def _get_user_stats(user_id: str, db: Database) -> dict:
    """Pull real user stats from the database for drip email personalization."""
    stats = {
        'emails_processed': 0,
        'events_found': 0,
        'action_items': 0,
        'digests_sent': 0,
    }

    try:
        with db._connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                "SELECT COUNT(*) FROM processed_emails WHERE user_id = ?",
                (user_id,)
            )
            stats['emails_processed'] = cursor.fetchone()[0]

            cursor.execute(
                "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
                (user_id,)
            )
            stats['events_found'] = cursor.fetchone()[0]

            cursor.execute(
                "SELECT COUNT(*) FROM digest_history WHERE user_id = ?",
                (user_id,)
            )
            stats['digests_sent'] = cursor.fetchone()[0]

            # Sum items_extracted across all digests for this user
            cursor.execute(
                "SELECT COALESCE(SUM(items_extracted), 0) FROM digest_history WHERE user_id = ?",
                (user_id,)
            )
            stats['action_items'] = cursor.fetchone()[0]

    except Exception as e:
        print(f"[Drip] Error fetching stats for user {user_id}: {e}")

    return stats
