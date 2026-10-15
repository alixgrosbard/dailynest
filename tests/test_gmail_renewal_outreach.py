"""Timing, consent proof, and duplicate safety for automatic renewal mail."""

from datetime import date, datetime, timezone

import gmail_renewal_outreach as outreach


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
                           'provider_message_id': kwargs.get('provider_message_id')}
        return True

    def update_lifecycle_send_status(self, user_id, campaign, step, episode,
                                     status, provider_message_id=None,
                                     expected_created_at=None):
        self.sends[(step, episode)] = {'send_status': status,
                                       'provider_message_id': provider_message_id}
        return True

    def is_email_suppressed(self, email):
        return False

    def get_user_tokens(self, user_id):
        return {'refresh_token': 'encrypted-refresh'}

    def has_continuing_service_for_outreach(self, user_id):
        return True

    def get_last_delivered_digest_snapshot(self, user_id):
        return {'sent_at': '2026-10-13T12:00:00+00:00'}

    def gmail_renewal_engagement(self, user_id, expiry):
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
    db.sends[('email_1', '2026-11-10')] = {'send_status': 'sent'}
    rows = outreach.preview_renewal_sends(db, date(2026, 10, 27),
        now=datetime(2026, 10, 27, 13, 0, tzinfo=timezone.utc))
    assert len(rows) == 1
    assert rows[0]['stage'] == 2
    assert rows[0]['clicked'] is True
    assert rows[0]['fresh_google_consent'] is False
    assert rows[0]['status'] == 'held'
    assert rows[0]['hold_reason'] == 'copy_not_approved'

    monkeypatch.setenv('GMAIL_RENEWAL_EMAIL_2_APPROVED', '1')
    assert outreach.preview_renewal_sends(db, date(2026, 10, 27),
        now=datetime(2026, 10, 27, 13, 0, tzinfo=timezone.utc))[0]['status'] == 'planned'
    db.outreach['consent_completed_at'] = '2026-10-27T14:00:00'
    assert outreach.preview_renewal_sends(db, date(2026, 10, 27),
        now=datetime(2026, 10, 27, 13, 0, tzinfo=timezone.utc))[0]['hold_reason'] == 'renewal_completed'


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
    assert outreach.reconcile_prior_email_1(db, **kwargs, execute=True)['status'] == 'recorded'
    assert db.claims == 1
    assert outreach.reconcile_prior_email_1(db, **kwargs, execute=True)['status'] == 'already_recorded'
