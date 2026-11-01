"""Private renewal coverage uses synthetic evidence and never sends mail."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest


NOW = datetime(2026, 10, 26, 13, tzinfo=timezone.utc)


def source():
    return {
        'users': [{'id': 'u1', 'email': 'parent@example.com',
                   'display_name': 'Taylor', 'google_id': 'google-u1',
                   'timezone': 'America/New_York', 'created_at': '2026-05-10T12:00:00Z',
                   'is_active': 1, 'onboarding_complete': 1,
                   'service_eligible': 1, 'service_basis': 'local_entitlement'}],
        'tokens': [{'user_id': 'u1', 'has_refresh_token': 1}],
        'cycles': [], 'outreach': [], 'sends': [], 'events': [],
        'deliveries': [{'user_id': 'u1', 'sent_at': '2026-10-25T12:00:00Z',
                        'resend_message_id': 'brief1'}],
        'suppressed_emails': [], 'waitlisted_emails': [],
    }


def build(data=None, **kwargs):
    from gmail_renewal_customer_tracker import build_customer_tracker
    fixture = data or source()
    for event in fixture.get('events', []):
        event.setdefault('user_id', 'u1')
    return build_customer_tracker(fixture, now=NOW, **kwargs)


def sent(data, campaign='gmail_renewal', step='email_1', episode='2026-11-10',
         at='2026-10-14T14:00:00Z', provider='m1'):
    data['sends'].append({'user_id': 'u1', 'campaign': campaign, 'step': step,
                          'episode_id': episode, 'send_status': 'sent',
                          'created_at': at, 'provider_message_id': provider})


def test_all_accounts_visible_with_inactive_and_incomplete_holds():
    data = source()
    data['users'] += [dict(data['users'][0], id='inactive', is_active=0,
                           service_eligible=0),
                      dict(data['users'][0], id='incomplete', onboarding_complete=0)]
    rows = {r['user_id']: r for r in build(data)['rows']}
    assert set(rows) == {'u1', 'inactive', 'incomplete'}
    assert 'inactive_or_not_onboarded' in rows['inactive']['eligibility_holds']
    assert rows['incomplete']['next_plan']['status'] == 'held'


def test_disconnected_eligible_customer_gets_immediate_help_even_if_inactive():
    data = source()
    data['users'][0].update(is_active=0, service_eligible=0,
                           billing_entitled=1, reauth_required_at='2026-10-20T14:00:00Z')
    row = build(data)['rows'][0]
    assert row['connection']['state'] == 'reauth_required'
    assert row['help']['priority'] == 'urgent'
    assert row['help']['due_at'] == '2026-10-20T14:00:00Z'
    assert row['next_plan']['hold_reason'] == 'inactive_or_not_onboarded'


def test_completion_from_both_tables_and_unknown_lifetime_is_next_cycle():
    data = source()
    data['cycles'] = [{'user_id': 'u1', 'expiry_date': '2026-11-10',
                       'consent_completed_at': '2026-10-20T14:00:00Z'}]
    data['outreach'] = [{'user_id': 'u1', 'expiry_date': '2026-11-11',
                         'consent_completed_at': '2026-10-21T14:00:00Z'}]
    data['tokens'][0].update(gmail_consent_completed_at='2026-10-21T14:00:00Z',
                              gmail_grant_status='unknown')
    row = build(data)['rows'][0]
    assert len(row['consent_history']) == 2
    assert row['deadline']['source'] == 'consent_estimate'
    assert row['deadline']['date'] == '2027-04-21'
    assert row['deadline']['confidence'] == 'estimate'
    assert row['next_plan']['local_send_at'].startswith('2027-03-25T10:00:00')
    assert row['connection']['access_verified'] is False
    assert row['grant']['ongoing_access'] == 'unproven'


def test_authenticated_notice_not_a_confirmed_disconnection():
    data = source()
    data['cycles'] = [{'user_id': 'u1', 'expiry_date': '2026-10-20',
                       'notice_received_at': '2026-10-01T12:00:00Z'}]
    row = build(data)['rows'][0]
    assert row['deadline']['confidence'] == 'authenticated_notice'
    assert row['connection']['state'] == 'tokens_present_access_unknown'
    assert row['help']['priority'] != 'urgent'


def test_per_message_events_both_campaigns_and_unmeasured_missing_evidence():
    data = source()
    sent(data)
    sent(data, 'gmail_renewal_recovery', 'recovery_1',
         '2026-10-23T16:00:00Z', provider='m2')
    data['events'] = [{'resend_message_id': 'm1', 'event_type': 'email.opened'},
                      {'resend_message_id': 'm1', 'event_type': 'email.clicked'},
                      {'resend_message_id': 'm1', 'event_type': 'email.clicked'},
                      {'resend_message_id': 'm2', 'event_type': 'email.sent'}]
    data['outreach'] = [{'user_id': 'u1', 'expiry_date': '2026-11-10',
                         'link_opened_at': '2026-10-15T12:00:00Z'}]
    messages = {r['provider_message_id']: r for r in build(data)['rows'][0]['messages']}
    assert messages['m1']['engagement']['reported_opens'] == 1
    assert messages['m1']['engagement']['reported_all_link_clicks'] == 2
    assert messages['m2']['engagement']['reported_opens'] is None
    assert messages['m2']['engagement']['measurement'] == 'unmeasured'
    assert messages['m2']['account_bound_button_visit_at'] is None
    assert messages['m1']['account_bound_button_visit_at'] == '2026-10-15T12:00:00Z'


def test_recovery_consent_isolated_from_earlier_same_day_episode():
    data = source()
    data['users'][0]['reauth_required_at'] = '2026-10-23T16:00:00Z'
    data['outreach'] = [{'user_id': 'u1', 'expiry_date': '2026-10-23',
                         'consent_completed_at': '2026-10-23T14:00:00Z',
                         'link_opened_at': '2026-10-23T13:00:00Z'}]
    sent(data, 'gmail_renewal_recovery', 'recovery_1', '2026-10-23T16:00:00Z')
    row = build(data)['rows'][0]
    assert row['next_plan']['hold_reason'] != 'renewal_completed'
    assert row['messages'][0]['bound_consent_completed_at'] is None
    assert row['messages'][0]['account_bound_button_visit_at'] is None


@pytest.mark.parametrize('episode',['synthetic-disconnect-episode','2026-11-10'])
def test_legacy_reconnect_receipt_is_visible_without_renewal_consent_attribution(episode):
    data = source()
    sent(data, 'reconnect', 'reconnect_1', episode, provider='legacy-provider')
    data['sends'][0].update(template_version='reconnect_v1', trigger='reauth')
    data['events'] = [
        {'resend_message_id': 'legacy-provider', 'user_id': 'u1',
         'recipient_email': 'parent@example.com', 'event_type': 'email.delivered',
         'occurred_at': '2026-10-14T14:00:02Z'},
        {'resend_message_id': 'legacy-provider', 'user_id': 'u1',
         'recipient_email': 'parent@example.com', 'event_type': 'email.clicked',
         'occurred_at': '2026-10-14T14:00:03Z'},
    ]
    data['cycles'] = [{'user_id': 'u1', 'expiry_date': '2026-11-10',
                       'link_opened_at': '2026-10-15T12:00:00Z',
                       'consent_completed_at': '2026-10-15T12:01:00Z'}]
    row = build(data)['rows'][0]
    assert len(row['messages']) == 1
    message = row['messages'][0]
    assert (message['campaign'], message['stage'], message['episode_id']) == (
        'reconnect', 'reconnect_1', episode)
    assert message['template_version'] == 'reconnect_v1'
    assert message['trigger'] == 'reauth'
    assert message['sent_at'] == '2026-10-14T14:00:00Z'
    assert message['status'] == 'sent'
    assert message['provider_delivery']['delivered_at'] == '2026-10-14T14:00:02Z'
    assert message['engagement']['reported_all_link_clicks'] == 1
    assert message['account_bound_button_visit_at'] is None
    assert message['bound_consent_completed_at'] is None
    assert message['button_visit_scope'] == 'unattributed_legacy_episode'
    assert row['consent_history'][0]['completed_at'] == '2026-10-15T12:01:00Z'
    assert data['sends'][0]['campaign'] == 'reconnect'


def test_loader_includes_only_account_matched_legacy_provider_evidence(temp_db):
    from gmail_renewal_customer_tracker import build_customer_tracker, load_customer_tracker_source
    uid = temp_db.create_user('synthetic@example.com', 'google-synthetic')
    other = temp_db.create_user('other@example.com', 'google-other')
    temp_db.insert_lifecycle_send(id='legacy-send', user_id=uid, campaign='reconnect',
        step='reconnect_1', episode_id='synthetic-disconnect-episode', send_status='sent',
        provider_message_id='legacy-provider', template_version='reconnect_v1',
        trigger='reauth', created_at='2026-10-14T14:00:00Z')
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1, stripe_subscription_id='sub_synthetic', created_at='2026-05-10T12:00:00Z', reauth_required_at='2026-10-14T13:00:00Z' WHERE id=?", (uid,))
        conn.executemany("INSERT INTO email_events(event_type,resend_message_id,user_id,recipient_email,occurred_at) VALUES(?,'legacy-provider',?,?,?)", [
            ('email.delivered', uid, 'synthetic@example.com', '2026-10-14T14:00:02Z'),
            ('email.opened', other, 'synthetic@example.com', '2026-10-14T14:00:03Z'),
            ('email.clicked', uid, 'other@example.com', '2026-10-14T14:00:04Z'),
        ])
    snapshot = load_customer_tracker_source(temp_db)
    assert any(event['resend_message_id'] == 'legacy-provider' for event in snapshot['events'])
    row = next(row for row in build_customer_tracker(snapshot, now=NOW)['rows'] if row['user_id'] == uid)
    message = row['messages'][0]
    assert message['provider_message_id'] == 'legacy-provider'
    assert message['provider_delivery']['event_counts'] == {'email.delivered': 1}
    assert message['engagement']['reported_opens'] is None
    assert message['engagement']['reported_all_link_clicks'] is None
    assert message['bound_consent_completed_at'] is None
    # Existing fourteen-day legacy spacing remains in the real sender preview.
    assert row['next_plan']['local_send_at'].startswith('2026-10-28T10:00:00')


def test_weekend_preview_keeps_unresolved_help_due():
    data = source()
    data['users'][0]['reauth_required_at'] = '2026-10-20T14:00:00Z'
    saturday = build(data, target_day='2026-10-31')['rows'][0]
    sunday = build(data, target_day='2026-11-01')['rows'][0]
    assert saturday['help'] == sunday['help']
    assert saturday['help']['priority'] == 'urgent'
    assert saturday['next_plan']['local_send_at'].startswith('2026-11-02T10:00:00')


def test_future_timezone_plan_reuses_sender_spacing_and_approval(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.delenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', raising=False)
    data = source()
    data['users'][0]['timezone'] = 'Pacific/Honolulu'
    sent(data)
    row = build(data, target_day='2026-10-27')['rows'][0]
    assert row['next_plan']['stage'] == 2
    # Deadline Nov 10: the second goes two weeks before it (Oct 27), not 14
    # days after the first (Alix 2026-11-01).
    assert row['next_plan']['local_send_at'] == '2026-10-27T10:00:00-10:00'
    assert row['next_plan']['hold_reason'] == 'copy_not_approved'


def test_no_secret_values_or_signed_urls_in_serialized_output():
    data = source()
    data['tokens'][0].update(access_token='NEVER-ACCESS', refresh_token='NEVER-REFRESH')
    data['users'][0]['admin_key'] = 'NEVER-ADMIN'
    sent(data)
    data['sends'][0]['eligibility'] = '{"url":"https://example.com/?token=NEVER-SIGNED"}'
    payload = json.dumps(build(data))
    assert 'NEVER-' not in payload
    assert 'https://' not in payload


def test_coverage_does_not_claim_all_stripe_customers_and_optional_audit_is_safe():
    result = build(subscription_evidence={'unmatched_paid_count': 4,
                                          'checked_at': '2026-10-25T12:00:00Z',
                                          'private_data': 'NEVER-PRIVATE'})
    assert result['coverage']['stripe_coverage'] == 'not_reconciled'
    assert result['coverage']['unmatched_paid_count'] == 4
    assert 'NEVER-' not in json.dumps(result)
    assert 'Stripe' in result['coverage']['note']


def test_bad_account_does_not_hide_other_accounts():
    data = source()
    data['users'].append(dict(data['users'][0], id='bad', timezone='not/a-zone'))
    result = build(data)
    assert len(result['rows']) == 2
    row = next(r for r in result['rows'] if r['user_id'] == 'bad')
    assert row['next_plan']['hold_reason'] == 'invalid_timezone'


def test_html_escapes_private_values_and_has_no_key_or_signed_links():
    from flask import Flask, render_template
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    data = source()
    data['users'][0]['display_name'] = '<script>alert("unsafe")</script>'
    with app.app_context():
        html = render_template('admin_gmail_renewals.html', tracker=build(data))
    assert '<script>alert("unsafe")</script>' not in html
    assert '&lt;script&gt;' in html
    assert 'type="search"' in html
    assert '<details>' in html
    assert 'Unmeasured' in html
    assert '?key=' not in html and '?token=' not in html


def test_no_saved_token_does_not_claim_an_observed_disconnection():
    data = source()
    data['tokens'] = []
    row = build(data)['rows'][0]
    assert row['connection']['state'] == 'no_saved_connection'
    assert row['connection']['access_verified'] is False


def test_unknown_timezone_does_not_erase_message_history():
    data = source()
    data['users'][0]['timezone'] = None
    sent(data)
    row = build(data)['rows'][0]
    assert row['messages'][0]['provider_message_id'] == 'm1'
    assert row['next_plan']['hold_reason'] == 'missing_email_or_timezone'


def test_message_provider_status_and_template_identity_are_preserved():
    data = source()
    sent(data)
    data['sends'][0].update(template_version='gmail_renewal_v1', trigger='scheduled')
    data['events'] = [{'resend_message_id': 'm1', 'event_type': 'email.delivered',
                       'occurred_at': '2026-10-14T14:00:01Z'},
                      {'resend_message_id': 'm1', 'event_type': 'email.bounced',
                       'occurred_at': '2026-10-14T14:00:02Z'}]
    message = build(data)['rows'][0]['messages'][0]
    assert message['template_version'] == 'gmail_renewal_v1'
    assert message['trigger'] == 'scheduled'
    assert message['provider_delivery']['delivered_at'] == '2026-10-14T14:00:01Z'
    assert message['provider_delivery']['failure_event'] == 'email.bounced'
    assert message['provider_delivery']['status'] == 'email.bounced'
    assert message['provider_delivery']['event_counts'] == {'email.delivered': 1, 'email.bounced': 1}


def test_close_authenticated_deadline_is_a_review_bucket_not_disconnection():
    data = source()
    data['cycles'] = [{'user_id': 'u1', 'expiry_date': '2026-10-28',
                       'notice_received_at': '2026-10-01T12:00:00Z'}]
    row = build(data)['rows'][0]
    assert row['help']['priority'] == 'review'
    assert row['help']['reason'] == 'Authenticated Google deadline is close; check the consent result.'
    assert row['connection']['state'] == 'tokens_present_access_unknown'


def test_select_only_loader_all_accounts_matches_sender_entitlement_and_plan(tmp_path, monkeypatch):
    from database import Database
    from gmail_renewal_customer_tracker import load_customer_tracker_source, build_customer_tracker
    import gmail_renewal_outreach as sender
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = Database(db_path=str(tmp_path / 'tracker.db'))
    uid = db.create_user('synthetic@example.com', 'google-synthetic')
    inactive = db.create_user('inactive@example.com', 'google-inactive')
    db.upsert_user_tokens(uid, 'TEST-ACCESS-SECRET', 'TEST-REFRESH-SECRET')
    db.insert_lifecycle_send(id='test-send', user_id=uid, campaign='gmail_renewal',
        step='email_1', episode_id='2026-11-10', send_status='sent',
        provider_message_id='synthetic-provider', created_at='2026-10-14T14:00:00Z')
    with db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1, stripe_subscription_id='sub_synthetic', created_at='2026-05-10T12:00:00Z'")
        conn.execute("UPDATE users SET is_active=0,reauth_required_at='2026-10-20T12:00:00Z' WHERE id=?", (inactive,))
        conn.execute("INSERT INTO digest_history(user_id,sent_at,resend_message_id) VALUES(?, ?, ?)",
                     (uid, '2026-10-25T12:00:00Z', 'synthetic-brief'))
        conn.execute("INSERT INTO email_events(event_type,resend_message_id,user_id,occurred_at) VALUES('email.delivered',?,?,'2026-10-25T12:00:01Z')",
                     ('synthetic-brief', uid))
    queries = []
    from contextlib import contextmanager
    @contextmanager
    def read_only_connection():
        import sqlite3
        conn = sqlite3.connect(f'file:{db.db_path}?mode=ro', uri=True)
        conn.execute('PRAGMA query_only=ON')
        conn.set_trace_callback(queries.append)
        try:
            yield conn
        finally:
            conn.close()
    from types import SimpleNamespace
    snapshot = load_customer_tracker_source(SimpleNamespace(_connection=read_only_connection))
    assert len([q for q in queries if q.lstrip().upper().startswith('SELECT')]) == 8
    assert all(q.lstrip().upper().startswith(('SELECT', 'BEGIN')) for q in queries)
    assert 'TEST-ACCESS-SECRET' not in json.dumps(snapshot)
    assert 'TEST-REFRESH-SECRET' not in json.dumps(snapshot)
    actual = {r['user_id']: r for r in build_customer_tracker(snapshot, now=NOW)['rows']}
    for account in (uid, inactive):
        assert actual[account]['service']['eligible_for_outreach'] == db.has_continuing_service_for_outreach(account)
    assert actual[inactive]['help']['priority'] == 'urgent'
    plan = actual[uid]['next_plan']
    preview = sender.preview_renewal_sends(db, plan['local_send_at'][:10], now=NOW)
    expected = next(r for r in preview if r['user_id'] == uid)
    assert plan['stage'] == expected['stage']
    assert plan['hold_reason'] == expected['hold_reason']
    assert plan['local_send_at'] == expected['local_send_at']


def test_plan_keeps_current_send_window_available(monkeypatch):
    from gmail_renewal_customer_tracker import build_customer_tracker
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    row = build_customer_tracker(source(), now=datetime(2026, 10, 26, 14, 5, tzinfo=timezone.utc))['rows'][0]
    assert row['next_plan']['local_send_at'] == '2026-10-26T10:00:00-04:00'


def test_provider_missing_timestamp_does_not_erase_customer():
    data = source()
    sent(data)
    data['events'] = [{'resend_message_id': 'm1', 'event_type': 'email.delivered'},
                      {'resend_message_id': 'm1', 'event_type': 'email.delivered',
                       'occurred_at': '2026-10-14T14:00:01Z'}]
    row = build(data)['rows'][0]
    assert row['messages'][0]['provider_delivery']['delivered_at'] == '2026-10-14T14:00:01Z'
