"""Timing, consent proof, and duplicate safety for automatic renewal mail."""

from datetime import date, datetime, timezone

import pytest
import gmail_renewal_outreach as outreach


@pytest.fixture(autouse=True)
def metadata_fake_reservation(monkeypatch):
    # Timing/copy unit fixtures have no SQL connection. Real-DB concurrency and
    # integrated writer reservation behavior live in test_gmail_access_delivery.
    import gmail_access_delivery as delivery
    claim, finish = delivery.claim_access_send, delivery.finish_access_send
    monkeypatch.setattr(delivery, 'claim_access_send', lambda db, **kw:
        {'id': 'unit-reservation'} if isinstance(db, FakeDB) else claim(db, **kw))
    monkeypatch.setattr(delivery, 'finish_access_send', lambda db, *a, **kw:
        True if isinstance(db, FakeDB) else finish(db, *a, **kw))


class FakeDB:
    def __init__(self):
        self.user = {
            'id': 'u1', 'email': 'parent@example.com', 'display_name': 'Taylor Parent',
            'timezone': 'America/New_York', 'created_at': '2026-05-10T12:00:00',
            'is_active': 1, 'onboarding_complete': 1, 'google_id': 'google-u1',
            'email_unsubscribed_at': None, 'reauth_required_at': None,
            'digests_stopped_at': None,
        }
        self.cycle = None
        self.outreach = None
        self.sends = {}
        self.claims = 0
        self.latest_reconnect = None
        self.suppressed = False
        self.app_state = {}

    def get_app_state(self, key):
        return self.app_state.get(key)

    def set_app_state(self, key, value):
        self.app_state[key] = value

    def get_latest_reconnect_send(self, user_id):
        return self.latest_reconnect

    def get_active_users(self):
        return [self.user]

    def get_user(self, user_id):
        return self.user if user_id == 'u1' else None

    def list_gmail_renewal_cycles(self):
        return [self.cycle] if self.cycle else []

    def get_gmail_renewal_cycle(self, user_id, expiry):
        return self.cycle if self.cycle and self.cycle['expiry_date'] == expiry else None

    def get_gmail_renewal_outreach(self, user_id, expiry):
        return self.outreach if self.outreach and self.outreach['expiry_date'] == expiry else None

    def create_gmail_renewal_outreach(self, user_id, expiry):
        self.outreach = self.outreach or {'expiry_date': expiry, 'consent_completed_at': None}
        return True

    def get_lifecycle_send(self, user_id, campaign, step, episode):
        return self.sends.get((step, episode))

    def insert_lifecycle_send(self, **kwargs):
        key = kwargs['step'], kwargs['episode_id']
        if key in self.sends:
            return False
        self.claims += 1
        self.sends[key] = {'send_status': kwargs['send_status'],
                           'provider_message_id': kwargs.get('provider_message_id'),
                           'created_at': kwargs.get('created_at')}
        return True

    def update_lifecycle_send_status(self, user_id, campaign, step, episode,
                                     status, provider_message_id=None,
                                     expected_created_at=None):
        self.sends[(step, episode)].update(send_status=status,
                                           provider_message_id=provider_message_id)
        return True

    def is_email_suppressed(self, email):
        return self.suppressed

    def get_user_tokens(self, user_id):
        return {'refresh_token': 'encrypted-refresh'}

    def has_continuing_service_for_outreach(self, user_id):
        return True

    def get_last_delivered_digest_snapshot(self, user_id):
        return {'sent_at': '2026-10-13T12:00:00+00:00'}

    def gmail_renewal_engagement(self, user_id, expiry, **kwargs):
        return {'opened': False, 'clicked': bool((self.outreach or {}).get('link_opened_at'))}

    def get_user_children(self, user_id):
        return [{'name': 'Maya'}]


def test_first_send_is_local_10am_and_never_repeated(monkeypatch):
    import email_service

    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB()
    sent = []
    monkeypatch.setattr(email_service, 'send_customer_email',
                        lambda **kwargs: sent.append(kwargs) or {'id': 'msg1'})
    at_0959 = datetime(2026, 10, 14, 13, 59, tzinfo=timezone.utc)
    at_1000 = datetime(2026, 10, 14, 14, 0, tzinfo=timezone.utc)
    assert outreach.send_due_renewals(db, now=at_0959)['sent'] == 0
    assert outreach.send_due_renewals(db, now=at_1000)['sent'] == 1
    assert outreach.send_due_renewals(db, now=at_1000)['sent'] == 0
    assert db.claims == 1
    assert len(sent) == 1
    assert sent[0]['to'] == 'parent@example.com'
    assert 'Maya' in sent[0]['text_body']
    assert 'Button not working? Tap here' in sent[0]['text_body']


def test_click_is_not_renewal_and_followups_need_approval(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    db.outreach = {'expiry_date': '2026-11-10', 'link_opened_at': '2026-10-14',
                   'consent_completed_at': None}
    db.sends[('email_1', '2026-11-10')] = {'send_status': 'sent',
        'provider_message_id': 'msg1', 'created_at': '2026-10-14T14:00:00+00:00'}
    rows = outreach.preview_renewal_sends(db, date(2026, 10, 28),
        now=datetime(2026, 10, 28, 13, 0, tzinfo=timezone.utc))
    assert len(rows) == 1
    assert rows[0]['stage'] == 2
    assert rows[0]['clicked'] is True
    assert rows[0]['fresh_google_consent'] is False
    assert rows[0]['status'] == 'held'
    assert rows[0]['hold_reason'] == 'copy_not_approved'

    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    assert outreach.preview_renewal_sends(db, date(2026, 10, 28),
        now=datetime(2026, 10, 28, 13, 0, tzinfo=timezone.utc))[0]['status'] == 'planned'
    db.outreach['consent_completed_at'] = '2026-10-27T14:00:00'
    assert outreach.preview_renewal_sends(db, date(2026, 10, 28),
        now=datetime(2026, 10, 28, 13, 0, tzinfo=timezone.utc))[0]['hold_reason'] == 'renewal_completed'


def _sent(db, stage, at, expiry='2026-11-10'):
    db.sends[(f'email_{stage}', expiry)] = {'send_status': 'sent',
        'provider_message_id': f'msg{stage}', 'created_at': at}


def test_missed_and_expired_estimated_first_emails_remain_due(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    for signup in ('2026-05-07T12:00:00', '2026-04-15T12:00:00'):
        db = FakeDB()
        db.user['created_at'] = signup
        rows = outreach.preview_renewal_sends(db, date(2026, 10, 20),
            now=datetime(2026, 10, 20, 13, tzinfo=timezone.utc))
        assert len(rows) == 1
        assert rows[0]['stage'] == 1 and rows[0]['status'] == 'planned'
        assert rows[0]['deadline_source'] == 'signup_estimate'
        assert outreach.preview_renewal_sends(db, date(2026, 10, 24)) == []


def test_followups_use_actual_first_send_and_skip_second_when_too_close(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_3_APPROVED', '1')
    db = FakeDB()
    _sent(db, 1, '2026-10-20T14:00:00Z')
    # Deadline Nov 10: the second goes about two weeks before it (Oct 27),
    # not 14 days after the first (Alix 2026-11-01: fix the 14-day rule).
    assert outreach.preview_renewal_sends(db, date(2026, 10, 26)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 10, 27))[0]['stage'] == 2
    # A first email twelve days out still gets a second three days later
    # (Nov 2), with the final two days before the deadline (Nov 6).
    db.sends.clear()
    _sent(db, 1, '2026-10-29T15:00:00Z')
    assert outreach.preview_renewal_sends(db, date(2026, 10, 30)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 2))[0]['stage'] == 2
    db.sends.clear()
    # A late first email has no room for the second plus final reminder.
    _sent(db, 1, '2026-11-05T15:00:00Z')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 5)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 6)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 9))[0]['stage'] == 3
    _sent(db, 3, '2026-11-09T15:00:00Z')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 9)) == []


def test_ambiguous_earlier_stage_blocks_later_stage(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_3_APPROVED', '1')
    db = FakeDB()
    _sent(db, 1, '2026-10-14T14:00:00Z')
    db.sends[('email_2', '2026-11-10')] = {'send_status': 'unknown'}
    row = outreach.preview_renewal_sends(db, date(2026, 11, 9))[0]
    assert row['stage'] == 3 and row['hold_reason'] == 'send_needs_review'


def test_expired_estimate_gets_spaced_non_countdown_followups_then_stops(monkeypatch):
    from email_service import build_gmail_renewal_outreach_email
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_3_APPROVED', '1')
    monkeypatch.setenv('SECRET_KEY', 'expired-estimate-test')
    db = FakeDB()
    db.user['created_at'] = '2026-04-10T12:00:00Z'
    _sent(db, 1, '2026-10-08T14:00:00Z', expiry='2026-10-10')
    assert outreach.preview_renewal_sends(db, date(2026, 10, 9)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 10, 14)) == []
    # An overdue estimate's follow-ups are a week apart (was two).
    row = outreach.preview_renewal_sends(db, date(2026, 10, 15))[0]
    assert row['stage'] == 2 and row['status'] == 'planned'
    _sent(db, 2, '2026-10-15T14:00:00Z', expiry='2026-10-10')
    assert outreach.preview_renewal_sends(db, date(2026, 10, 21)) == []
    row = outreach.preview_renewal_sends(db, date(2026, 10, 22))[0]
    assert row['stage'] == 3 and row['status'] == 'planned'
    for stage in (2, 3):
        message = build_gmail_renewal_outreach_email('u1', stage, 'Taylor', 'Maya',
            '2026-10-10', deadline_unknown=True)
        assert 'Already confirmed with Google?' in message['text']
        assert 'deadline' not in message['text']
        assert 'before it ends' not in message['text']
        assert 'could stop soon' not in message['subject']
    _sent(db, 3, '2026-11-05T15:00:00Z', expiry='2026-10-10')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 6)) == []
    assert outreach.renewal_risk_roster(db,
        now=datetime(2026, 11, 6, 13, tzinfo=timezone.utc))[0]['hold_reason'] == 'personal_help_needed'


def test_risk_roster_keeps_recovery_suppression_and_unknown_deadlines_visible(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    db.user['created_at'] = '2026-04-15T12:00:00'
    db.user['reauth_required_at'] = '2026-10-15'
    row = outreach.renewal_risk_roster(db, now=datetime(2026, 10, 20, 13, tzinfo=timezone.utc))[0]
    assert row['deadline_source'] == 'recovery'
    assert row['status'] == 'planned'
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['status'] == 'planned'
    db.user['reauth_required_at'] = None
    # A marketing opt-out no longer holds the access warning (Alix
    # 2026-11-01: it is a service notice); a suppressed ADDRESS still does.
    db.user['email_unsubscribed_at'] = '2026-09-01'
    assert outreach.renewal_risk_roster(db)[0]['hold_reason'] != 'opted_out_or_suppressed'
    db.suppressed = True
    assert outreach.renewal_risk_roster(db)[0]['hold_reason'] == 'opted_out_or_suppressed'
    db.suppressed = False
    db.user['created_at'] = None
    assert outreach.renewal_risk_roster(db)[0]['hold_reason'] == 'deadline_unknown'
    db.user['google_id'] = 'pending:waitlist'
    assert outreach.renewal_risk_roster(db) == []


def test_explicit_non_gmail_waitlist_never_gets_renewal_mail(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    db.user['google_id'] = 'pending:non-gmail'
    monkeypatch.setattr(db, 'is_provider_notify_waitlisted', lambda email: True,
                        raising=False)
    row = outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]
    assert row['status'] == 'held' and row['hold_reason'] == 'non_gmail_waitlist'


def test_reported_grant_deadline_starts_new_cycle_after_old_callback(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    db.cycle = {'user_id': 'u1', 'expiry_date': '2026-11-10',
                'notice_received_at': '2026-10-12T12:00:00Z',
                'consent_completed_at': '2026-10-20T14:00:00Z'}
    grant = {'user_id': 'u1', 'google_lifetime_status': 'reported',
             'consent_completed_at': '2026-10-20T14:00:00Z',
             'estimated_next_deadline': '2027-04-20T14:00:00Z'}
    expiry, source = outreach._deadline_for(db.user, [db.cycle], date(2026, 10, 21), [grant])
    assert expiry == date(2027, 4, 20) and source == 'google_grant'
    # A subsequent real notice overrides the calculated deadline.
    db.cycle = dict(db.cycle, notice_received_at='2027-03-25T12:00:00Z',
                    expiry_date='2027-04-22', consent_completed_at=None)
    assert outreach._deadline_for(db.user, [db.cycle], date(2027, 3, 26), [grant]) == (
        date(2027, 4, 22), 'google_notice')


def test_unknown_lifetime_estimates_next_checkin_from_real_consent_not_signup(monkeypatch):
    db = FakeDB()
    grant = {'user_id': 'u1', 'google_lifetime_status': 'not_reported',
             'consent_completed_at': '2026-10-20T14:00:00Z',
             'estimated_next_deadline': None}
    assert outreach._deadline_for(db.user, [], date(2026, 10, 21), [grant]) == (
        date(2027, 4, 20), 'consent_estimate')
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setattr('gmail_renewal_tracking.grant_tracking_rows', lambda db: [grant])
    assert outreach.preview_renewal_sends(db, date(2026, 10, 21)) == []
    # First email follows the new check-in estimate, not the May signup.
    day = outreach._send_day(date(2027, 4, 20), 1)
    monkeypatch.setattr(db, 'get_last_delivered_digest_snapshot',
                        lambda uid: {'sent_at': f'{day.isoformat()}T12:00:00Z'})
    rows = outreach.preview_renewal_sends(db, day,
        now=datetime(day.year, day.month, day.day, 13, tzinfo=timezone.utc))
    assert len(rows) == 1 and rows[0]['stage'] == 1
    assert rows[0]['deadline_source'] == 'consent_estimate'
    assert rows[0]['status'] == 'planned'
    risk = outreach.renewal_risk_roster(db,
        now=datetime(day.year, day.month, day.day, 13, tzinfo=timezone.utc))[0]
    assert risk['hold_reason'] == 'grant_duration_unknown'
    assert risk['deadline_source'] == 'consent_estimate'


def test_corrected_google_deadline_does_not_repeat_first_email(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    db = FakeDB()
    _sent(db, 1, '2026-10-14T14:00:00Z', expiry='2026-11-10')
    db.cycle = {'user_id': 'u1', 'expiry_date': '2026-11-12',
                'notice_received_at': '2026-10-18T12:00:00Z'}
    def find(user_id, step, expiry_date):
        exact = db.sends.get((step, expiry_date))
        return exact or next((r for (s, _), r in db.sends.items() if s == step), None)
    monkeypatch.setattr(db, 'find_gmail_renewal_send', find, raising=False)
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20)) == []
    row = outreach.preview_renewal_sends(db, date(2026, 10, 29))[0]
    assert row['stage'] == 2 and row['status'] == 'planned'


def test_old_disconnected_customer_gets_two_separate_recovery_sends_then_help(monkeypatch):
    import email_service
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('SECRET_KEY', 'recovery-test-secret')
    db = FakeDB()
    db.user['reauth_required_at'] = '2026-07-01T14:00:00Z'
    db.user['digests_stopped_at'] = '2026-07-01T14:00:00Z'
    db.latest_reconnect = {'send_status': 'sent', 'created_at': '2026-07-08T14:00:00Z',
                           'provider_message_id': 'old-reconnect'}
    sent = []
    monkeypatch.setattr(email_service, 'send_customer_email',
                        lambda **kwargs: sent.append(kwargs) or {'id': f'msg{len(sent)}'})
    first_at = datetime(2026, 10, 20, 14, tzinfo=timezone.utc)
    assert outreach.send_due_renewals(db, now=first_at)['sent'] == 1
    assert outreach.send_due_renewals(db, now=first_at)['sent'] == 0
    assert 'has lost access' in sent[0]['text_body']
    assert 'will expire' not in sent[0]['text_body']
    assert 'ongoing access' in sent[0]['text_body']
    assert outreach.preview_renewal_sends(db, date(2026, 11, 2)) == []
    assert outreach.send_due_renewals(db, now=datetime(2026, 11, 3, 15, tzinfo=timezone.utc))['sent'] == 1
    assert outreach.preview_renewal_sends(db, date(2026, 11, 4)) == []
    row = outreach.renewal_risk_roster(db, now=datetime(2026, 11, 18, 13, tzinfo=timezone.utc))[0]
    assert row['hold_reason'] == 'personal_help_needed'
    assert row['stage'] is None and row['local_send_at'] is None
    assert len(sent) == 2


def test_recovery_respects_recent_reconnect_unknown_receipt_and_completed_callback(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    db.user['reauth_required_at'] = '2026-07-01T14:00:00Z'
    db.latest_reconnect = {'send_status': 'sent', 'created_at': '2026-10-15T14:00:00Z',
                           'provider_message_id': 'legacy-confirmed'}
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20)) == []
    row = outreach.preview_renewal_sends(db, date(2026, 10, 29))[0]
    assert row['stage'] == 1 and row['deadline_source'] == 'recovery'
    db.latest_reconnect = {'send_status': 'unknown', 'created_at': '2026-07-02T14:00:00Z'}
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['hold_reason'] == 'send_needs_review'
    for prior in ({'send_status': 'sent', 'created_at': '2026-07-02T14:00:00Z'},
                  {'send_status': 'suppressed', 'created_at': '2026-07-02T14:00:00Z'}):
        db.latest_reconnect = prior
        assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['hold_reason'] == 'send_needs_review'
    db.latest_reconnect = None
    db.outreach = {'expiry_date': '2026-07-01', 'consent_completed_at': '2026-10-19T14:00:00Z'}
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['hold_reason'] == 'renewal_completed'
    db.outreach = None
    db.user['email_unsubscribed_at'] = '2026-07-01'
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['hold_reason'] != 'opted_out_or_suppressed'
    db.suppressed = True
    assert outreach.preview_renewal_sends(db, date(2026, 10, 20))[0]['hold_reason'] == 'opted_out_or_suppressed'


def test_provider_acceptance_without_durable_receipt_is_not_counted(monkeypatch):
    import email_service

    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB()
    monkeypatch.setattr(email_service, 'send_customer_email',
                        lambda **kwargs: {'id': 'msg-accepted'})
    monkeypatch.setattr(db, 'update_lifecycle_send_status', lambda *a, **kw: False)

    result = outreach.send_due_renewals(
        db, now=datetime(2026, 10, 14, 14, 0, tzinfo=timezone.utc))

    assert result['sent'] == 0
    assert result['held'] == 1
    assert db.sends[('email_1', '2026-11-10')]['send_status'] == 'claimed'


def test_observed_and_extra_holidays_shift_earlier(monkeypatch):
    assert outreach.previous_business_day(date(2026, 10, 12)) == date(2026, 10, 9)
    monkeypatch.setenv('GMAIL_RENEWAL_NO_SEND_DATES', '2026-10-09')
    assert outreach.previous_business_day(date(2026, 10, 12)) == date(2026, 10, 8)
    monkeypatch.setenv('GMAIL_RENEWAL_NO_SEND_DATES', 'bad date')
    try:
        outreach.previous_business_day(date(2026, 10, 12))
        assert False, 'bad holiday configuration must fail closed'
    except ValueError:
        pass


def test_prior_first_email_import_verifies_provider_and_defaults_dry(monkeypatch):
    from itsdangerous import URLSafeTimedSerializer
    import requests

    monkeypatch.setenv('RESEND_API_KEY', 'test-provider-key')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    db = FakeDB()
    serializer = URLSafeTimedSerializer('test-secret', salt='gmail-renewal-v1')
    token = ''
    for n in range(1000):
        token = serializer.dumps({'user_id': 'u1', 'expiry_date': '2026-11-10',
                                  'nonce': n})
        if '-' in token:
            break
    assert '-' in token
    receipt = {
        'id': 'msg1', 'to': ['parent@example.com'],
        'from': 'DailyNest <digest@dailynest.io>',
        'subject': 'Keep your DailyNest emails coming',
        'last_event': 'delivered',
        'scheduled_at': '2026-10-14T14:00:00Z',
        'html': f'<a href="https://dailynest.io/renew-gmail/{token}">Renew</a>',
    }

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return receipt

    monkeypatch.setattr(requests, 'get', lambda *a, **kw: Response())
    kwargs = {'user_id': 'u1', 'expiry_date': '2026-11-10',
              'provider_message_id': 'msg1'}
    assert outreach.reconcile_prior_email_1(db, **kwargs)['status'] == 'verified_dry_run'
    assert db.claims == 0
    receipt['to'] = ['other@example.com']
    try:
        outreach.reconcile_prior_email_1(db, **kwargs, execute=True)
        assert False, 'wrong recipient must never be imported'
    except ValueError:
        pass
    receipt['to'] = ['parent@example.com']
    receipt['subject'] = 'Keep your daily briefing coming'
    assert outreach.reconcile_prior_email_1(db, **kwargs, execute=True)['status'] == 'recorded'
    assert db.claims == 1
    assert outreach.reconcile_prior_email_1(db, **kwargs, execute=True)['status'] == 'already_recorded'


# ---- 2026-11-01: the final never slips past the deadline, and never on a weekend

def _google_deadline(db, expiry):
    db.cycle = {'user_id': 'u1', 'expiry_date': expiry, 'notice_received_at': '2026-10-05T12:00:00Z',
                'consent_completed_at': None}


def test_sunday_deadline_gets_its_final_on_friday_not_monday(monkeypatch):
    """Emily Schiller and Jordan Kafenbaum, Google deadline Sun Nov 1 2026:
    the old rule pushed the final to Mon Nov 2, after the deadline, which
    then read as "needs review", so nothing was ever sent. Alix: "these
    emails should've sent on Thursday or Friday." Never on a weekend."""
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_3_APPROVED', '1')
    db = FakeDB()
    _google_deadline(db, '2026-11-01')
    _sent(db, 1, '2026-10-05T14:00:00Z', expiry='2026-11-01')
    _sent(db, 2, '2026-10-26T14:00:00Z', expiry='2026-11-01')
    # Deadline-2 is Fri Oct 30: the final goes Friday.
    assert outreach.preview_renewal_sends(db, date(2026, 10, 29)) == []
    row = outreach.preview_renewal_sends(db, date(2026, 10, 30))[0]
    assert (row['stage'], row['status']) == (3, 'planned')
    # Never on Saturday or Sunday.
    assert outreach.preview_renewal_sends(db, date(2026, 10, 31)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 1)) == []
    # After the deadline with no final sent: say so, do not mail a stale "soon".
    row = outreach.preview_renewal_sends(db, date(2026, 11, 2))[0]
    assert row['stage'] == 3 and row['hold_reason'] == 'deadline_passed'
    _sent(db, 3, '2026-10-30T14:00:00Z', expiry='2026-11-01')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 2)) == []


def test_final_moves_earlier_to_a_weekday_never_later(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_3_APPROVED', '1')
    db = FakeDB()
    # Monday Nov 9 deadline: deadline-2 is Saturday, so the final goes Friday Nov 6.
    _google_deadline(db, '2026-11-09')
    _sent(db, 1, '2026-10-12T14:00:00Z', expiry='2026-11-09')
    _sent(db, 2, '2026-10-26T14:00:00Z', expiry='2026-11-09')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 5)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 6))[0]['stage'] == 3
    # Second sent late (Thu Nov 5): the final goes Mon Nov 9, the deadline
    # day itself, the last weekday on or before it.
    db.sends.clear()
    _sent(db, 1, '2026-10-12T14:00:00Z', expiry='2026-11-09')
    _sent(db, 2, '2026-11-05T14:00:00Z', expiry='2026-11-09')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 6)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 9))[0]['stage'] == 3
    # Second sent on the last weekday before a Sunday deadline: it was the
    # final word; nothing more goes, and nothing reads as stuck.
    db.sends.clear()
    _google_deadline(db, '2026-11-08')
    _sent(db, 1, '2026-10-12T14:00:00Z', expiry='2026-11-08')
    _sent(db, 2, '2026-11-06T14:00:00Z', expiry='2026-11-08')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 7)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 9)) == []


def test_first_and_second_wait_for_a_weekday(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    db = FakeDB()
    _google_deadline(db, '2026-12-04')
    # Deadline-27 is Sat Nov 7: the first goes Mon Nov 9.
    assert outreach.preview_renewal_sends(db, date(2026, 11, 7)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 9))[0]['stage'] == 1
    # The second (deadline-14 = Fri Nov 20; first + 3 = Nov 12) goes Nov 20.
    _sent(db, 1, '2026-11-09T15:00:00Z', expiry='2026-12-04')
    assert outreach.preview_renewal_sends(db, date(2026, 11, 19)) == []
    assert outreach.preview_renewal_sends(db, date(2026, 11, 20))[0]['stage'] == 2


def test_a_family_we_mail_letters_to_is_served_whatever_the_billing_row_says(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    db = FakeDB()
    _google_deadline(db, '2026-11-20')
    db.has_continuing_service_for_outreach = lambda user_id: False
    row = outreach.preview_renewal_sends(db, date(2026, 10, 26))[0]
    assert row['hold_reason'] == 'service_not_active'
    roster = outreach.renewal_risk_roster(db, now=datetime(2026, 10, 26, 13, tzinfo=timezone.utc))[0]
    # The roster still names the deadline, so the hold reads as a decision, not a blank.
    assert roster['hold_reason'] == 'service_not_active' and roster['deadline'] == '2026-11-20'
    db.has_recent_ordinary_briefing = lambda user_id, days=14: True
    row = outreach.preview_renewal_sends(db, date(2026, 10, 26))[0]
    assert row['status'] == 'planned'
    _sent(db, 1, '2026-10-26T14:00:00Z', expiry='2026-11-20')
    roster = outreach.renewal_risk_roster(db, now=datetime(2026, 10, 27, 13, tzinfo=timezone.utc))[0]
    assert roster['sent_days'] == {1: '2026-10-26'}
