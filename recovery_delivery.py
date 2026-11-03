"""Read-only reconciliation for customer recovery email delivery.

The lifecycle ledger records the provider message id at send time. This
module joins that id to the exact persisted recipient in ``email_events``.
It never finds a message by subject, user id, or a nearby send, and it never
retries a customer send.
"""

from datetime import datetime, timezone
import hashlib
import json

import db_portable


RECOVERY_CAMPAIGNS = frozenset({'reconnect', 'signup'})
DELIVERED_EVENT = 'email.delivered'
FAILURE_EVENTS = {
    'email.bounced': 'bounced',
    'email.suppressed': 'suppressed',
    'email.failed': 'failed',
    'email.delivery_failed': 'failed',
}
MAX_RECONCILIATION_ROWS = 500


def provider_message_id(result):
    """Return a provider id only when the send response actually contains one."""
    def _string_id(value):
        return value.strip() or None if isinstance(value, str) else None

    if isinstance(result, dict):
        value = _string_id(result.get('id'))
        if value:
            return value
        nested = result.get('data')
        if isinstance(nested, dict):
            value = _string_id(nested.get('id'))
            if value:
                return value
        return None
    return _string_id(getattr(result, 'id', None))


def send_result_status(result):
    """Recognize structured provider suppression before accepting a response."""
    values = []
    if isinstance(result, dict):
        values.extend((result.get('last_event'), result.get('status')))
        data = result.get('data')
        if isinstance(data, dict):
            values.extend((data.get('last_event'), data.get('status')))
    else:
        values.extend((getattr(result, 'last_event', None),
                       getattr(result, 'status', None)))
    if any(str(value or '').strip().lower() == 'suppressed' for value in values):
        return 'suppressed'
    return None


def send_exception_status(exc, *, ambiguous_unknown=True):
    """Classify a provider exception without guessing from ordinary failures."""
    name = type(exc).__name__.lower()
    message = str(exc or '').lower()
    if 'duplicateblocked' in name or 'invalid_idempotent_request' in message:
        return 'unknown'
    # A timeout or broken connection can happen after the provider accepted
    # the message. Keep the customer row closed so a later retry cannot send
    # twice after the provider's idempotency window has passed.
    if isinstance(exc, (TimeoutError, ConnectionError)) or any(
            marker in name or marker in message
            for marker in ('timeout', 'timed out', 'connection reset',
                           'connection aborted', 'transport')):
        return 'unknown'
    response = getattr(exc, 'response', None)
    structured = None
    if response is not None:
        try:
            structured = response.json()
        except Exception:
            structured = None
    if isinstance(structured, dict):
        name_value = str(structured.get('name') or structured.get('status') or '').lower()
        if name_value in ('suppressed', 'email_suppressed'):
            return 'suppressed'
        status_code = getattr(response, 'status_code', None)
        if status_code is not None and int(status_code) in (400, 401, 403, 404, 422):
            return 'failed'
    return 'unknown' if ambiguous_unknown else 'failed'


def persist_send_status(db, *, user_id, campaign, step, episode_id,
                        send_status, provider_message_id=None,
                        expected_created_at=None):
    """Persist a send outcome and return the database readback result."""
    return bool(db.update_lifecycle_send_status(
        user_id, campaign, step, episode_id, send_status,
        provider_message_id, expected_created_at=expected_created_at))


def _parse_time(value):
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except Exception:
            return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _rows(db, sql, params=()):
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _payload(row):
    try:
        value = json.loads(row.get('eligibility') or '{}')
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def expected_recipient(db, row):
    """Return only the recipient frozen when this send was created."""
    payload = _payload(row)
    if row.get('campaign') in {
            'founder_account_alert', 'founder_ops', 'founder_business_report'}:
        # Founder ops and business reports use the public ``recipient`` key;
        # account alerts use the older private key. Both are frozen envelope
        # data and neither may fall back to a current environment address.
        if row.get('campaign') in {'founder_ops', 'founder_business_report'}:
            return str(payload.get('recipient') or '').strip().lower() or None
        return str(payload.get('_recipient') or '').strip().lower() or None
    # New lifecycle sends freeze the recipient in eligibility. Historical
    # rows lack that binding and must remain unverified after an address
    # change rather than being matched to the user's current email.
    return str(payload.get('recipient_email') or '').strip().lower() or None


def _event_time(event):
    return (_parse_time(event.get('occurred_at')) or
            _parse_time(event.get('received_at')) or
            datetime.min)


def reconcile_row(db, row):
    """Return delivery evidence for one sent lifecycle row.

    ``opened`` never counts as delivery. A delivered event followed by a
    later terminal failure reports that later failure, so delayed bounces are
    visible to the founder.
    """
    message_id = str(row.get('provider_message_id') or '').strip() or None
    recipient = expected_recipient(db, row)
    base = {
        'status': 'unknown',
        'provider_message_id': message_id,
        'recipient_email': recipient,
        'event_type': None,
        'event_id': None,
        'occurred_at': None,
    }
    if not message_id or not recipient:
        return base
    events = _rows(
        db,
        """SELECT resend_event_id, event_type, recipient_email,
                  occurred_at, received_at
           FROM email_events
           WHERE resend_message_id = ?
             AND lower(trim(coalesce(recipient_email, ''))) = ?""",
        (message_id, recipient),
    )
    recognized = []
    for event in events:
        event_type = str(event.get('event_type') or '').strip().lower()
        if event_type == DELIVERED_EVENT or event_type in FAILURE_EVENTS:
            recognized.append(event)
    if not recognized:
        return base
    event = max(recognized, key=_event_time)
    event_type = str(event.get('event_type') or '').lower()
    status = FAILURE_EVENTS.get(event_type, 'delivered')
    return {
        **base,
        'status': status,
        'event_type': event_type,
        'event_id': event.get('resend_event_id'),
        'occurred_at': event.get('occurred_at') or event.get('received_at'),
    }


def _failure_key(row, evidence):
    raw = '|'.join(str(value or '') for value in (
        row.get('id'),
        row.get('provider_message_id'), evidence.get('recipient_email'),
        evidence.get('status')))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]


def reconcile_customer_deliveries(db, queue_failure=True):
    """Reconcile sent recovery rows and queue at most one founder failure notice.

    This function is read-only with respect to customer rows. The only write
    it may perform is a founder account-alert queue row for a confirmed
    provider terminal failure.
    """
    # Recovery rows are retained for a bounded period so a missing webhook or
    # provider receipt remains visible without repeatedly scanning history.
    rows = _rows(
        db,
        """SELECT id, user_id, campaign, step, trigger, template_version,
                  eligibility, send_status, provider_message_id,
                  episode_id, created_at
           FROM lifecycle_sends
           WHERE campaign IN ('reconnect', 'signup')
             AND send_status IN ('sent', 'unknown', 'suppressed')
             AND created_at >= ?
           ORDER BY CASE WHEN send_status IN ('unknown', 'suppressed')
                         THEN 0 ELSE 1 END,
                    created_at DESC
           LIMIT ?""",
        (db_portable.utc_stamp(days=90), MAX_RECONCILIATION_ROWS + 1),
    )
    truncated = len(rows) > MAX_RECONCILIATION_ROWS
    rows = rows[:MAX_RECONCILIATION_ROWS]
    results = []
    for row in rows:
        evidence = reconcile_row(db, row)
        # A provider terminal event is actionable. A send which returned no
        # receipt or was suppressed is also actionable when its recipient was
        # frozen, but an old row without that binding stays unverified.
        row_status = str(row.get('send_status') or '').lower()
        actionable = evidence['status'] in FAILURE_EVENTS.values()
        if (evidence['status'] == 'unknown' and
                row_status in ('unknown', 'suppressed') and
                expected_recipient(db, row)):
            evidence = {**evidence, 'status': row_status}
            actionable = True
        if queue_failure and actionable:
            try:
                from founder_notify import queue_delivery_failure_alert
                queue_delivery_failure_alert(db, row, evidence,
                                             event_key=_failure_key(row, evidence))
            except Exception as exc:
                evidence = {**evidence, 'queue_error': str(exc)}
        results.append({**row, 'delivery': evidence,
                        'reconciliation_partial': truncated})
    return results
