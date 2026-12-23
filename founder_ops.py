"""Durable, founder-only operations alert outbox.

The existing ``lifecycle_sends`` ledger is the only durable send ledger
available to this worktree.  Founder alerts use it with a fixed synthetic
owner, while the complete envelope is frozen in ``eligibility``.  The
customer lifecycle senders never consume these rows.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
import os
import uuid
import time
from zoneinfo import ZoneInfo


CAMPAIGN = 'founder_ops'
FOUNDER_USER_ID = 'founder'
RUBRIC_VERSION = 'founder-ops-1'
CLAIM_STALE_SECONDS = 15 * 60
PROVIDER_IDEMPOTENCY_HOURS = 24
PROVIDER_RETRY_SAFETY_MARGIN_SECONDS = 15 * 60
RETRY_MAX_ROWS = 100
RETRY_BUDGET_SECONDS = 30
DEFAULT_RECIPIENT = 'alixgrosbard@gmail.com'


def _utc_naive(value=None):
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _stamp(value):
    return _utc_naive(value).isoformat(timespec='microseconds')


def _parse_stamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return _utc_naive(parsed)
    except Exception:
        return None


def _recipient(value=None):
    if value is not None:
        return str(value).strip()
    return (os.environ.get('ADMIN_ALERT_EMAIL') or
            os.environ.get('NOTIFY_EMAIL') or DEFAULT_RECIPIENT).strip()


def _from_email():
    try:
        from email_service import FROM_EMAIL
        return (os.environ.get('FROM_EMAIL') or FROM_EMAIL).strip()
    except Exception:
        return (os.environ.get('FROM_EMAIL') or 'digest@dailynest.io').strip()


def _from_name():
    try:
        from email_service import FROM_NAME
        return (os.environ.get('FROM_NAME') or FROM_NAME).strip()
    except Exception:
        return (os.environ.get('FROM_NAME') or 'DailyNest').strip()


def _reply_to():
    return (os.environ.get('FOUNDER_REPLY_TO') or
            os.environ.get('REPLY_TO_EMAIL') or 'hi@dailynest.io').strip()


def _plain_html(body):
    escaped = html.escape(str(body or ''))
    return ('<!doctype html><html><body>' +
            escaped.replace('\n', '<br>\n') + '</body></html>')


def _key(kind, incident_key, subject, body, recipient, now=None):
    explicit = str(incident_key or '').strip()
    if explicit:
        return explicit
    day = _utc_naive(now).replace(
        tzinfo=timezone.utc).astimezone(ZoneInfo('America/New_York')).date().isoformat()
    material = '\x1f'.join((str(kind or 'incident'), day, str(subject or ''),
                            str(body or ''), str(recipient or '')))
    return 'auto:' + hashlib.sha256(material.encode('utf-8')).hexdigest()


def _row(db, incident_key, kind):
    return db.get_lifecycle_send(FOUNDER_USER_ID, CAMPAIGN, kind,
                                 incident_key or '')


def get_founder_alert(db, incident_key, *, kind='incident'):
    """Read one immutable founder outbox row without sending anything."""
    return _row(db, str(incident_key or '').strip(), kind)


def read_founder_alert(db, incident_key, *, kind='incident'):
    """Read one outbox row for a caller that must tell "no such row" from
    "the ledger could not be read".

    ``get_founder_alert`` returns None for both, because the ledger read it
    uses swallows its errors. This one raises when the read itself fails and
    returns None only when the read worked and found nothing. It claims
    nothing, sends nothing and changes nothing.
    """
    key = str(incident_key or '').strip()
    with db._connection() as conn:
        cursor = conn.execute(
            "SELECT send_status, eligibility, provider_message_id, created_at "
            "FROM lifecycle_sends WHERE user_id = ? AND campaign = ? "
            "AND step = ? AND episode_id = ?",
            (FOUNDER_USER_ID, CAMPAIGN, kind, key))
        row = cursor.fetchone()
    if row is None:
        return None
    return {'send_status': row[0], 'eligibility': row[1],
            'provider_message_id': row[2], 'created_at': row[3],
            'step': kind, 'episode_id': key}


def _payload(row):
    try:
        value = json.loads(row.get('eligibility') or '{}')
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _result(status, key, *, row=None, error=None, deduplicated=False):
    out = {
        'status': status,
        'incident_key': key,
        'durable': bool(row),
        'deduplicated': bool(deduplicated),
    }
    if row and row.get('provider_message_id'):
        out['provider_message_id'] = row['provider_message_id']
    if error:
        out['error'] = str(error)[:500]
    return out


def _default_sender(**kwargs):
    """Use the existing provider adapter while passing frozen envelope data.

    The exact queued from/reply-to values are passed through to the provider
    adapter rather than rebuilt from the current process environment.
    """
    from email_service import send_email
    values = dict(kwargs)
    # The founder queue has a bounded worker budget.  Keep transient provider
    # backoff finite for this lane without changing customer-send defaults.
    values.setdefault('retry_max_wait_seconds', 10.0)
    return send_email(**values)


def _claim(db, row, now):
    """Claim one row and return a per-claim owner token, or ``None``.

    This is deliberately separate from ``update_lifecycle_send_status``:
    that helper has no owner CAS and swallows write errors.
    """
    now = _utc_naive(now)
    status = (row.get('send_status') or '').strip()
    if status in ('sent', 'needs_attention'):
        return None
    payload = _payload(row)
    previous = _parse_stamp(row.get('created_at'))
    if status == 'claimed' and previous:
        if (now - previous).total_seconds() < CLAIM_STALE_SECONDS:
            return None
    retry_until = _parse_stamp(payload.get('retry_until'))
    if retry_until and now >= retry_until:
        with db._connection() as conn:
            conn.execute(
                "UPDATE lifecycle_sends SET send_status = ?, "
                "suppression_reason = ?, created_at = ? WHERE user_id = ? "
                "AND campaign = ? AND step = ? AND episode_id = ? "
                "AND COALESCE(send_status, '') = ? AND COALESCE(created_at, '') = ?",
                ('needs_attention', 'provider_idempotency_horizon', _stamp(now),
                 FOUNDER_USER_ID, CAMPAIGN, row['step'], row['episode_id'],
                 status, row.get('created_at') or ''))
        return None
    owner = 'claim:' + uuid.uuid4().hex
    with db._connection() as conn:
        cursor = conn.execute(
            "UPDATE lifecycle_sends SET send_status = ?, suppression_reason = ?, "
            "provider_message_id = NULL, created_at = ? WHERE user_id = ? "
            "AND campaign = ? AND step = ? AND episode_id = ? "
            "AND COALESCE(send_status, '') = ? AND COALESCE(created_at, '') = ?",
            ('claimed', owner, _stamp(now), FOUNDER_USER_ID, CAMPAIGN,
             row['step'], row['episode_id'], status,
             row.get('created_at') or ''))
        if cursor.rowcount != 1:
            return None
    return owner


def _finish(db, row, owner, status, now, provider_id=None, reason=None):
    """Finish only the claim that this worker owns, then verify readback."""
    with db._connection() as conn:
        cursor = conn.execute(
            "UPDATE lifecycle_sends SET send_status = ?, "
            "provider_message_id = ?, suppression_reason = ?, created_at = ? "
            "WHERE user_id = ? AND campaign = ? AND step = ? "
            "AND episode_id = ? AND send_status = 'claimed' "
            "AND suppression_reason = ?",
            (status, provider_id, reason, _stamp(now), FOUNDER_USER_ID,
             CAMPAIGN, row['step'], row['episode_id'], owner))
        if cursor.rowcount != 1:
            return None
    fresh = _row(db, row['episode_id'], row['step'])
    if not fresh or fresh.get('send_status') != status:
        return None
    if status == 'sent' and not str(fresh.get('provider_message_id') or '').strip():
        return None
    return fresh


def _duplicate_payload_mismatch(response):
    """Resend's 409 name means payload mismatch, not delivery proof."""
    if not isinstance(response, dict):
        return False
    values = [response.get('name'), response.get('error'),
              response.get('status'), response.get('code')]
    for value in values:
        if isinstance(value, dict):
            value = value.get('name') or value.get('code') or value.get('message')
        text = str(value or '').lower()
        if 'invalid_idempotent_request' in text:
            return True
    # A generic 409, including Resend's concurrent-idempotent-request case,
    # is retryable with the same frozen envelope.  Only the explicit mismatch
    # name proves the key was reused with different payload bytes.
    return False


def _provider_id(response):
    """Read a nonempty provider receipt from common response shapes."""
    value = None
    if isinstance(response, dict):
        value = response.get('id')
        if not value and isinstance(response.get('data'), dict):
            value = response['data'].get('id')
    else:
        value = getattr(response, 'id', None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _attempt_row(db, row, *, sender=None, now=None):
    now = _utc_naive(now)
    key = row.get('episode_id') or ''
    status = row.get('send_status') or ''
    if status == 'sent':
        return _result('submitted', key, row=row, deduplicated=True)
    if status == 'needs_attention':
        return _result('needs_attention', key, row=row, error=row.get('suppression_reason'))
    owner = _claim(db, row, now)
    if not owner:
        fresh = _row(db, key, row.get('step') or 'incident') or row
        current = fresh.get('send_status') or ''
        if current == 'sent':
            return _result('submitted', key, row=fresh, deduplicated=True)
        if current == 'needs_attention':
            return _result('needs_attention', key, row=fresh,
                           error=fresh.get('suppression_reason'))
        return _result('queued', key, row=fresh)
    payload = _payload(row)
    sender = sender or _default_sender
    try:
        response = sender(
            to=payload.get('recipient'),
            subject=payload.get('subject'),
            html_body=payload.get('html_body'),
            text_body=payload.get('body'),
            idempotency_key=payload.get('idempotency_key'),
            from_email=payload.get('from_email'),
            from_name=payload.get('from_name'),
            reply_to=payload.get('reply_to'),
        )
        if _duplicate_payload_mismatch(response):
            fresh = _finish(
                db, row, owner, 'needs_attention', now,
                reason='provider_idempotency_payload_mismatch')
            if fresh is None:
                return _result('needs_attention', key,
                               error='provider mismatch and status readback failed')
            return _result('needs_attention', key, row=fresh,
                           error='provider idempotency payload mismatch')
        from recovery_delivery import send_result_status
        if send_result_status(response) == 'suppressed':
            fresh = _finish(
                db, row, owner, 'needs_attention', now,
                provider_id=_provider_id(response),
                reason='provider_suppressed')
            if fresh is None:
                return _result('needs_attention', key,
                               error='provider suppression and status readback failed')
            return _result('needs_attention', key, row=fresh,
                           error='provider suppressed')
        provider_id = _provider_id(response)
        # A generic/concurrent 409 is not a provider acceptance receipt even
        # if a wrapper happens to attach an id. Retry the same frozen request.
        if isinstance(response, dict) and response.get('status_code') == 409:
            provider_id = None
        if not isinstance(provider_id, str) or not provider_id.strip():
            provider_id = None
        if not provider_id:
            fresh = _finish(db, row, owner, 'failed', now,
                            reason='provider_receipt_missing')
            if fresh is None:
                return _result('needs_attention', key, error='claim completion lost')
            return _result('queued', key, row=fresh,
                           error='provider receipt missing')
        fresh = _finish(db, row, owner, 'sent', now, provider_id=provider_id)
        if fresh is None:
            return _result('needs_attention', key,
                           error='provider sent but status readback failed')
        return _result('submitted', key, row=fresh)
    except Exception as exc:
        retry_until = _parse_stamp(payload.get('retry_until'))
        duplicate_mismatch = 'resendduplicateblockederror' in exc.__class__.__name__.lower()
        final_status = ('needs_attention' if duplicate_mismatch or
                        (retry_until and now >= retry_until) else 'failed')
        reason = ('provider_error_after_idempotency_horizon'
                  if final_status == 'needs_attention' and not duplicate_mismatch
                  else ('provider_idempotency_payload_mismatch'
                        if duplicate_mismatch else str(exc)[:500]))
        fresh = _finish(db, row, owner, final_status, now, reason=reason)
        if fresh is None:
            return _result('needs_attention', key,
                           error='provider failed and status readback failed')
        if final_status == 'needs_attention':
            return _result('needs_attention', key, row=fresh, error=exc)
        return _result('queued', key, row=fresh, error=exc)


def send_founder_alert(subject, body, recipient=None, *, db=None,
                       html_body=None, kind='incident', incident_key=None,
                       sender=None, now=None):
    """Persist and best-effort submit one founder-only alert.

    The returned status is ``submitted`` only after a nonempty provider
    receipt is stored and read back. ``queued`` means the exact envelope is
    durable and retryable. ``needs_attention`` means a provider or ledger
    ambiguity crossed the provider idempotency horizon.
    """
    try:
        if db is None:
            from database import Database
            db = Database()
        kind = str(kind or 'incident').strip() or 'incident'
        subject = str(subject or '').strip()
        body = str(body or '')
        to = _recipient(recipient)
        if not subject or not body or not to:
            return _result('failed', str(incident_key or ''), error='empty alert envelope')
        now = _utc_naive(now)
        key = _key(kind, incident_key, subject, body, to, now)
        queued_at = _stamp(now)
        retry_until = _stamp(
            now + timedelta(hours=PROVIDER_IDEMPOTENCY_HOURS,
                            seconds=-PROVIDER_RETRY_SAFETY_MARGIN_SECONDS))
        idempotency_key = 'founder:' + hashlib.sha256(
            f'{kind}\x1f{key}'.encode('utf-8')).hexdigest()
        payload = {
            'version': RUBRIC_VERSION,
            'kind': kind,
            'incident_key': key,
            'recipient': to,
            'subject': subject,
            'body': body,
            'html_body': html_body if html_body is not None else _plain_html(body),
            'from_email': _from_email(),
            'from_name': _from_name(),
            'reply_to': _reply_to(),
            'idempotency_key': idempotency_key,
            'queued_at': queued_at,
            'retry_until': retry_until,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        row = _row(db, key, kind)
        if row:
            return _attempt_row(db, row, sender=sender, now=now)
        inserted = db.insert_lifecycle_send_if_absent(
            id=str(uuid.uuid4()), user_id=FOUNDER_USER_ID,
            campaign=CAMPAIGN, step=kind, trigger='founder_ops',
            template_version=RUBRIC_VERSION, eligibility=encoded,
            send_status='queued', episode_id=key, created_at=queued_at)
        row = _row(db, key, kind)
        if not row:
            return _result('failed', key, error='outbox row unavailable')
        return _attempt_row(db, row, sender=sender, now=now)
    except Exception as exc:
        return _result('failed', str(incident_key or ''), error=exc)


def retry_founder_alert(db, incident_key, *, kind='incident', sender=None,
                        now=None):
    """Retry one already queued envelope without rebuilding its content."""
    key = str(incident_key or '').strip()
    row = _row(db, key, kind)
    if not row:
        return _result('failed', key, error='outbox row not found')
    return _attempt_row(db, row, sender=sender, now=now)


def process_founder_ops_retries(db, sender=None, now=None):
    """Retry durable founder rows without rebuilding their envelopes."""
    now = _utc_naive(now)
    summary = {'submitted': 0, 'queued': 0, 'needs_attention': 0,
               'skipped': 0, 'errors': 0}
    try:
        rows = db.list_lifecycle_sends_for_campaign(
            CAMPAIGN, statuses=('queued', 'failed', 'claimed'))
    except Exception:
        return summary | {'errors': 1}
    started = time.monotonic()
    for row in (rows or [])[:RETRY_MAX_ROWS]:
        if time.monotonic() - started >= RETRY_BUDGET_SECONDS:
            break
        result = _attempt_row(db, row, sender=sender, now=now)
        status = result.get('status')
        if status in summary:
            summary[status] += 1
        else:
            summary['skipped'] += 1
    return summary
