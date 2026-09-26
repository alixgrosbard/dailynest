import json
from datetime import datetime, timedelta, timezone

import founder_notify
import lifecycle
from recovery_delivery import reconcile_customer_deliveries, reconcile_row, send_exception_status


MORNING = datetime(2026, 8, 13, 14, 0, 0)


def _user(db, email='parent@example.com'):
    uid = db.create_user(email, 'pending:' + email, 'Parent')
    db.update_user(uid, timezone='America/New_York')
    return db.get_user(uid)


def _send_row(db, user, *, provider='recovery-provider-1', recipient=None,
              status='sent', campaign='signup', step='signup_10'):
    recipient = recipient or user['email']
    frozen = json.dumps({'eligibility': 'eligible',
                         'recipient_email': recipient,
                         'subject': 'Connect Gmail'}, sort_keys=True)
    assert db.insert_lifecycle_send(
        id='seed-' + provider + '-' + step,
        user_id=user['id'], campaign=campaign, step=step,
        trigger='test', template_version='test', eligibility=frozen,
        send_status=status, provider_message_id=provider,
        episode_id='signup')
    return db.get_lifecycle_send(user['id'], campaign, step, 'signup')


def _event(db, event_id, provider, recipient, event_type, occurred_at):
    return db.record_email_event(
        resend_event_id=event_id, resend_message_id=provider,
        recipient_email=recipient, event_type=event_type,
        occurred_at=occurred_at)


def test_exact_provider_and_frozen_recipient_are_required(temp_db):
    user = _user(temp_db, 'old@example.com')
    row = _send_row(temp_db, user, recipient='old@example.com')
    temp_db.update_user(user['id'], email='new@example.com')
    _event(temp_db, 'wrong-recipient', 'recovery-provider-1',
           'new@example.com', 'email.delivered', '2026-09-18T10:00:00Z')
    assert reconcile_row(temp_db, row)['status'] == 'unknown'
    _event(temp_db, 'right-recipient', 'recovery-provider-1',
           'old@example.com', 'email.delivered', '2026-09-18T10:01:00Z')
    assert reconcile_row(temp_db, row)['status'] == 'delivered'


def test_founder_ops_and_business_report_use_frozen_recipient(temp_db):
    for campaign, key in (('founder_ops', 'recipient'),
                          ('founder_business_report', 'recipient')):
        payload = json.dumps({key: 'founder@example.com', 'subject': 'Notice'})
        assert temp_db.insert_lifecycle_send(
            id=f'{campaign}-row', user_id='founder', campaign=campaign,
            step='daily', trigger='test', template_version='test',
            eligibility=payload, send_status='sent',
            provider_message_id=f'{campaign}-provider', episode_id='day')
        row = temp_db.get_lifecycle_send('founder', campaign, 'daily', 'day')
        _event(temp_db, f'{campaign}-wrong', f'{campaign}-provider',
               'new-founder@example.com', 'email.bounced', '2026-09-18T10:00:00Z')
        assert reconcile_row(temp_db, row)['status'] == 'unknown'
        _event(temp_db, f'{campaign}-right', f'{campaign}-provider',
               'founder@example.com', 'email.bounced', '2026-09-18T10:01:00Z')
        assert reconcile_row(temp_db, row)['status'] == 'bounced'


def test_old_row_without_frozen_recipient_stays_unknown(temp_db):
    user = _user(temp_db)
    assert temp_db.insert_lifecycle_send(
        id='old-row', user_id=user['id'], campaign='signup', step='signup_10',
        trigger='test', template_version='test', eligibility='eligible',
        send_status='sent', provider_message_id='old-provider',
        episode_id='signup')
    _event(temp_db, 'old-event', 'old-provider', user['email'],
           'email.delivered', '2026-09-18T10:00:00Z')
    row = temp_db.get_lifecycle_send(user['id'], 'signup', 'signup_10', 'signup')
    assert reconcile_row(temp_db, row)['status'] == 'unknown'


def test_open_alone_is_unknown_and_delayed_bounce_wins(temp_db):
    user = _user(temp_db)
    row = _send_row(temp_db, user)
    _event(temp_db, 'opened-only', 'recovery-provider-1', user['email'],
           'email.opened', '2026-09-18T10:00:00Z')
    assert reconcile_row(temp_db, row)['status'] == 'unknown'
    _event(temp_db, 'delivered', 'recovery-provider-1', user['email'],
           'email.delivered', '2026-09-18T10:01:00Z')
    _event(temp_db, 'bounce', 'recovery-provider-1', user['email'],
           'email.bounced', '2026-09-18T10:02:00Z')
    evidence = reconcile_row(temp_db, row)
    assert evidence['status'] == 'bounced'
    assert evidence['event_id'] == 'bounce'


def test_duplicate_reconciliation_queues_one_founder_notice(temp_db, monkeypatch):
    user = _user(temp_db, 'bounce@example.com')
    row = _send_row(temp_db, user, provider='bounce-provider')
    _event(temp_db, 'bounce-event', 'bounce-provider', user['email'],
           'email.bounced', '2026-09-18T10:02:00Z')
    calls = []

    def founder_sender(**kwargs):
        calls.append(kwargs)
        return {'id': 'founder-receipt'}

    monkeypatch.setattr(founder_notify, '_default_sender', founder_sender)
    assert founder_notify.process_account_alert_retries(temp_db) == {'sent': 1}
    assert founder_notify.process_account_alert_retries(temp_db) == {}
    assert len(calls) == 1
    assert 'could not be delivered' in calls[0]['text_body'].lower()
    founder_rows = temp_db.list_lifecycle_sends_for_campaign(
        founder_notify.ACCOUNT_ALERT_CAMPAIGN, statuses=('sent',))
    assert len(founder_rows) == 1
    assert 'delivery_bounced' in founder_rows[0]['step']


def test_customer_missing_provider_id_is_unknown_and_never_resent(temp_db):
    user = _user(temp_db, 'unknown@example.com')
    calls = []

    def no_receipt(**kwargs):
        calls.append(kwargs)
        return {}

    built = lifecycle.build_gmail_not_connected_email('there', 1)
    first = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=no_receipt, now=MORNING)
    second = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=no_receipt, now=MORNING)
    row = temp_db.get_lifecycle_send(user['id'], 'signup', 'signup_10', 'signup')
    assert first == 'send_unknown'
    assert second == 'duplicate'
    assert row['send_status'] == 'unknown'
    assert len(calls) == 1


def test_suppressed_provider_result_is_terminal_without_id(temp_db):
    user = _user(temp_db, 'suppressed@example.com')
    calls = []

    def suppressed(**kwargs):
        calls.append(kwargs)
        return {'last_event': 'suppressed'}

    built = lifecycle.build_gmail_not_connected_email('there', 1)
    outcome = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=suppressed, now=MORNING)
    row = temp_db.get_lifecycle_send(user['id'], 'signup', 'signup_10', 'signup')
    assert outcome == 'send_suppressed'
    assert row['send_status'] == 'suppressed'
    assert row['provider_message_id'] is None
    assert len(calls) == 1


def test_founder_missing_provider_id_is_terminal_and_retry_does_not_send(temp_db):
    user = _user(temp_db, 'founder-unknown@example.com')
    sender_calls = []

    def no_receipt(**kwargs):
        sender_calls.append(kwargs)
        return {}

    assert founder_notify.queue_signup_alert(
        temp_db, user['id'], sender=no_receipt) == 'unknown'
    assert founder_notify.process_account_alert_retries(
        temp_db, sender=no_receipt) == {}
    row = temp_db.get_lifecycle_send(
        user['id'], founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'signup', 'signup')
    assert row['send_status'] == 'unknown'
    assert len(sender_calls) == 1


def test_customer_status_write_failure_closes_before_next_day_retry(temp_db, monkeypatch):
    user = _user(temp_db, 'write-failure@example.com')
    calls = []

    def sender(**kwargs):
        calls.append(kwargs)
        return {'id': 'accepted-before-write-failure'}

    original = temp_db.update_lifecycle_send_status
    failed_once = {'value': True}

    def fail_first_update(*args, **kwargs):
        if failed_once['value']:
            failed_once['value'] = False
            return False
        return original(*args, **kwargs)

    monkeypatch.setattr(temp_db, 'update_lifecycle_send_status', fail_first_update)
    built = lifecycle.build_gmail_not_connected_email('there', 1)
    first = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=MORNING)
    assert first == 'send_unknown'
    row = temp_db.get_lifecycle_send(user['id'], 'signup', 'signup_10', 'signup')
    assert row['send_status'] == 'claimed'

    second = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender,
        now=MORNING.replace(day=MORNING.day + 1))
    assert second == 'duplicate'
    assert len(calls) == 1
    assert temp_db.get_lifecycle_send(
        user['id'], 'signup', 'signup_10', 'signup')['send_status'] == 'unknown'


def test_customer_timeout_is_unknown_and_founder_copy_stays_plain(temp_db):
    user = _user(temp_db, 'timeout@example.com')
    customer_calls = []

    def timeout_sender(**kwargs):
        customer_calls.append(kwargs)
        raise TimeoutError('the email service timed out after acceptance')

    built = lifecycle.build_gmail_not_connected_email('there', 1)
    first = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=timeout_sender, now=MORNING)
    second = lifecycle._send_lifecycle(
        temp_db, user, 'signup', 'signup_10', episode_id='signup',
        trigger='test', subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=timeout_sender,
        now=MORNING.replace(day=MORNING.day + 1))
    assert first == 'send_unknown'
    assert second == 'duplicate'
    assert len(customer_calls) == 1

    founder_calls = []
    founder_notify.queue_recovery_alert(
        temp_db, user, recovery_step='Gmail setup reminder 1',
        subject=built['subject'], result='unknown',
        sender=lambda **kwargs: (founder_calls.append(kwargs) or {'id': 'founder-unknown'}),
        now=MORNING)
    assert 'could not confirm whether the reminder went out' in founder_calls[0]['text_body'].lower()
    assert 'provider' not in founder_calls[0]['text_body'].lower()


def test_stale_customer_claims_close_at_18_and_36_hours(temp_db):
    user = _user(temp_db, 'stale-claim@example.com')
    for hours, step in ((18, 'signup_10'), (36, 'signup_11')):
        created = (MORNING - lifecycle.timedelta(hours=hours)).isoformat()
        assert temp_db.insert_lifecycle_send(
            id=f'stale-{hours}', user_id=user['id'], campaign='signup',
            step=step, trigger='test', template_version='test',
            eligibility=json.dumps({'recipient_email': user['email']}),
            send_status='claimed', episode_id='signup', created_at=created)
        outcome = lifecycle._send_lifecycle(
            temp_db, user, 'signup', step, episode_id='signup', trigger='test',
            subject='Connect Gmail', html_body='<p>Connect</p>',
            text_body='Connect', sender=lambda **kwargs: {'id': 'must-not-send'},
            now=MORNING)
        assert outcome == 'duplicate'
        assert temp_db.get_lifecycle_send(
            user['id'], 'signup', step, 'signup')['send_status'] == 'unknown'


def test_unclassified_and_requests_connection_errors_are_unknown():
    import requests

    assert send_exception_status(RuntimeError('provider stopped responding')) == 'unknown'
    assert send_exception_status(requests.exceptions.ConnectionError('connection reset')) == 'unknown'
    assert send_exception_status(RuntimeError('explicit rejection'), ambiguous_unknown=False) == 'failed'


def test_provider_receipt_must_be_a_nonempty_string():
    from recovery_delivery import provider_message_id

    assert provider_message_id({'id': 12345}) is None
    assert provider_message_id({'id': {'value': 'provider-1'}}) is None
    assert provider_message_id({'data': {'id': ''}}) is None
    assert provider_message_id({'id': ' provider-1 '}) == 'provider-1'


def test_founder_default_sender_bounds_provider_retry_wait(monkeypatch):
    import email_service
    captured = {}
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kwargs: captured.update(kwargs) or {'id': 'founder-1'})
    assert founder_notify._default_sender(to='founder@example.com', subject='Alert',
                                         html_body='<p>Alert</p>')['id'] == 'founder-1'
    assert captured['retry_max_wait_seconds'] == 10


def test_new_founder_account_alert_freezes_23h45_retry_deadline(temp_db):
    user = _user(temp_db, 'deadline@example.com')
    before = datetime.now(timezone.utc)
    assert founder_notify.queue_recovery_alert(
        temp_db, user, recovery_step='Gmail setup reminder 1',
        subject='Connect Gmail', result='unknown', deliver=False) == 'queued'
    row = temp_db.get_lifecycle_send(
        user['id'], founder_notify.ACCOUNT_ALERT_CAMPAIGN,
        'recovery_Gmail setup reminder 1_unknown', 'signup')
    payload = json.loads(row['eligibility'])
    deadline = datetime.fromisoformat(payload['retry_until']).replace(tzinfo=None)
    delta = deadline - before.replace(tzinfo=None)
    assert timedelta(hours=23, minutes=44) < delta < timedelta(hours=23, minutes=46)


def test_legacy_founder_retry_marker_does_not_move_with_created_at(temp_db):
    payload = json.dumps({
        'user_id': 'founder', 'kind': 'signup', '_recipient': 'founder@example.com',
        '_subject': 'Signup', '_html_body': '<p>Signup</p>',
        '_text_body': 'Signup',
    })
    assert temp_db.insert_lifecycle_send(
        id='legacy-marker', user_id='founder',
        campaign=founder_notify.ACCOUNT_ALERT_CAMPAIGN, step='legacy',
        trigger='test', template_version='test', eligibility=payload,
        suppression_reason='retry_until:2026-09-18T12:00:00',
        send_status='failed', episode_id='signup',
        created_at='2026-09-18T11:50:00')
    row = temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy', 'signup')
    assert founder_notify._mark_retry_expired(
        temp_db, row, json.loads(payload), datetime(2026, 9, 18, 11, 55)) is False
    assert founder_notify._mark_retry_expired(
        temp_db, row, json.loads(payload), datetime(2026, 9, 18, 12, 1)) is True
    assert temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy', 'signup')['send_status'] == 'needs_attention'


def test_legacy_founder_row_without_frozen_envelope_needs_attention(temp_db):
    assert temp_db.insert_lifecycle_send(
        id='legacy-untrusted', user_id='founder',
        campaign=founder_notify.ACCOUNT_ALERT_CAMPAIGN, step='legacy-untrusted',
        trigger='test', template_version='test', eligibility='eligible',
        send_status='failed', episode_id='signup',
        created_at='2026-09-18T11:50:00')
    row = temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy-untrusted', 'signup')
    assert founder_notify._mark_retry_expired(
        temp_db, row, {}, datetime(2026, 9, 18, 11, 55)) is True
    assert temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy-untrusted', 'signup')['send_status'] == 'needs_attention'


def test_legacy_full_body_without_original_deadline_needs_attention(temp_db):
    payload = json.dumps({
        '_recipient': 'founder@example.com', '_subject': 'Old alert',
        '_html_body': '<p>Old alert</p>', '_text_body': 'Old alert',
    })
    assert temp_db.insert_lifecycle_send(
        id='legacy-body-only', user_id='founder',
        campaign=founder_notify.ACCOUNT_ALERT_CAMPAIGN, step='legacy-body-only',
        trigger='test', template_version='test', eligibility=payload,
        send_status='failed', episode_id='signup',
        created_at='2026-09-18T11:50:00')
    row = temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy-body-only', 'signup')
    assert founder_notify._mark_retry_expired(
        temp_db, row, json.loads(payload), datetime(2026, 9, 18, 11, 55)) is True
    assert temp_db.get_lifecycle_send(
        'founder', founder_notify.ACCOUNT_ALERT_CAMPAIGN, 'legacy-body-only', 'signup')['send_status'] == 'needs_attention'
