import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

import founder_ops


BASE = datetime(2026, 9, 18, 14, 0, tzinfo=timezone.utc)


def _ok(calls, **kwargs):
    calls.append(kwargs)
    return {'id': 'resend-' + str(len(calls))}


def test_first_writer_freezes_envelope_and_same_key_deduplicates(temp_db, monkeypatch):
    calls = []
    monkeypatch.setenv('FROM_EMAIL', 'first@example.com')
    first = founder_ops.send_founder_alert(
        'First subject', 'First body', db=temp_db, kind='incident',
        incident_key='incident-1', sender=lambda **kw: _ok(calls, **kw),
        now=BASE)
    monkeypatch.setenv('FROM_EMAIL', 'changed@example.com')
    second = founder_ops.send_founder_alert(
        'Changed subject', 'Changed body', db=temp_db, kind='incident',
        incident_key='incident-1', sender=lambda **kw: _ok(calls, **kw),
        now=BASE + timedelta(minutes=2))

    assert first['status'] == 'submitted'
    assert second['deduplicated'] is True
    assert len(calls) == 1
    row = temp_db.get_lifecycle_send('founder', 'founder_ops', 'incident',
                                     'incident-1')
    payload = json.loads(row['eligibility'])
    assert payload['subject'] == 'First subject'
    assert payload['body'] == 'First body'
    assert payload['from_email'] == 'first@example.com'
    assert calls[0]['from_email'] == 'first@example.com'
    assert calls[0]['reply_to'] == payload['reply_to']
    assert calls[0]['idempotency_key'] == payload['idempotency_key']


def test_changed_incident_key_is_a_new_frozen_alert(temp_db):
    calls = []
    send = lambda **kw: _ok(calls, **kw)
    a = founder_ops.send_founder_alert(
        'A', 'body A', db=temp_db, kind='incident', incident_key='a',
        sender=send, now=BASE)
    b = founder_ops.send_founder_alert(
        'B', 'body B', db=temp_db, kind='incident', incident_key='b',
        sender=send, now=BASE)
    assert a['status'] == b['status'] == 'submitted'
    assert len(calls) == 2


def test_concurrent_first_writers_submit_once(temp_db):
    calls = []
    lock = threading.Lock()
    entered = threading.Event()
    release = threading.Event()

    def sender(**kwargs):
        entered.set()
        release.wait(timeout=5)
        with lock:
            calls.append(kwargs)
        return {'id': 'one'}

    results = []

    def worker():
        results.append(founder_ops.send_founder_alert(
            'Race', 'body', db=temp_db, kind='incident',
            incident_key='race', sender=sender, now=BASE))

    first = threading.Thread(target=worker)
    first.start()
    assert entered.wait(timeout=5)
    second = threading.Thread(target=worker)
    second.start()
    second.join(timeout=5)
    release.set()
    first.join(timeout=5)
    assert len(results) == 2
    assert len(calls) == 1
    assert sorted(result['status'] for result in results) == ['queued', 'submitted']


def test_failed_provider_is_durable_and_retry_uses_frozen_payload(temp_db):
    attempts = []

    def failing(**kwargs):
        attempts.append(kwargs)
        raise RuntimeError('provider down')

    first = founder_ops.send_founder_alert(
        'Retry me', 'same body', db=temp_db, kind='incident',
        incident_key='retry', sender=failing, now=BASE)
    assert first['status'] == 'queued'
    assert temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'retry')['send_status'] == 'failed'

    result = founder_ops.process_founder_ops_retries(
        temp_db, sender=lambda **kwargs: {
            'id': 'later', 'seen': attempts.append(kwargs)
        }, now=BASE + timedelta(minutes=2))
    assert result['submitted'] == 1
    assert attempts[-1]['subject'] == 'Retry me'
    assert attempts[-1]['text_body'] == 'same body'


def test_missing_provider_receipt_is_not_marked_sent(temp_db):
    result = founder_ops.send_founder_alert(
        'No receipt', 'body', db=temp_db, kind='incident',
        incident_key='missing', sender=lambda **kwargs: {}, now=BASE)
    assert result['status'] == 'queued'
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'missing')
    assert row['send_status'] == 'failed'
    assert not row['provider_message_id']


def test_uncertain_provider_after_horizon_needs_attention(temp_db):
    initial = founder_ops.send_founder_alert(
        'Old alert', 'body', db=temp_db, kind='incident', incident_key='old',
        sender=lambda **kwargs: (_ for _ in ()).throw(RuntimeError('timeout')),
        now=BASE)
    assert initial['status'] == 'queued'
    result = founder_ops.process_founder_ops_retries(
        temp_db,
        sender=lambda **kwargs: (_ for _ in ()).throw(RuntimeError('timeout')),
        now=BASE + timedelta(hours=25))
    assert result['needs_attention'] == 1
    row = temp_db.get_lifecycle_send('founder', 'founder_ops', 'incident', 'old')
    assert row['send_status'] == 'needs_attention'


def test_retry_stops_before_provider_key_expiry(temp_db):
    initial = founder_ops.send_founder_alert(
        'Near expiry', 'body', db=temp_db, kind='incident',
        incident_key='near-expiry',
        sender=lambda **kwargs: (_ for _ in ()).throw(RuntimeError('timeout')),
        now=BASE)
    assert initial['status'] == 'queued'
    result = founder_ops.process_founder_ops_retries(
        temp_db,
        sender=lambda **kwargs: (_ for _ in ()).throw(RuntimeError('timeout')),
        now=BASE + timedelta(hours=23, minutes=50))
    assert result['needs_attention'] == 1


def test_provider_idempotency_payload_mismatch_with_id_needs_attention(temp_db):
    result = founder_ops.send_founder_alert(
        'Mismatch', 'body', db=temp_db, kind='incident', incident_key='mismatch',
        sender=lambda **kwargs: {
            'id': 'apparently-present', 'name': 'invalid_idempotent_request'},
        now=BASE)
    assert result['status'] == 'needs_attention'
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'mismatch')
    assert row['send_status'] == 'needs_attention'


@pytest.mark.parametrize('response, expected_id', [
    ({'id': 'suppressed-1', 'last_event': 'suppressed'}, 'suppressed-1'),
    ({'data': {'id': 'suppressed-2', 'status': 'suppressed'}},
     'suppressed-2'),
    ({'status': 'suppressed'}, None),
])
def test_structured_provider_suppression_needs_attention(
        temp_db, response, expected_id):
    calls = []

    def sender(**kwargs):
        calls.append(kwargs)
        return response

    result = founder_ops.send_founder_alert(
        'Suppressed', 'body', db=temp_db, kind='incident',
        incident_key='suppressed-' + str(len(calls)), sender=sender, now=BASE)
    assert result['status'] == 'needs_attention'
    assert result['durable'] is True
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'suppressed-0')
    assert row['send_status'] == 'needs_attention'
    assert row['suppression_reason'] == 'provider_suppressed'
    assert row['provider_message_id'] == expected_id
    again = founder_ops.retry_founder_alert(
        temp_db, 'suppressed-0', kind='incident', sender=sender, now=BASE)
    assert again['status'] == 'needs_attention'
    assert len(calls) == 1


def test_concurrent_idempotent_409_remains_retryable(temp_db):
    result = founder_ops.send_founder_alert(
        'Concurrent', 'body', db=temp_db, kind='incident',
        incident_key='concurrent', sender=lambda **kwargs: {
            'status_code': 409, 'name': 'concurrent_idempotent_request'},
        now=BASE)
    assert result['status'] == 'queued'
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'concurrent')
    assert row['send_status'] == 'failed'


def test_generic_409_with_id_is_still_not_receipt(temp_db):
    result = founder_ops.send_founder_alert(
        'Concurrent id', 'body', db=temp_db, kind='incident',
        incident_key='concurrent-id', sender=lambda **kwargs: {
            'status_code': 409, 'id': 'not-an-acceptance'}, now=BASE)
    assert result['status'] == 'queued'
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'concurrent-id')
    assert row['send_status'] == 'failed'
    assert not row['provider_message_id']


def test_stale_owner_cannot_finish_newer_claim(temp_db):
    founder_ops.send_founder_alert(
        'Claim', 'body', db=temp_db, kind='incident', incident_key='owners',
        sender=lambda **kwargs: {}, now=BASE)
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'owners')
    owner_one = founder_ops._claim(temp_db, row, BASE + timedelta(minutes=1))
    assert owner_one
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE lifecycle_sends SET suppression_reason = ?, created_at = ? "
            "WHERE user_id = 'founder' AND campaign = 'founder_ops' "
            "AND step = 'incident' AND episode_id = 'owners'",
            ('claim:newer', (BASE + timedelta(minutes=2)).replace(
                tzinfo=None).isoformat()))
    assert founder_ops._finish(
        temp_db, row, owner_one, 'sent', BASE + timedelta(minutes=3),
        provider_id='stale') is None
    current = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'incident', 'owners')
    assert current['suppression_reason'] == 'claim:newer'


def test_default_sender_sets_bounded_provider_backoff(temp_db, monkeypatch):
    seen = []

    def fake_send(**kwargs):
        seen.append(kwargs)
        return {'id': 'bounded'}

    monkeypatch.setattr('email_service.send_email', fake_send)
    result = founder_ops.send_founder_alert(
        'Bounded', 'body', db=temp_db, kind='incident', incident_key='bounded',
        now=BASE)
    assert result['status'] == 'submitted'
    assert seen[0]['retry_max_wait_seconds'] == 10.0


def test_read_founder_alert_returns_the_stored_row_and_none_for_no_row(temp_db):
    founder_ops.send_founder_alert(
        'Readable', 'readable body', db=temp_db, kind='report',
        incident_key='readable', sender=lambda **kwargs: {'id': 'r-1'},
        now=BASE)
    row = founder_ops.read_founder_alert(temp_db, 'readable', kind='report')
    assert row['send_status'] == 'sent'
    assert row['provider_message_id'] == 'r-1'
    assert row['step'] == 'report' and row['episode_id'] == 'readable'
    assert row['created_at']
    payload = json.loads(row['eligibility'])
    assert payload['subject'] == 'Readable'
    assert payload['body'] == 'readable body'
    assert payload['incident_key'] == 'readable'

    assert founder_ops.read_founder_alert(
        temp_db, 'no-such-key', kind='report') is None
    assert founder_ops.read_founder_alert(
        temp_db, 'readable', kind='incident') is None


def test_read_founder_alert_raises_when_the_ledger_cannot_be_read(
        temp_db, monkeypatch):
    founder_ops.send_founder_alert(
        'Stored', 'body', db=temp_db, kind='report', incident_key='stored',
        sender=lambda **kwargs: {'id': 'r-2'}, now=BASE)

    def unreadable(self, *args, **kwargs):
        raise RuntimeError('ledger unreadable')

    monkeypatch.setattr(type(temp_db), '_connection', unreadable)
    assert founder_ops.get_founder_alert(
        temp_db, 'stored', kind='report') is None
    with pytest.raises(RuntimeError, match='ledger unreadable'):
        founder_ops.read_founder_alert(temp_db, 'stored', kind='report')
