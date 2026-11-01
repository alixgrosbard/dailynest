"""Shared current-reader evidence for Gmail service protection.

Billing entitlement remains authoritative when enforced. When ordinary
briefings continue with enforcement off, protect their current readers too.
The delivery window is the existing renewal sender's 30-day window.
"""
from datetime import datetime, timedelta, timezone

from entitlement import enforcement_enabled

RECENT_BRIEFING_DAYS = 30


def current_reader_candidate(user):
    return bool(user and not enforcement_enabled() and user.get('is_active')
                and user.get('onboarding_complete') and user.get('email')
                and user.get('google_id') and not str(user['google_id']).startswith('pending:')
                and not user.get('digests_stopped_at'))
    # A marketing opt-out (email_unsubscribed_at) no longer disqualifies a
    # reader: the access warning is a service notice (Alix 2026-11-01).


# Values written by digest_sender's ordinary framing path. Hand-written,
# external, preview and shadow history are not evidence of scheduled service.
ORDINARY_DIGEST_STATES = frozenset((
    'legacy', 'today_populated', 'today_empty_with_tomorrow',
    'today_empty_no_tomorrow', 'tomorrow_populated',
    'tomorrow_populated_with_later_tonight', 'tomorrow_empty'))


def _stamp(value):
    stamp = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp


def confirmed_ordinary_delivery(delivery, *, now=None):
    """A matched event must also describe a real, nonfuture ordinary send."""
    if not delivery:
        return False
    state = delivery.get('digest_state')
    if state is not None and str(state).strip().lower() not in ORDINARY_DIGEST_STATES:
        return False
    try:
        observed = now or datetime.now(timezone.utc)
        observed = observed.replace(tzinfo=timezone.utc) if observed.tzinfo is None else observed
        sent, delivered = _stamp(delivery.get('sent_at')), _stamp(delivery.get('delivered_at'))
        return sent <= observed and delivered <= observed
    except (ValueError, TypeError, OverflowError):
        return False


def recent_delivered_reader(user, delivery, *, suppressed=False, now=None):
    if suppressed or not current_reader_candidate(user) or not confirmed_ordinary_delivery(delivery, now=now):
        return False
    observed = now or datetime.now(timezone.utc)
    observed = observed.replace(tzinfo=timezone.utc) if observed.tzinfo is None else observed
    window = timedelta(days=RECENT_BRIEFING_DAYS)
    return observed - _stamp(delivery['sent_at']) <= window and observed - _stamp(delivery['delivered_at']) <= window


def read_current_reader_service(db, user):
    """Strict matched metadata reads; errors hold outreach on both backends.

    Validate before choosing a receipt so newer preview/bad-clock rows cannot
    mask an older real delivery. No bodies, token values or fail-open readers.
    """
    if not current_reader_candidate(user):
        return False
    placeholder = '%s' if getattr(db, 'dsn', None) else '?'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""SELECT
            EXISTS (SELECT 1 FROM email_suppressions WHERE email={placeholder}),
            h.sent_at,h.digest_state,e.occurred_at
            FROM digest_history h JOIN users owner ON owner.id=h.user_id
            JOIN email_events e ON e.resend_message_id=h.resend_message_id
             WHERE h.user_id={placeholder} AND h.resend_message_id IS NOT NULL
               AND e.event_type='email.delivered'
               AND (e.user_id IS NULL OR e.user_id=h.user_id)
               AND (LOWER(TRIM(e.recipient_email))=LOWER(TRIM(owner.email))
                    OR (NULLIF(TRIM(e.recipient_email),'') IS NULL AND e.user_id=h.user_id))
               AND (e.digest_history_id IS NULL OR
                    CAST(e.digest_history_id AS TEXT)=CAST(h.id AS TEXT))""",
                       (user['email'].strip().lower(), user['id']))
        rows = cursor.fetchall()
    return any(recent_delivered_reader(user, {'sent_at': r[1], 'digest_state': r[2],
               'delivered_at': r[3]}, suppressed=bool(r[0])) for r in rows)
