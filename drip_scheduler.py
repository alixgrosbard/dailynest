"""
Drip email scheduler for DailyNest trial nurture sequence.
Handles scheduling, querying, and sending drip emails based on user signup dates.
"""

import os
import html as _html
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional

import db_portable
from database import Database
from drip_emails import get_drip_email, DRIP_SCHEDULE
from token_manager import TokenManager
from gmail_client import GmailClient


# ---------------------------------------------------------------------------
# CRM PAUSE (founder directive 2026-07-28): "pause all customer emails outside
# of onboarding" while the whole lifecycle flow is redesigned.
#
# DEFAULT IS PAUSED. This is a code-level pause, not a dark flag — the sequence
# currently teaches digest controls that no longer exist (Edit / "Who's got
# it?" / Dismiss), points customers at a dead forward-in mailbox, and can bill
# a low-signal inbox against a "0 emails scanned" receipt. It should not run
# again until the redesign is approved.
#
# WHAT THIS PAUSES: the 5-email nurture sequence (drips 1/8/9/7/4) and the
# seasonal summer-camp blast.
# WHAT IT DELIBERATELY DOES NOT PAUSE: the daily digest (the product itself),
# the post-payment signup confirmation (added 2026-07-31 — transactional, and
# squarely inside the "outside of onboarding" carve-out in the directive; it
# has its own default-OFF SIGNUP_CONFIRMATION_EMAIL flag as its control),
# the two onboarding rescue emails (abandoned-billing, incomplete-onboarding),
# the reauth/reconnect notice (the customer's inbox is genuinely broken and
# staying silent leaves the product dead), the money-protection billing/trial
# notices behind CRM_MONEY_PROTECTION_ENABLED (a charge tomorrow is still her
# problem even while Gmail is disconnected), forward-in confirmations and
# household invites (both user-initiated), and the pre-signup demo funnel.
#
# TO RESUME: set CRM_EMAILS_PAUSED=0 in the Render web-service env. Read at
# call time, so no redeploy is needed.
#
# RESUME CAVEAT: a paused drip is skipped WITHOUT being marked sent, so the
# row stays due. That preserves the option to resume, but it means flipping
# the flag back on would fire every overdue drip at once. Expire or reschedule
# the backlog before resuming. See docs/CRM_REDESIGN_2026-07.md.
# ---------------------------------------------------------------------------
def crm_emails_paused() -> bool:
    """True when the lifecycle/CRM email sequence is paused. Defaults to
    PAUSED; only an explicit off-value resumes sending. Fail-safe: any error
    reading the env keeps us paused rather than accidentally emailing."""
    try:
        v = (os.environ.get('CRM_EMAILS_PAUSED') or '').strip().lower()
        return v not in ('0', 'false', 'no', 'off')
    except Exception:
        return True


# ---------------------------------------------------------------------------
# EXPIRING THE BACKLOG (founder, 2026-09-07: "yes expire the july backlog").
#
# The pause above skips a due letter WITHOUT marking it sent, so every row it
# skipped is still due. Measured on the mirror 2026-09-06: 166 pending rows
# across drips 1/4/5/6/7/8/9, the oldest due since May. Unpausing with those
# in place does not resume a sequence, it fires 166 letters in one tick — the
# Aug 31 shape again, an order of magnitude larger.
#
# So this expires them: status 'skipped', which is the terminal state the
# processor already ignores. It cannot send anything; it can only stop a send.
# Rows are left exactly where they are otherwise, so the history of who was
# due what is still readable.
#
# It runs from the watchdog sweep on a one-shot token rather than an admin URL
# because the endpoint needs the admin key pasted by hand, which is how the
# July backlog survived two redesigns. DRIP_BACKLOG_EXPIRE_NOW is free text on
# the DIGEST_RECOVERY_RUN_NOW idiom: set it to any new value and the next
# sweep expires the backlog once. The honoured value is remembered in the
# database (app_state), so the same value never fires twice and a restart
# cannot spend a second run.
#
# NOT scoped to July. "Overdue and still pending" is the whole class, and a
# row due last week is exactly as dangerous as one due in July.
#
# SUNSET: delete the token, this block and expire_backlog_tick once the
# nurture sequence is either deleted or replaced by lifecycle.py for good —
# a backlog can only build again while a paused sequence still holds rows.
# ---------------------------------------------------------------------------
def _expire_marker_dir():
    folder = '/tmp'
    try:
        import oneshot_digest
        folder = oneshot_digest.shadow_artifact_dir()
    except Exception:
        pass
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        folder = '/tmp'
    return folder


def _expire_token_marker_path():
    """The pre-app_state dot-file. Read once, only to carry an old value
    into the table; nothing writes it any more."""
    return os.path.join(_expire_marker_dir(), '.drip_backlog_expire_now')


_EXPIRE_KEY = 'run_now:drip_backlog_expire'


def expire_backlog_requested() -> bool:
    """Did someone ask for the backlog to be expired, once?

    Returns True at most once per distinct token value. Refuses when the
    honoured value cannot be written down: firing on every sweep forever
    is worse than not firing, and the operator can see the refusal.
    """
    token = (os.environ.get('DRIP_BACKLOG_EXPIRE_NOW') or '').strip()
    if not token:
        return False
    try:
        import app_state
        app_state.migrate_legacy_file(_EXPIRE_KEY, _expire_token_marker_path())
        if app_state.get(_EXPIRE_KEY) == token:
            return False
        return bool(app_state.claim(_EXPIRE_KEY, token))
    except Exception:
        return False


def expire_backlog(db: Database = None) -> dict:
    """Mark every overdue pending drip row 'skipped'. Returns what it did,
    broken down per drip number so the count is readable rather than a
    single total nobody can check."""
    db = db or Database()
    with db._connection() as conn:
        cursor = conn.cursor()
        now_utc = db_portable.utc_stamp()
        cursor.execute(
            """SELECT drip_number, count(*) FROM user_drips
               WHERE status = 'pending' AND scheduled_at <= ?
               GROUP BY drip_number ORDER BY drip_number""",
            (now_utc,)
        )
        by_drip = {int(r[0]): int(r[1]) for r in cursor.fetchall()}
        cursor.execute(
            """UPDATE user_drips SET status = 'skipped'
               WHERE status = 'pending' AND scheduled_at <= ?""",
            (now_utc,)
        )
        expired = cursor.rowcount
        conn.commit()
    print(f"[drip-backlog] expired={expired} by_drip={by_drip}")
    return {'expired': expired, 'by_drip': by_drip}


def expire_backlog_tick(db: Database = None) -> dict:
    """Watchdog hook. Does nothing unless a fresh token is set."""
    if not expire_backlog_requested():
        return {'ran': False}
    try:
        out = expire_backlog(db)
        out['ran'] = True
        return out
    except Exception as e:
        print(f"[drip-backlog] expire failed: {e}")
        return {'ran': True, 'error': str(e)}


def schedule_drip_emails(user_id: str, signup_date: datetime = None, db: Database = None):
    """
    Schedule all drip emails for a new trial user.
    Called once when a user first signs up.
    """
    db = db or Database()
    if signup_date is None:
        signup_date = datetime.now()

    db.schedule_user_drips(user_id, signup_date)


def _send_user_with_timezone(db, user: dict) -> dict:
    """Return the selector row with its authoritative timezone.

    Legacy selectors are intentionally narrow and some fixtures/old database
    adapters omit ``timezone``.  Read the full user row instead of widening
    or mutating the selector schema, then let the shared clock helper apply
    its documented New York fallback only when the account itself is blank.
    """
    user = dict(user or {})
    if user.get('timezone'):
        return user
    try:
        full = db.get_user(user.get('id')) if db is not None else None
    except Exception as e:
        print(f"[Drip] timezone lookup failed for {user.get('id')}: {e}")
        full = None
    if isinstance(full, dict):
        merged = dict(user)
        merged.update({k: v for k, v in full.items() if v is not None})
        return merged
    return user


def _legacy_daytime_window(user: dict, now_utc: datetime = None) -> bool:
    """Legacy customer mail may leave only during local 10:00-11:59."""
    import pytz
    if now_utc is None:
        now_utc = datetime.now(pytz.utc)
    elif now_utc.tzinfo is None:
        now_utc = pytz.utc.localize(now_utc)
    user = user or {}
    tz_name = (user.get('timezone') or '').strip() or 'America/New_York'
    try:
        local = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        try:
            local = now_utc.astimezone(pytz.timezone('America/New_York'))
        except Exception:
            return False
    if local.hour not in (10, 11):
        return False
    # The stricter weekday-10am rule remains an additional safety floor when
    # its existing switch is enabled.  A deferred row remains pending.
    if _rescue_email_time_gate_enabled() and not _is_good_rescue_email_send_time(
            user.get('timezone'), now_utc=now_utc):
        return False
    return True


def get_pending_drips(current_time: datetime = None, db: Database = None) -> List[Dict]:
    """
    Return all drip emails that are due to be sent (scheduled_at <= current_time and not yet sent).
    """
    db = db or Database()
    if current_time is None:
        current_time = datetime.now()

    return db.get_pending_drips(current_time)


def send_drip(user_id: str, drip_number: int, db: Database = None,
              now_utc: datetime = None) -> bool:
    """
    Generate and send a single drip email to a user.
    Pulls real stats from the database and sends via the user's Gmail API credentials.
    Returns True on success, False on failure.
    """
    # CRM PAUSE — guarded here (not only in the processor) so that ANY caller,
    # including a bulk admin path, is covered. Deliberately does NOT mark the
    # drip sent: the row stays due so the pause is reversible.
    if crm_emails_paused():
        print(f"[Drip] CRM emails paused (CRM_EMAILS_PAUSED) — "
              f"skipping drip {drip_number} for user {user_id}, not marked sent")
        return False

    db = db or Database()

    user = db.get_user(user_id)
    if not user:
        print(f"[Drip] User {user_id} not found, skipping drip {drip_number}")
        return False

    user = _send_user_with_timezone(db, user)
    if not _legacy_daytime_window(user, now_utc=now_utc):
        print(f"[Drip] User {user_id} outside the local 10am-noon window; "
              f"deferring drip {drip_number} without marking sent")
        return False

    if not user.get('is_active'):
        print(f"[Drip] User {user_id} is inactive, skipping drip {drip_number}")
        db.mark_drip_sent(user_id, drip_number)
        return False

    # Holder "stop my digests" (users.digests_stopped_at, 2026-07-30). The
    # old stop mechanism set is_active=0, which the check above caught; the
    # new column must keep that coverage — a customer who just said "stop"
    # reading a nurture drip the next morning would see a broken
    # unsubscribe. Marked sent, same as the inactive skip (resuming digests
    # doesn't resurrect stale trial drips). Fail-open: a read error sends.
    if user.get('digests_stopped_at'):
        print(f"[Drip] User {user_id} stopped their digests, "
              f"skipping drip {drip_number}")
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

    # Grandfathered users (free forever, pre-Apr-28 signups) skip drips —
    # the sequence is built around conversion + retention for paying
    # customers and would feel out of place for free-forever accounts.
    if user.get('grandfathered'):
        print(f"[Drip] User {user_id} is grandfathered, skipping drip {drip_number}")
        db.mark_drip_sent(user_id, drip_number)
        return False

    # Subscription gate. Under the new card-required flow EVERY active
    # user has a stripe_subscription_id from signup; the question is its
    # current Stripe status. Skip only if the subscription is gone or
    # in a failed/abandoned state.
    sub_id = user.get('stripe_subscription_id')
    if sub_id:
        try:
            import stripe
            sub = stripe.Subscription.retrieve(sub_id)
            if sub.status in ('canceled', 'unpaid', 'incomplete_expired'):
                print(f"[Drip] User {user_id} subscription={sub.status}, skipping drip {drip_number}")
                db.mark_drip_sent(user_id, drip_number)
                return False
        except Exception as e:
            print(f"[Drip] Stripe status check failed for user {user_id}: {e}")
            return False  # Retry later, don't risk a misfire

    # Drip 4 has two variants based on whether the user has added any
    # digest recipients. With recipients = reflective alt copy. Without
    # recipients = the conversion ask (Luckie's most important email).
    # Drip 9 runs the same check inside get_drip_email (gated to
    # no-recipients users only).
    has_recipients = False
    if drip_number == 4:
        try:
            recipients = db.get_user_recipients(user_id)
            has_recipients = any(r.get('is_active') for r in recipients)
        except Exception as e:
            print(f"[Drip] Recipient check failed for user {user_id}: {e}")
            # Default to the conversion ask if we can't tell
            has_recipients = False

    # Generate the email content
    email = get_drip_email(
        drip_number=drip_number,
        user_stats=user_stats,
        user_name=user.get('display_name', ''),
        has_recipients=has_recipients,
        digest_time=user.get('digest_time'),
        user_id=user_id,
    )

    if not email:
        print(f"[Drip] No template for drip {drip_number}, skipping")
        return False

    try:
        from email_service import (send_customer_email as sendgrid_send,
                                   signed_unsubscribe_url)
        unsub = signed_unsubscribe_url(user_id)
        sendgrid_send(
            to=user['email'],
            subject=email['subject'],
            html_body=email['html_body'],
            text_body=email['text_body'],
            unsubscribe_url=unsub,
            extra_headers={
                'List-Unsubscribe': f'<{unsub}>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
            }
        )
        db.mark_drip_sent(user_id, drip_number)
        print(f"[Drip] Sent drip {drip_number} to {user['email']}")
        return True

    except Exception as e:
        print(f"[Drip] Failed to send drip {drip_number} to {user['email']}: {e}")
        return False


def process_pending_drips(db: Database = None, now_utc: datetime = None):
    """
    Check for and send all pending drip emails. Called periodically by the scheduler.
    """
    # CRM PAUSE — return before touching the DB so a paused deploy does no work
    # and leaves every pending row untouched. send_drip guards independently.
    if crm_emails_paused():
        print("[Drip] CRM emails paused (CRM_EMAILS_PAUSED) — processor is a no-op")
        return

    db = db or Database()
    pending = get_pending_drips(db=db)

    if not pending:
        return

    print(f"[Drip] Processing {len(pending)} pending drip(s)")
    for drip in pending:
        send_drip(drip['user_id'], drip['drip_number'], db=db,
                  now_utc=now_utc)


# ---------------------------------------------------------------------------
# TIME-OF-DAY GATE for the two 24-hour rescue emails (2026-08-02)
#
# Bug fixed the same day: get_abandoned_billing_eligible_users /
# get_incomplete_onboarding_eligible_users computed their 24-hour cutoff with
# `.isoformat()` ('...T...') and compared it against created_at, a TEXT column
# stored in SQLite's `CURRENT_TIMESTAMP` format ('... ...', space separator).
# 'T' (0x54) sorts above ' ' (0x20), so on any same-calendar-date row the
# lexical comparison was satisfied hours early — confirmed in prod: a
# 10:47pm signup got the incomplete-onboarding email at 1:15am (~2.5h later),
# an 11:57pm signup got it 40 minutes later. That's what actually put these
# emails in front of a real person's face in the middle of the night, so on
# top of the cutoff-format fix (database.py), the founder asked for an actual
# time-of-day gate: only send during the 10:00-10:59 LOCAL hour, Monday
# through Friday, in the recipient's OWN timezone (users.timezone — the same
# column and pytz fallback the digest scheduler already uses, not a new one).
#
# A user who becomes eligible outside that window is simply left alone
# (sent_at stays NULL) and is picked up on a later hourly tick once their
# local clock reaches the next matching weekday-10am window. That falls out
# of the existing "only send once, gated on sent_at IS NULL" design as long
# as we never stamp sent_at for a skipped-for-time-of-day user, which is
# exactly what both processors below do.
# ---------------------------------------------------------------------------

RESCUE_EMAIL_SEND_HOUR = 10  # local hour (24h clock) — matches the existing
                              # SUMMER_CAMP_SEND_HOUR pattern and the
                              # founder's "10am/11am on a weekday" ask.


def _rescue_email_time_gate_enabled() -> bool:
    """Kill switch for the Mon-Fri 10am-local send window on the two 24-hour
    rescue emails. Read at call time (Render env flip takes effect on the
    next hourly tick, no redeploy).

    DEFAULT ON. This gate exists to stop a confirmed, actively-harmful bug
    (rescue emails firing at 1:15am / 12:36am local, 2026-08-02) — shipping
    it dark (default off) would mean the fix sits inert while that harm keeps
    happening. Flip to '0'/'false' only as an emergency killswitch if the
    gate itself misbehaves (e.g. a timezone library issue blocks sends
    indefinitely); doing so reverts to sending the moment a user crosses 24
    hours, same as before this change, with no hour-of-day check."""
    from user_config import env_flag
    return env_flag('RESCUE_EMAIL_TIME_GATE_ENABLED', default_on=True)


def _is_good_rescue_email_send_time(timezone_str: str, now_utc: datetime = None) -> bool:
    """True only during the Mon-Fri 10:00-10:59 local hour for the given
    timezone. Falls back to 'America/New_York' for a missing/blank timezone,
    matching the same fallback every other per-user-timezone call site in
    this codebase uses (scheduler.py, digest_sender.py:_v2_now_local).

    Fails CLOSED (returns False) on any error resolving either the given
    timezone or the fallback — an unparseable timezone should never be the
    reason an email goes out at the wrong hour. A user stuck in that state
    simply keeps getting re-checked on the next hourly tick; nothing is lost.

    now_utc is injectable for tests; production callers pass None and get
    the real wall clock.
    """
    import pytz
    if now_utc is None:
        now_utc = datetime.now(pytz.utc)
    elif now_utc.tzinfo is None:
        now_utc = pytz.utc.localize(now_utc)

    tz_name = (timezone_str or '').strip() or 'America/New_York'
    try:
        local_dt = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        try:
            local_dt = now_utc.astimezone(pytz.timezone('America/New_York'))
        except Exception:
            return False

    if local_dt.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    return local_dt.hour == RESCUE_EMAIL_SEND_HOUR


def process_abandoned_billing_emails(db: Database = None, now_utc: datetime = None):
    """Send the abandoned-billing follow-up email.

    Sends once to users who completed onboarding 24+ hours ago, are not
    grandfathered, and never finished Stripe Checkout (no stripe_customer_id).
    Called periodically by the scheduler alongside drip processing.

    Only actually SENDS during the user's own Mon-Fri 10am-local hour (see
    RESCUE_EMAIL_TIME_GATE_ENABLED above); a user eligible outside that
    window is left untouched and picked up on a later hourly tick.

    now_utc is injectable for tests; production callers pass None and get
    the real wall clock.
    """
    # NOTE: this processor is deliberately exempt from the global CRM pause —
    # it counts as an onboarding / service notice rather than lifecycle
    # marketing, and tests/test_crm_email_pause.py pins that exemption by
    # scanning this function's source. The guard below answers a different
    # question: not "should lifecycle mail be flowing" but "is this specific
    # email still TRUE".
    #
    # CARD-FREE TRIAL — the eligibility query is "onboarding complete, 24h old,
    # no stripe_customer_id", which under CARD_FREE_TRIAL_ENABLED describes
    # EVERY new signup rather than someone who bailed at the card. Sending it
    # would tell a customer who is already receiving digests that she is "a
    # card-entry away" from her first one, and demand the card we just told her
    # she did not need. The trial-ending nudge is a different email on a
    # different trigger (trial_ends_at), not this one.
    try:
        from billing import card_free_trial_enabled
        if card_free_trial_enabled():
            print("[AbandonedBilling] CARD_FREE_TRIAL_ENABLED — no-op "
                  "(no-card signups are not abandoned checkouts)")
            return
    except Exception as e:
        # Fail CLOSED here, unlike most flag reads: if we cannot tell whether
        # card-free is on, the safe move is to not send a card-demanding email.
        print(f"[AbandonedBilling] card-free check failed, skipping run: {e}")
        return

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

    gate_on = _rescue_email_time_gate_enabled()

    for user in eligible_users:
        user = _send_user_with_timezone(db, user)
        # trial_card_required experiment: a no_card-arm subject matches the
        # eligibility query by DESIGN (onboarding complete, no Stripe
        # customer) while her trial is actively running — she did not bail
        # at a checkout, she was never shown one. Telling her to "finish
        # signing up" mid-trial is false and demands a card we deliberately
        # did not ask for. Skip WITHOUT stamping sent_at: if the kill
        # switch flips and she is re-walled at the card form, the email
        # becomes true again and can still fire. Fail CLOSED on a read
        # error, same rule as the global card-free guard above — when we
        # cannot tell, don't send a card-demanding email.
        try:
            import complimentary
            if complimentary.is_complimentary(user.get('email')):
                print(f"[AbandonedBilling] Skipped {user['email']}: "
                      "complimentary — no billing mail")
                continue
        except Exception as e:
            print(f"[AbandonedBilling] complimentary check failed for "
                  f"{user['email']}, skipping this run: {e}")
            continue

        try:
            import trial_experiment
            if trial_experiment.user_skips_card(db.get_user(user['id'])):
                print(f"[AbandonedBilling] Skipped {user['email']}: no_card "
                      "arm of trial_card_required — trial running with no "
                      "card by design, not an abandoned checkout")
                continue
        except Exception as e:
            print(f"[AbandonedBilling] arm check failed for {user['email']}, "
                  f"skipping this run: {e}")
            continue

        # NO MAILBOX -> WRONG LETTER (2026-08-17, linzkgeorge / kevin.p.king /
        # kalyanivasan). The eligibility query is "onboarding complete, 24h
        # old, no stripe_customer_id" — but on the email-first signup path the
        # card step comes AFTER Gmail connect, so a customer who bailed at
        # connect matches it too. Telling her she is "one card-entry away" is
        # false (she is one Gmail-connect away, and the connect / reconnect
        # series already owns that ask), and it lands alongside those emails
        # as a conflicting CTA. Skip WITHOUT stamping sent_at: the moment she
        # connects Gmail and is still card-less 24h+ later, this email fires
        # and is finally true. Fail OPEN on a read error — a broken token
        # lookup must not silence the rescue for everyone.
        try:
            if not db.get_user_tokens(user['id']):
                print(f"[AbandonedBilling] Skipped {user['email']}: no Gmail "
                      "connected — card is not her next step (connect-first "
                      "flow owns this user; sends after she connects)")
                # The founder still hears about this stall, correctly
                # labeled — before this, holding the card email also went
                # silent on the alert, so a connect-stall produced neither
                # a wrong alert nor a right one. Once per user via its own
                # column (the card email's flag must stay NULL so it can
                # fire after she connects). Alert failure never blocks the
                # loop.
                try:
                    full = db.get_user(user['id']) or {}
                    if not full.get('connect_stall_alerted_at'):
                        _alert_founder_about_stuck_signup(
                            user, kind='stalled_at_connect', db=db)
                        db.mark_connect_stall_alerted(user['id'])
                except Exception as e:
                    print(f"[AbandonedBilling] connect-stall alert failed "
                          f"for {user['email']}: {e}")
                continue
        except Exception as e:
            print(f"[AbandonedBilling] token check failed for {user['email']}, "
                  f"proceeding with send: {e}")
        # The 10:00-12:00 local daytime floor is a safety boundary for this
        # legacy customer email, even when the older weekday gate is disabled.
        # Leave sent_at untouched so the next daytime tick can deliver it.
        if not _legacy_daytime_window(user, now_utc=now_utc):
            continue
        if gate_on and not _is_good_rescue_email_send_time(user.get('timezone'), now_utc=now_utc):
            # Not a good local hour for this user yet — leave sent_at NULL so
            # they stay eligible and get picked up on a later hourly tick,
            # once their local clock reaches the next Mon-Fri 10am window.
            continue
        customer_send_succeeded = False
        try:
            send_abandoned_billing_email(
                to_email=user['email'],
                user_name=user.get('display_name', '')
            )
            customer_send_succeeded = True
            db.mark_abandoned_billing_email_sent(user['id'])
        except Exception as e:
            print(f"[AbandonedBilling] Failed to send to {user['email']}: {e}")
        # Heads-up to founder so they can personally follow up with the user.
        # Same dedup as the rescue email above (mark_abandoned_billing_email_sent
        # only flips once, and we read the flag inside get_abandoned_billing_
        # eligible_users — so we naturally only fire one founder alert per user).
        # Only reached once the time gate has passed and a send was attempted,
        # so this alert never fires for a user still waiting on their window.
        try:
            _alert_founder_about_stuck_signup(
                user, kind='abandoned_billing', db=db,
                customer_send_succeeded=customer_send_succeeded)
        except Exception as e:
            print(f"[AbandonedBilling] Founder alert failed for {user['email']}: {e}")


def process_reauth_rescue(db: Database = None, now_utc: datetime = None):
    """Hourly RE-AUTH RESCUE sweep (2026-07-06, jsedlis incident). Two phases,
    both fail-open:

    1. BACKFILL DETECT — stamp reauth_required_at on active users ALREADY in the
       dead-token state (no user_tokens row, OR their latest digest_jobs row
       failed with the re-auth error class). One founder alert per newly-paused
       user. This catches users who went dead BEFORE the in-pipeline detector
       shipped (the live incident) within the hour, no direct data poke needed.
    2. RECONNECT EMAIL — send the branded reconnect email once per episode to
       paused users who have not received it yet. Gated on REAUTH_RESCUE_ENABLED
       (the pause + alert in phase 1 are unconditional; only the email is gated).
       When CRM_MONEY_PROTECTION_ENABLED is on, this phase is skipped entirely:
       the approved 3-email sequence (Emails 7–9) is owned by the hourly
       process_money_protection job in web_server, and the legacy one-email
       path must not send alongside it.
    """
    db = db or Database()
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)

    # Phase 1 — backfill detection + one-time founder alert.
    try:
        dead = db.get_users_with_dead_tokens()
    except Exception as e:
        print(f"[ReauthRescue] dead-token query failed: {e}")
        dead = []
    if dead:
        print(f"[ReauthRescue] {len(dead)} dead-token user(s) to pause")
    for u in dead:
        try:
            if db.mark_reauth_required(u['id']):
                try:
                    from founder_notify import queue_gmail_status_alert
                    fresh_user = db.get_user(u['id']) or u
                    queue_gmail_status_alert(
                        db, fresh_user,
                        next_step='Review Admin if the customer needs a personal follow-up.',
                        episode_id=fresh_user.get('reconnect_episode_id') or
                                   fresh_user.get('reauth_required_at'))
                except Exception as _ae:
                    print(f"[ReauthRescue] founder alert failed for "
                          f"{u.get('email')}: {_ae}")
        except Exception as e:
            print(f"[ReauthRescue] stamp failed for {u.get('email')}: {e}")

    # Phase 2 — reconnect email.
    try:
        from lifecycle import money_protection_enabled
    except Exception:
        money_protection_enabled = lambda: False
    if money_protection_enabled():
        # Emails 7–9 are sent by the hourly process_money_protection job in
        # web_server. Calling process_reconnect_sequence here too made the
        # sequence run twice an hour (the idempotency claim + Resend key held,
        # but it was a standing race). Skip the legacy one-email path and let
        # that job own the sending.
        return

    # Phase 2 — reconnect email (flag-gated, once per episode).
    try:
        from email_service import (reauth_rescue_enabled,
                                   reauth_rescue_allows,
                                   send_reauth_reconnect_email)
    except Exception as e:
        print(f"[ReauthRescue] email module import failed: {e}")
        return
    if not reauth_rescue_enabled():
        return
    try:
        eligible = db.get_reauth_email_eligible_users()
    except Exception as e:
        print(f"[ReauthRescue] eligible query failed: {e}")
        return
    if eligible:
        print(f"[ReauthRescue] sending reconnect email to {len(eligible)} user(s)")
    for u in eligible:
        # The candidate may predate a later service stop or omit that marker.
        from lifecycle import _reconnect_service_hold
        if _reconnect_service_hold(db, u):
            continue
        # REAUTH_RESCUE_ACCOUNTS (2026-09-01): when set, only the named
        # accounts get the auto email. Not stamped, so they are still
        # eligible the day the list widens.
        from gmail_renewal_outreach import owns_recovery
        if owns_recovery(db, u):
            continue
        if not reauth_rescue_allows(u.get('email')):
            print(f"[ReauthRescue] {u.get('email')} not in "
                  f"REAUTH_RESCUE_ACCOUNTS; skipped")
            continue
        try:
            from lifecycle import _non_gmail_waitlist_opt_out
            if _non_gmail_waitlist_opt_out(db, u):
                continue
        except Exception as e:
            print(f"[ReauthRescue] provider waitlist check failed for "
                  f"{u.get('email')}: {e}")
            continue
        try:
            from lifecycle import _is_morning_send_hour
            if not _is_morning_send_hour(u.get('timezone'), now_utc):
                continue
        except Exception as e:
            # Fail closed if the customer-local clock cannot be evaluated.
            print(f"[ReauthRescue] send window check failed for {u.get('email')}: {e}")
            continue
        try:
            send_reauth_reconnect_email(u['email'], u.get('display_name') or '')
            db.mark_reauth_email_sent(u['id'])
            try:
                from founder_notify import queue_recovery_alert
                fresh_user = db.get_user(u['id']) or u
                from lifecycle import build_reconnect_email
                first_name = (u.get('display_name') or '').split()
                built = build_reconnect_email(1, first_name[0] if first_name else '',
                                              u['email'])
                queue_recovery_alert(
                    db, fresh_user, recovery_step='Gmail reconnect reminder',
                    subject=built['subject'], result='sent',
                    next_step='Automatic reminders have stopped. Follow up personally if needed.',
                    event_step='legacy_reconnect_1')
            except Exception as _ae:
                print(f"[ReauthRescue] founder recovery receipt failed for {u.get('email')}: {_ae}")
        except Exception as e:
            print(f"[ReauthRescue] send failed for {u.get('email')}: {e}")
            try:
                from founder_notify import queue_recovery_alert
                fresh_user = db.get_user(u['id']) or u
                from lifecycle import build_reconnect_email
                first_name = (u.get('display_name') or '').split()
                built = build_reconnect_email(1, first_name[0] if first_name else '',
                                              u['email'])
                queue_recovery_alert(
                    db, fresh_user, recovery_step='Gmail reconnect reminder',
                    subject=built['subject'], result='failed',
                    next_step='DailyNest will retry this reminder; check Admin if it keeps failing.',
                    event_step='legacy_reconnect_1')
            except Exception as _ae:
                print(f"[ReauthRescue] founder failure receipt failed for {u.get('email')}: {_ae}")


# Local hour (24h) at which the summer camp blast goes out in each user's
# own timezone. The hourly processor fires for a user only when their local
# clock is exactly this hour.
SUMMER_CAMP_SEND_HOUR = 10


def _summer_camp_blast_enabled() -> bool:
    """Arm switch + kill switch for the summer camp blast, read at call time
    (a Render env flip takes effect on the next hourly tick). Off by default
    so the feature deploys dormant and the founder arms it when ready."""
    from user_config import env_flag
    return env_flag('SUMMER_CAMP_BLAST_ENABLED', default_on=False)


def process_summer_camp_blast(db: Database = None, now_utc=None, sender=None):
    """Hourly per-timezone processor for the one-time summer camp blast.

    Sends to each eligible user when their LOCAL clock reaches SUMMER_CAMP_SEND_HOUR
    (10am), then marks them so no later tick double-sends. The result is a send
    that trickles out timezone by timezone over the day. Gated on
    SUMMER_CAMP_BLAST_ENABLED.

    now_utc / sender are injectable for tests; production defaults hit the wall
    clock and the real Resend send.
    """
    # CRM PAUSE — a seasonal marketing blast is squarely inside the paused set.
    if crm_emails_paused():
        return {'sent': 0, 'skipped_disabled': True, 'skipped_crm_paused': True}

    if not _summer_camp_blast_enabled():
        return {'sent': 0, 'skipped_disabled': True}

    import pytz
    db = db or Database()
    if now_utc is None:
        now_utc = datetime.now(pytz.utc)
    if sender is None:
        from email_service import send_summer_camp_email
        sender = send_summer_camp_email

    try:
        candidates = db.get_summer_camp_blast_candidates()
    except Exception as e:
        print(f"[SummerCampBlast] Error querying candidates: {e}")
        return {'sent': 0, 'error': str(e)}

    sent = 0
    for user in candidates:
        tz_name = user.get('timezone') or 'America/New_York'
        try:
            local_hour = now_utc.astimezone(pytz.timezone(tz_name)).hour
        except Exception as e:
            print(f"[SummerCampBlast] bad tz {tz_name!r} for {user.get('email')}: {e}")
            continue
        if local_hour != SUMMER_CAMP_SEND_HOUR:
            continue
        try:
            sender(user)
        except Exception as e:
            # Do NOT mark sent — leave the user eligible so a later tick retries.
            print(f"[SummerCampBlast] send failed for {user.get('email')}: {e}")
            continue
        try:
            db.mark_summer_camp_email_sent(user['id'])
            sent += 1
        except Exception as e:
            print(f"[SummerCampBlast] mark failed for {user.get('email')}: {e}")
    if sent:
        print(f"[SummerCampBlast] sent {sent} this tick")
    return {'sent': sent}


def process_incomplete_onboarding_emails(db: Database = None, now_utc: datetime = None):
    """Send the incomplete-onboarding follow-up email.

    Sends once to users who Google-signed-in 24+ hours ago but never
    submitted /onboard/schedule (so onboarding_complete = 0). These users
    never picked a digest time and never reached Stripe Checkout, so the
    abandoned-billing follow-up doesn't catch them. Called periodically
    by the scheduler alongside drip processing.

    Only actually sends during the user's own 10am-noon local window. When
    RESCUE_EMAIL_TIME_GATE_ENABLED is on, the older weekday-10am rule still
    applies as an additional restriction. A user eligible outside the active
    window is left untouched and picked up on a later hourly tick.

    now_utc is injectable for tests; production callers pass None and get
    the real wall clock.
    """
    try:
        from lifecycle import onboarding_lifecycle_enabled
        if onboarding_lifecycle_enabled():
            print("[IncompleteOnboarding] CRM_ONBOARDING_LIFECYCLE_ENABLED — "
                  "Email 12 owns this path; old 24h rescue is skipped")
            return
    except Exception:
        pass
    db = db or Database()

    try:
        eligible_users = db.get_incomplete_onboarding_eligible_users()
    except Exception as e:
        print(f"[IncompleteOnboarding] Error querying eligible users: {e}")
        return

    if not eligible_users:
        return

    print(f"[IncompleteOnboarding] Found {len(eligible_users)} eligible user(s)")

    from email_service import send_incomplete_onboarding_email
    from lifecycle import _is_morning_send_hour

    for user in eligible_users:
        user = _send_user_with_timezone(db, user)
        try:
            in_window = _is_morning_send_hour(user.get('timezone'), now_utc)
        except Exception as e:
            print(f"[IncompleteOnboarding] send window check failed for {user.get('email')}: {e}")
            in_window = False
        if not in_window:
            # Not a good local hour for this user yet — leave sent_at NULL so
            # they stay eligible and get picked up on a later hourly tick,
            # once their local clock reaches the next eligible 10am-noon
            # window (and the legacy weekday rule, when enabled).
            continue
        # Preserve the legacy weekday-10am gate when enabled, while the
        # shared 10:00–11:59 local guard remains mandatory.
        if (_rescue_email_time_gate_enabled()
                and not _is_good_rescue_email_send_time(
                    user.get('timezone'), now_utc=now_utc)):
            continue
        customer_send_succeeded = False
        try:
            send_incomplete_onboarding_email(
                to_email=user['email'],
                user_name=user.get('display_name', '')
            )
            customer_send_succeeded = True
            db.mark_incomplete_onboarding_email_sent(user['id'])
        except Exception as e:
            print(f"[IncompleteOnboarding] Failed to send to {user['email']}: {e}")
        # Only reached once the time gate has passed and a send was
        # attempted — see the matching comment in
        # process_abandoned_billing_emails for why this must not fire while
        # a user is still waiting on their window.
        try:
            _alert_founder_about_stuck_signup(
                user, kind='incomplete_onboarding', db=db,
                customer_send_succeeded=customer_send_succeeded)
        except Exception as e:
            print(f"[IncompleteOnboarding] Founder alert failed for {user['email']}: {e}")


# ---------------------------------------------------------------------------
# TRIAL-ENDING NOTICE (2026-07-31)
#
# Founder: "let the user get 30 days (so the mailbox gets better) then send an
# email leading up to the 30 days, saying the free trial is about to end."
#
# This is the email that lands BEFORE the entitlement gate
# (ENTITLEMENT_ENFORCEMENT_ENABLED) stops the digest, so a customer's first
# signal is a heads-up rather than the product going quiet.
#
# Timing is driven off users.trial_ends_at, never signup + 30, because trial
# length is a cohort question (billing.trial_days_for_cohort) and a deletion
# hold can push a trial out by a year (deletion_flow). The stored clock is the
# only thing that knows when her digests actually stop.
#
# VARIANT SELECTION IS THE WHOLE RISK. A customer with a card on file will be
# charged automatically; telling her to "enter a credit card to continue"
# would be false and would read as a scam or a billing error. She gets a
# courtesy notice with the real date and the real amount instead. Card state
# is re-read at SEND time, not at queue time, so a card added between the
# 4-day notice and the 1-day nudge cancels the nudge.
#
# Gated on TRIAL_ENDING_EMAIL_ENABLED (default OFF) and, like every other
# lifecycle email, on the global CRM pause.
# ---------------------------------------------------------------------------

def _trial_ending_charge_label(subscription_id: str):
    """The real amount a card-on-file customer is about to be charged, e.g.
    '$9.99 a month, billed annually as one payment of $119'. Returns None when we
    should NOT send her the courtesy notice at all.

    PRICING FRAME (founder rule 2026-07-31): everywhere else on the product the
    annual total does not appear at all, because '$119' reads as expensive to a
    parent deciding in thirty seconds. This is the one exception, and it is not
    a loophole: this email tells her what is about to hit her statement, and a
    notice about a real charge that hides the real number is the kind of small
    dishonesty that produces card disputes. So both are stated, monthly first.
    The monthly figure is DERIVED from the amount Stripe reports, never
    hardcoded, so a customer on a different price is framed against her own.

    Read off her actual Stripe subscription rather than a constant, because a
    wrong number in a you-will-be-charged email is worse than no email. Every
    uncertain case returns None (= skip, retry next pass) rather than a guess:

      - subscription not in a state that will produce a charge (cancelled,
        unpaid, already set to cancel at period end)
      - a discount is attached (several paired customers sit on a free promo
        coupon; the invoice will not be the list price)
      - a non-USD currency, an unreadable price, or any Stripe error
    """
    if not subscription_id:
        return None
    try:
        import stripe
        sub = stripe.Subscription.retrieve(subscription_id)
    except Exception as e:
        print(f"[TrialEnding] Stripe read failed for {subscription_id}: {e}")
        return None
    try:
        status = getattr(sub, 'status', None) or sub.get('status')
        if status not in ('trialing', 'active'):
            print(f"[TrialEnding] subscription {subscription_id} status="
                  f"{status}, no charge notice")
            return None
        if sub.get('cancel_at_period_end'):
            print(f"[TrialEnding] subscription {subscription_id} already set "
                  f"to cancel, no charge notice")
            return None
        if sub.get('discount') or sub.get('discounts'):
            print(f"[TrialEnding] subscription {subscription_id} carries a "
                  f"discount, cannot state an amount")
            return None
        item = (sub.get('items') or {}).get('data') or []
        price = item[0].get('price') if item else None
        if not price:
            return None
        amount = price.get('unit_amount')
        currency = (price.get('currency') or '').lower()
        interval = ((price.get('recurring') or {}).get('interval') or '').lower()
        if amount is None or currency != 'usd' or interval not in ('year', 'month'):
            print(f"[TrialEnding] unusable price on {subscription_id} "
                  f"(amount={amount} currency={currency} interval={interval})")
            return None

        def _money(d):
            return f"${int(d)}" if d == int(d) else f"${d:.2f}"

        dollars = amount / 100
        money = _money(dollars)
        if interval == 'year':
            # Lead with the monthly frame, then name the payment that actually
            # lands. Rounded to cents; the exact total sits right beside it, so
            # nothing here can mislead about what gets charged.
            # The regular annual plan is marketed as $9.99/month ($119 a
            # year); 119 / 12 is 9.92, so name the price the page names.
            monthly = '$9.99' if amount == 11900 else _money(round(dollars / 12, 2))
            return (f"{monthly} a month, billed "
                    f"annually as one payment of {money}")
        return f"{money} for the month"
    except Exception as e:
        print(f"[TrialEnding] could not read price for {subscription_id}: {e}")
        return None


def _trial_ending_variant(user: dict, final: bool):
    """Pick the variant for this user AS OF NOW, or None to skip.

    'no_card'  — no Stripe subscription. She bailed at (or never saw) the card
                 screen and is the case the founder asked for.
    'card_on_file' — has a subscription, so Stripe will charge her when the
                 trial converts. Courtesy notice, never the card ask.
    None       — skip. Covers three cases, all deliberate:
                 * final nudge + card on file: she took the action between the
                   two sends, so the nudge would nag about something handled.
                 * a stripe_customer_id with no subscription: genuinely
                   ambiguous (a card may exist with nothing to charge). Neither
                   variant is provably true, so we say nothing.
                 * she asked us to stop her digests: no sales ask. A card-on-
                   file customer still gets the billing notice, because she is
                   about to be charged and silence there is worse.
    """
    sub_id = (user.get('stripe_subscription_id') or '').strip()
    cust_id = (user.get('stripe_customer_id') or '').strip()

    if sub_id:
        if final:
            return None
        return 'card_on_file'
    if cust_id:
        return None
    if user.get('digests_stopped_at'):
        return None
    return 'no_card_final' if final else 'no_card'


def _send_one_trial_ending(user_row: dict, db: Database, final: bool,
                           now: datetime = None, sender=None) -> str:
    """Send (or deliberately skip) one trial-ending notice. Returns a short
    outcome string for the run summary. Never raises."""
    from email_service import send_trial_ending_email, trial_end_label

    now = now or datetime.now()
    sender = sender or send_trial_ending_email

    # Re-read the row so every decision below reflects the customer's state
    # NOW, not when the batch was queried.
    user = db.get_user(user_row['id']) or user_row
    user = _send_user_with_timezone(db, user)

    if not user.get('is_active'):
        return 'skip_inactive'
    if user.get('grandfathered'):
        # Belt and braces: the query already excludes them. Grandfathered
        # accounts are free forever and must never be told a trial is ending.
        return 'skip_grandfathered'

    ends = db._parse_naive_dt(user.get('trial_ends_at'))
    if ends is None or ends <= now:
        return 'skip_trial_over'

    variant = _trial_ending_variant(user, final)
    if variant is None:
        return 'skip_variant_none'

    # Trial notices are legacy customer mail too.  Keep the row eligible when
    # the user's local clock is outside the daytime floor, so a retry can send
    # during the next permitted window without a false sent stamp.
    import pytz
    if now is None:
        _now_utc = datetime.now(pytz.utc)
    elif now.tzinfo is None:
        # The trial eligibility API historically uses a naive server-local
        # clock.  Render runs in Eastern time, so interpret that value in the
        # same zone before applying the customer-local gate.
        _now_utc = pytz.timezone('America/New_York').localize(now).astimezone(
            pytz.utc)
    else:
        _now_utc = now.astimezone(pytz.utc)
    if not _legacy_daytime_window(user, now_utc=_now_utc):
        return 'deferred_time_window'

    charge_label = None
    if variant == 'card_on_file':
        charge_label = _trial_ending_charge_label(
            user.get('stripe_subscription_id'))
        if not charge_label:
            # We could not state the amount truthfully. Do not stamp: the next
            # pass retries, and if it never resolves she simply gets no email.
            return 'skip_no_charge_label'

    try:
        sender(
            to_email=user['email'],
            user_name=user.get('display_name', ''),
            variant=variant,
            trial_end_label_str=trial_end_label(ends, user.get('timezone')),
            charge_label=charge_label,
        )
    except Exception as e:
        print(f"[TrialEnding] send failed for {user.get('email')}: {e}")
        return 'send_failed'

    try:
        # card_on_file stamps its OWN column (2026-08-07). Its copy says
        # "your digest keeps arriving exactly as it has been", which is the
        # OPPOSITE of a warning, and the two warning columns are now read as
        # evidence by the entitlement interlock. Sharing a column let a
        # customer promised continuity, whose subscription later failed, read
        # as properly-warned and get cut off silently.
        db.mark_trial_ending_email_sent(
            user['id'], final=final, courtesy=(variant == 'card_on_file'))
    except Exception as e:
        print(f"[TrialEnding] mark failed for {user.get('email')}: {e}")
    return f'sent_{variant}'


def process_trial_ending_emails(db: Database = None, now: datetime = None,
                                sender=None) -> dict:
    """Hourly sweep: the 4-days-out notice, then the 1-day-out nudge.

    Returns a counter dict of outcomes (also useful in tests). Fully no-ops
    when the CRM pause is on or TRIAL_ENDING_EMAIL_ENABLED is unset — unless
    CRM_MONEY_PROTECTION_ENABLED is on, in which case Emails 14/15 send
    (billing still matters during the CRM pause and during a Gmail disconnect).
    """
    from email_service import trial_ending_email_enabled

    try:
        from lifecycle import (money_protection_enabled,
                               process_trial_conversion_emails)
    except Exception as e:
        print(f"[TrialEnding] lifecycle import failed: {e}")
        money_protection_enabled = lambda: False
        process_trial_conversion_emails = None
    if money_protection_enabled():
        if process_trial_conversion_emails is None:
            return {'error': 'lifecycle_import_failed'}
        db = db or Database()
        try:
            return process_trial_conversion_emails(
                db, now=now or datetime.now(), sender=sender)
        except Exception as e:
            print(f"[TrialEnding] money-protection send failed: {e}")
            return {'error': str(e)}

    # CRM PAUSE — no exemption on the LEGACY path. A trial-ending email is
    # lifecycle mail, and while the whole sequence is paused this one stays
    # paused with it. The money-protection path above is the exemption.
    if crm_emails_paused():
        return {'skipped_crm_paused': True}
    if not trial_ending_email_enabled():
        return {'skipped_disabled': True}

    db = db or Database()
    now = now or datetime.now()
    counts = {}

    def _tally(outcome):
        counts[outcome] = counts.get(outcome, 0) + 1

    try:
        first_batch = db.get_trial_ending_eligible_users(now=now)
    except Exception as e:
        print(f"[TrialEnding] 4-day query failed: {e}")
        first_batch = []
    for user in first_batch:
        _tally(_send_one_trial_ending(user, db, final=False, now=now,
                                      sender=sender))

    try:
        final_batch = db.get_trial_ending_final_eligible_users(now=now)
    except Exception as e:
        print(f"[TrialEnding] 1-day query failed: {e}")
        final_batch = []
    for user in final_batch:
        _tally(_send_one_trial_ending(user, db, final=True, now=now,
                                      sender=sender))

    if counts:
        print(f"[TrialEnding] {counts}")
    return counts


def _alert_founder_about_stuck_signup(user: dict, kind: str, db=None,
                                      sender=None,
                                      customer_send_succeeded=True) -> None:
    """Send a one-time admin alert when a customer's signup has stalled.

    kind = 'abandoned_billing', 'incomplete_onboarding', or
    'stalled_at_connect' (2026-08-17: onboarding done, no Gmail connected —
    the stall the billing alert used to mislabel).

    Mirrors the rescue email's once-per-user semantics. The first two kinds
    ride the rescue email's own already-sent flag; stalled_at_connect has no
    customer send at its trigger point, so it dedups on its own column
    (users.connect_stall_alerted_at, stamped by the caller).
    """
    if kind == 'stalled_at_connect':
        try:
            from founder_notify import queue_gmail_status_alert
            alert_db = db or Database()
            full = (alert_db.get_user(user.get('id')) or user)
            outcome = queue_gmail_status_alert(
                alert_db, full,
                next_step='Review Admin if the customer needs a personal follow-up.',
                episode_id='pending_signup')
            if outcome not in ('queued', 'sent', 'suppressed'):
                raise RuntimeError(
                    f'founder alert was not durably accepted: {outcome}')
        except Exception as e:
            print(f"[FounderAlert] durable Gmail setup alert failed: {e}")
            raise
        return
    import os as _os
    admin_email = _os.environ.get('NOTIFY_EMAIL', 'alixgrosbard@gmail.com')

    try:
        import complimentary
        if complimentary.is_complimentary((user or {}).get('email')):
            print(f"[FounderAlert] skipped complimentary {user.get('email')}")
            return
    except Exception:                                  # noqa: BLE001
        pass

    if kind == 'abandoned_billing':
        subject = f"DailyNest: {user.get('email')} stalled while finishing payment"
        body_intro = (
            "The payment reminder was sent automatically. Want to follow up "
            "personally?" if customer_send_succeeded else
            "The payment reminder could not be sent. The customer may need a "
            "personal follow-up."
        )
    elif kind == 'stalled_at_connect':
        subject = f"DailyNest: {user.get('email')} stalled at Gmail connect"
        body_intro = (
            "A signup saved their kids and schedule but never connected "
            "Gmail, so there is nothing to scan and no digest yet. The "
            "connect reminders are going out automatically. The payment "
            "reminder stays paused until Gmail is connected. Want to follow "
            "up personally?"
        )
    else:
        subject = f"DailyNest: {user.get('email')} stalled while finishing setup"
        body_intro = (
            "The setup reminder was sent automatically. Want to nudge them?"
            if customer_send_succeeded else
            "The setup reminder could not be sent. The customer may need a "
            "personal nudge."
        )

    name = str(user.get('display_name') or user.get('email') or '(unknown)')
    email = str(user.get('email') or '(unknown)')
    signed_up = str(user.get('created_at') or '(unknown)')
    safe_name = _html.escape(name)
    safe_email = _html.escape(email)
    safe_signed_up = _html.escape(signed_up)
    safe_intro = _html.escape(body_intro)
    text = f"""{body_intro}

Customer: {name}
Email:    {email}
Signed up: {signed_up}

Work record: https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4

DailyNest watchdog
"""
    html = (
        f"<p>{safe_intro}</p>"
        f"<p><strong>Customer:</strong> {safe_name}<br>"
        f"<strong>Email:</strong> {safe_email}<br>"
        f"<strong>Signed up:</strong> {safe_signed_up}</p>"
        f"<p><a href=\"https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4\">Open work record</a></p>"
        f"<p style=\"color:#7C7C8A;font-size:12px\">DailyNest watchdog</p>"
    )
    try:
        from founder_ops import send_founder_alert
        alert_db = db or Database()
        outcome = send_founder_alert(
            subject, text, recipient=admin_email, db=alert_db,
            html_body=html, kind='legacy_signup',
            incident_key='legacy-signup:{}:{}'.format(
                kind, user.get('id') or user.get('email') or 'unknown'),
            sender=sender)
        if (not isinstance(outcome, dict) or not outcome.get('durable')
                or outcome.get('status') == 'failed'):
            raise RuntimeError(
                'founder alert was not durably accepted: {}'.format(outcome))
        print(f"[FounderAlert] queued alert for {user.get('email')} ({kind}): {outcome}")
    except Exception as e:
        print(f"[FounderAlert] durable send failed: {e}")
        raise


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
