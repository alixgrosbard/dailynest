"""The page that did not exist on 31 August.

One question: who gets what in the next seven days. The property that
matters is that the page and the sender cannot disagree — both must ask
the same function, so a page cannot show a list the sender would not use.
"""
from datetime import datetime, timedelta

import pytest

import lifecycle


class _DB:
    def __init__(self, users, recipients=None, sent=None, tokens=None):
        self._users = users
        self._recipients = recipients or {}
        self.sent = sent or set()
        self.tokens = tokens or {}

    def get_active_users(self):
        return list(self._users)

    def get_user_recipients(self, uid):
        return self._recipients.get(uid, [])

    def get_user_children(self, uid):
        return []

    def get_user_digest_history(self, uid, limit=1):
        return []

    def get_user_tokens(self, uid):
        return self.tokens.get(uid)

    def get_lifecycle_send(self, uid, campaign, step, episode):
        return None

    def is_provider_notify_waitlisted(self, email):
        return False


def _user(uid, email, days_old=100, **kw):
    created = (datetime(2026, 9, 8) - timedelta(days=days_old))
    u = {'id': uid, 'email': email, 'display_name': 'Sarah Jones',
         'onboarding_complete': 1, 'created_at': created.strftime('%Y-%m-%d %H:%M:%S'),
         'timezone': 'America/New_York'}
    u.update(kw)
    return u


@pytest.fixture(autouse=True)
def no_sent(monkeypatch):
    monkeypatch.setattr(lifecycle, 'already_sent',
                        lambda db, uid, c, s, e: (uid, c, s) in getattr(db, 'sent', set()))


@pytest.fixture
def sep7(monkeypatch):
    """The evening before the first Tuesday letter."""
    return datetime(2026, 9, 7, 20, 0)


def test_the_page_and_the_sender_never_disagree(sep7):
    """Not a style point. A page computed separately could show one
    audience while the sender used another, which is the whole gap."""
    users = [_user('a', 'a@x.com'), _user('b', 'b@x.com', days_old=3)]
    db = _DB(users)
    on_page = {p['email'] for p in
               lifecycle.queue_next_7_days(db, now=sep7)['letters'][0]['going_to']}
    would_send = {u['email'] for u in lifecycle.announcement_recipients(
        db, 'dashboard', now=datetime(2026, 9, 8))}
    assert on_page == would_send


def test_names_who_is_left_out_and_why(sep7):
    users = [
        _user('a', 'in@x.com'),
        _user('b', 'new@x.com', days_old=3),
        _user('c', 'gone@x.com', email_unsubscribed_at='2026-08-01'),
        _user('d', 'quiet@x.com', digests_stopped_at='2026-08-01'),
    ]
    letter = lifecycle.queue_next_7_days(_DB(users), now=sep7)['letters'][0]
    assert [p['email'] for p in letter['going_to']] == ['in@x.com']
    reasons = letter['not_going_to']
    assert reasons['unsubscribed']['who'] == ['gone@x.com']
    assert reasons['stopped their briefings']['who'] == ['quiet@x.com']
    joined = [r for r in reasons if 'joined' in r]
    assert joined and reasons[joined[0]]['who'] == ['new@x.com']


def test_a_switched_off_letter_is_listed_but_counted_as_zero(sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'feature_announce_enabled', lambda: False)
    q = lifecycle.queue_next_7_days(_DB([_user('a', 'a@x.com')]), now=sep7)
    letter = q['letters'][0]
    assert letter['count'] == 1
    assert letter['will_actually_send'] is False
    assert 'FEATURE_ANNOUNCE_ENABLED' in letter['blocked_by']
    assert q['people_who_will_actually_get_mail'] == 0, \
        'the headline number is people who will really be mailed'


def test_switched_on_letter_counts_toward_the_headline(sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'feature_announce_enabled', lambda: True)
    q = lifecycle.queue_next_7_days(_DB([_user('a', 'a@x.com')]), now=sep7)
    assert q['people_who_will_actually_get_mail'] == 1


def test_only_letters_inside_the_window_appear(sep7):
    """Sep 8 is in a 7-day window from Sep 7; Sep 22 is not."""
    q = lifecycle.queue_next_7_days(_DB([_user('a', 'a@x.com')]), now=sep7)
    assert [l['date'] for l in q['letters']] == ['2026-09-08']
    wide = lifecycle.queue_next_7_days(_DB([_user('a', 'a@x.com')]),
                                       now=sep7, horizon_days=30)
    assert [l['date'] for l in wide['letters']] == \
        ['2026-09-08', '2026-09-15', '2026-09-22']


def test_new_customer_letters_show_up_with_their_own_dates(sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'onboarding_lifecycle_enabled', lambda: True)
    joined = (sep7 - timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')
    u = _user('n', 'newbie@x.com', days_old=2, onboarding_completed_at=joined)
    q = lifecycle.queue_next_7_days(_DB([u]), now=sep7)
    kinds = {l['what'] for l in q['letters']}
    assert 'new customer: texting' in kinds
    assert 'new customer: household' in kinds
    texting = [l for l in q['letters'] if l['what'].endswith('texting')][0]
    assert texting['going_to'][0]['email'] == 'newbie@x.com'


def test_never_connected_queue_uses_sender_eligibility(sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'onboarding_lifecycle_enabled', lambda: True)
    pending = _user('p', 'pending@x.com', days_old=1,
                    google_id='pending:pending@x.com', onboarding_complete=1,
                    onboarding_completed_at='2026-09-07 10:00:00')
    prior = _user('r', 'prior@x.com', days_old=1,
                  google_id='google-prior', reauth_required_at='2026-09-07')

    q = lifecycle.queue_next_7_days(_DB([pending, prior]), now=sep7)

    setup = [letter for letter in q['letters']
             if letter['what'] == 'new customer: finish setup'][0]
    assert [person['email'] for person in setup['going_to']] == ['pending@x.com']


def test_setup_queue_excludes_connected_and_grandfathered_pending_rows(
        sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'onboarding_lifecycle_enabled', lambda: True)
    connected = _user('c', 'connected@x.com', days_old=1,
                      google_id='pending:connected@x.com')
    grandfathered = _user('g', 'gift@x.com', days_old=1,
                          google_id='pending:gift@x.com', grandfathered=1)

    q = lifecycle.queue_next_7_days(
        _DB([connected, grandfathered], tokens={'c': {'access_token': 'a'}}),
        now=sep7)

    assert not [letter for letter in q['letters']
                if letter['what'].startswith('new customer: finish setup')]


def test_reports_the_real_switch_states(sep7, monkeypatch):
    monkeypatch.setattr(lifecycle, 'catchup_email_enabled', lambda: False)
    q = lifecycle.queue_next_7_days(_DB([]), now=sep7)
    assert q['switches']['CRM_CATCHUP_EMAIL_ENABLED'] is False


def test_an_unreadable_customer_list_says_so_rather_than_showing_zero(sep7):
    class _Broken(_DB):
        def get_active_users(self):
            raise RuntimeError('db down')
    out = lifecycle.queue_next_7_days(_Broken([]), now=sep7)
    assert 'error' in out, 'an outage must never render as a quiet week'


def test_someone_who_got_the_welcome_never_gets_the_tour(sep7):
    """Alix 2026-09-07: the welcome IS the tour. Same words, second
    subject, a month later, is the exact thing a customer notices."""
    u = _user('w', 'welcomed@x.com', days_old=200)
    db = _DB([u], sent={('w', 'onboarding', 'onboard_1')})
    letter = lifecycle.queue_next_7_days(db, now=sep7)['letters'][0]
    assert letter['what'] == 'dashboard'
    assert letter['going_to'] == []
    assert 'welcomed@x.com' in letter['not_going_to'][
        'already got the same thing as a new customer']['who']


# ------------------------------------------------------------------ #
# HTTP door — read-only but still key-gated                           #
# ------------------------------------------------------------------ #

KEY = 'test-admin-key'


@pytest.fixture
def http_client(monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def _wire_queue(monkeypatch, captured):
    import web_server

    def fake_queue(db, now=None, horizon_days=7):
        captured['horizon'] = horizon_days
        return {
            'letters': [],
            'people_who_will_actually_get_mail': 0,
            'switches': {},
        }

    monkeypatch.setattr(lifecycle, 'queue_next_7_days', fake_queue)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: object())


def test_crm_queue_no_key_is_404(http_client):
    r = http_client.get('/admin/crm-queue?json=1')
    assert r.status_code == 404


def test_crm_queue_wrong_key_is_404(http_client):
    r = http_client.get('/admin/crm-queue?key=wrong&json=1')
    assert r.status_code == 404


def test_crm_queue_unset_admin_key_fails_closed(http_client, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    r = http_client.get(f'/admin/crm-queue?key={KEY}&json=1')
    assert r.status_code == 404


def test_crm_queue_json_matches_queue_shape(http_client, monkeypatch):
    captured = {}
    _wire_queue(monkeypatch, captured)
    r = http_client.get(f'/admin/crm-queue?key={KEY}&json=1')
    assert r.status_code == 200
    body = r.get_json()
    assert 'letters' in body
    assert captured['horizon'] == 7


def test_crm_queue_days_passed_through(http_client, monkeypatch):
    captured = {}
    _wire_queue(monkeypatch, captured)
    http_client.get(f'/admin/crm-queue?key={KEY}&json=1&days=14')
    assert captured['horizon'] == 14


def test_crm_queue_days_clamped_to_sixty(http_client, monkeypatch):
    captured = {}
    _wire_queue(monkeypatch, captured)
    http_client.get(f'/admin/crm-queue?key={KEY}&json=1&days=999')
    assert captured['horizon'] == 60


def test_crm_queue_days_zero_clamps_to_one(http_client, monkeypatch):
    captured = {}
    _wire_queue(monkeypatch, captured)
    http_client.get(f'/admin/crm-queue?key={KEY}&json=1&days=0')
    assert captured['horizon'] == 1


def test_crm_queue_junk_days_falls_back_to_seven(http_client, monkeypatch):
    captured = {}
    _wire_queue(monkeypatch, captured)
    http_client.get(f'/admin/crm-queue?key={KEY}&json=1&days=nope')
    assert captured['horizon'] == 7
