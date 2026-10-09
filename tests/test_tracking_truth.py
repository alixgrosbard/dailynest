"""Ad and signup tracking tells the truth (tracking card, 2026-10-09).

What the counter-audit proved from code, each pinned here as behaviour:

  1. Meta Lead fired on EVERY Google sign-in, returning customers included,
     and never on the email door. Now: a new account only, both doors, with
     a stable per-account eventID.
  2. InitiateCheckout fired on the homepage button click and again on every
     refresh of the plan screen. Now: once per account, on the plan screen.
  3. The no-card trial path sent Meta nothing. Now: CompleteRegistration and
     StartTrial at its finish line, once.
  4. A link straight to the kids page dropped its ad tags, and the search
     term and Google / Meta click ids were never saved. Now captured on the
     kids page and the email door and written onto the new account.
  5. utm_source=ig showed up as its own "Ig" bucket. Now a paid Instagram
     tag is Meta Ads and an untagged-medium one is Organic Social.
  6. Stripe saw only the user id and cohort. Now the subscription carries
     the ad tags too.

Nothing here sends mail, calls Google, Stripe or Meta.
"""
import pytest

import funnel_events
import signup_link


CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


@pytest.fixture(autouse=True)
def _clean(app, monkeypatch):
    signup_link.reset_signup_rate_limits()
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    monkeypatch.delenv('SIGNUP_V2', raising=False)
    yield
    signup_link.reset_signup_rate_limits()


@pytest.fixture
def quiet(monkeypatch):
    """No background digests, no mail."""
    import web_server
    import email_service
    monkeypatch.setattr(web_server, '_fire_first_digest_async',
                        lambda *a, **kw: None)
    monkeypatch.setattr(email_service, 'send_connect_link_email',
                        lambda *a, **kw: None)
    monkeypatch.setattr(email_service, 'send_email', lambda *a, **kw: None)


@pytest.fixture
def google_returns(monkeypatch):
    """Finish a REAL OAuth callback without touching Google (same harness as
    test_adopted_account_first_digest.py)."""
    import requests
    import auth

    state = {'info': {}}

    class _TokenResponse:
        status_code = 200
        text = ''

        @staticmethod
        def json():
            return {'access_token': 'a', 'refresh_token': 'r',
                    'expires_in': 3600,
                    'scope': 'https://www.googleapis.com/auth/gmail.readonly'}

    class _UserInfoService:
        def userinfo(self):
            return self

        def get(self):
            return self

        def execute(self):
            return state['info']

    monkeypatch.setattr(requests, 'post', lambda *a, **kw: _TokenResponse())
    monkeypatch.setattr(auth, 'get_google_client_config',
                        lambda: {'web': {'client_id': 'c',
                                         'client_secret': 's'}})
    monkeypatch.setattr(auth, 'build', lambda *a, **kw: _UserInfoService())

    def _complete(client, google_id, email, name='Parent'):
        state['info'] = {'id': google_id, 'email': email, 'name': name}
        with client.session_transaction() as s:
            s['oauth_state'] = 'state-token'
        return client.get('/auth/callback?code=code&state=state-token')

    return _complete


def _queued(client):
    with client.session_transaction() as s:
        return list(s.get('fb_events') or [])


def _names(queued):
    return [e['name'] if isinstance(e, dict) else e for e in queued]


# ------------------------------------------------------------ 1. Lead

class TestLeadMeansANewAccount:
    def test_new_google_signup_is_one_lead_with_a_stable_id(
            self, client, google_returns, quiet):
        google_returns(client, 'g-new-1', 'new1@example.com')
        from database import Database
        uid = Database().get_user_by_email('new1@example.com')['id']
        leads = [e for e in _queued(client)
                 if isinstance(e, dict) and e['name'] == 'Lead']
        assert leads == [{'name': 'Lead', 'event_id': f'lead-{uid}'}]

    def test_returning_customer_signing_in_is_not_a_lead(
            self, client, google_returns, quiet):
        from database import Database
        db = Database()
        uid = db.create_user('back@example.com', 'g-back-1', 'Back')
        db.update_user(uid, onboarding_complete=1)
        google_returns(client, 'g-back-1', 'back@example.com')
        assert 'Lead' not in _names(_queued(client))

    def test_email_door_counts_a_new_account_as_a_lead(self, client, quiet):
        client.post('/start', data={'email': 'door@example.com'},
                    headers={'User-Agent': CHROME})
        from database import Database
        uid = Database().get_user_by_email('door@example.com')['id']
        assert {'name': 'Lead', 'event_id': f'lead-{uid}'} in _queued(client)

    def test_email_door_existing_address_is_not_a_lead(self, client, quiet):
        from database import Database
        db = Database()
        uid = db.create_user('member2@example.com', 'g-m2', 'M')
        db.update_user(uid, onboarding_complete=1)
        client.post('/start', data={'email': 'member2@example.com'},
                    headers={'User-Agent': CHROME})
        assert 'Lead' not in _names(_queued(client))


# ------------------------------------------------- 2. InitiateCheckout

class TestCheckoutIsCountedOnce:
    def _onboarding_user(self, client):
        from database import Database
        db = Database()
        uid = db.create_user('plan@example.com', 'g-plan-1', 'Plan')
        with client.session_transaction() as s:
            s['user_id'] = uid
            s['email'] = 'plan@example.com'
        return uid

    def test_plan_screen_counts_once_across_refreshes(self, client, quiet):
        uid = self._onboarding_user(client)
        r = client.get('/onboard/plan', headers={'User-Agent': CHROME})
        assert r.status_code == 200
        body = r.get_data(as_text=True)
        # base.html fires the queued event on this very render.
        assert 'fbq(\'track\', "InitiateCheckout", {}, ' \
            f'{{eventID: "ic-{uid}"}})' in body
        again = client.get('/onboard/plan', headers={'User-Agent': CHROME})
        assert '"InitiateCheckout"' not in again.get_data(as_text=True)

    def test_homepage_button_is_not_a_checkout(self, client):
        body = client.get('/').get_data(as_text=True)
        assert "fbq('track', 'InitiateCheckout')" not in body


# ------------------------------------------------- 3. no-card finish line

class TestNoCardFinishTellsMeta:
    def test_helper_queues_registration_and_trial_once(self):
        sess = {}
        funnel_events.queue_trial_started(sess, 'u1', True)
        funnel_events.queue_trial_started(sess, 'u1', True)
        assert sess['fb_events'] == [
            {'name': 'CompleteRegistration', 'event_id': 'reg-u1'},
            {'name': 'StartTrial', 'event_id': 'trial-u1'},
        ]

    def test_no_trial_now_sends_registration_only(self):
        sess = {}
        funnel_events.queue_trial_started(sess, 'u1', False)
        assert _names(sess['fb_events']) == ['CompleteRegistration']

    def test_card_path_keeps_the_stripe_session_id(self):
        sess = {}
        funnel_events.queue_trial_started(
            sess, 'u1', True, start_trial_event_id='cs_test_123')
        assert {'name': 'StartTrial', 'event_id': 'cs_test_123'} \
            in sess['fb_events']

    def test_both_no_card_finish_lines_call_the_helper(self):
        import inspect
        import web_server
        src = inspect.getsource(web_server)
        assert src.count('funnel_events.queue_trial_started(') >= 4

    def test_queue_never_raises(self):
        class Broken(dict):
            def get(self, *a, **kw):
                raise RuntimeError('session gone')
        assert funnel_events.queue(Broken(), 'Lead', 'u1') is False


# ------------------------------------------------- 4. ad tags survive

class TestAdTagsSurvive:
    def test_direct_kids_link_keeps_tags_and_click_ids(self, client):
        client.get('/onboard/kids?utm_source=meta&utm_medium=cpc'
                   '&utm_campaign=fall&utm_term=school+email'
                   '&gclid=GCLID123&fbclid=FBCLID456',
                   headers={'User-Agent': CHROME})
        with client.session_transaction() as s:
            assert s['utm_source'] == 'meta'
            assert s['utm_term'] == 'school email'
            assert s['gclid'] == 'GCLID123'
            assert s['fbclid'] == 'FBCLID456'
            assert s['landing_path'] == '/onboard/kids'

    def test_internal_hop_does_not_overwrite_the_outside_referrer(
            self, client):
        client.get('/?utm_source=google',
                   headers={'User-Agent': CHROME,
                            'Referer': 'https://www.google.com/'})
        client.get('/onboard/kids',
                   headers={'User-Agent': CHROME,
                            'Referer': 'http://localhost/'})
        with client.session_transaction() as s:
            assert s['referer_url'] == 'https://www.google.com/'

    def test_new_account_stores_term_and_click_ids(
            self, client, google_returns, quiet):
        client.get('/?utm_source=google&utm_term=kid+email&gclid=G9',
                   headers={'User-Agent': CHROME})
        google_returns(client, 'g-tags-1', 'tags@example.com')
        from database import Database
        u = Database().get_user_by_email('tags@example.com')
        assert u['utm_source'] == 'google'
        assert u['utm_term'] == 'kid email'
        assert u['gclid'] == 'G9'

    def test_email_door_stores_click_ids(self, client, quiet):
        client.get('/?utm_source=meta&fbclid=FB1',
                   headers={'User-Agent': CHROME})
        client.post('/start', data={'email': 'tags2@example.com'},
                    headers={'User-Agent': CHROME})
        from database import Database
        u = Database().get_user_by_email('tags2@example.com')
        assert u['fbclid'] == 'FB1'

    def test_error_page_keeps_click_ids(self, app):
        import web_server
        from flask import session
        with app.test_request_context('/onboard/kids'):
            session.update({'gclid': 'G1', 'fbclid': 'F1', 'oauth_state': 'x'})
            web_server.internal_error(RuntimeError('boom'))
            kept = dict(session)
        assert kept == {'gclid': 'G1', 'fbclid': 'F1'}


# ------------------------------------------------- 5. source labels

class TestSourceLabels:
    @pytest.mark.parametrize('src,medium,bucket', [
        ('ig', 'cpc', 'Meta Ads'),
        ('instagram', 'paid_social', 'Meta Ads'),
        ('fb', 'paid', 'Meta Ads'),
        ('ig', '', 'Organic Social'),
        ('ig', 'creator', 'Organic Social'),
        ('instagram', '', 'Organic Social'),
        ('meta', '', 'Meta Ads'),
        ('google', 'cpc', 'Google Ads'),
    ])
    def test_buckets(self, src, medium, bucket):
        import web_server
        got, _ = web_server._acquisition_bucket(
            {'utm_source': src, 'utm_medium': medium,
             'utm_campaign': 'c'}, {})
        assert got == bucket

    def test_untagged_google_click_is_google_ads(self):
        import web_server
        got, _ = web_server._acquisition_bucket({'gclid': 'G1'}, {})
        assert got == 'Google Ads'


# ------------------------------------------------- 6. Stripe metadata

class TestStripeSeesTheTags:
    def test_attribution_metadata_from_the_account(self):
        import billing
        from database import Database
        db = Database()
        uid = db.create_user('stripe@example.com', 'g-stripe', 'S',
                             utm_source='meta', utm_campaign='fall',
                             utm_term='x', fbclid='F' * 600)
        meta = billing._attribution_metadata(uid)
        assert meta['utm_source'] == 'meta'
        assert meta['utm_campaign'] == 'fall'
        assert meta['utm_term'] == 'x'
        assert len(meta['fbclid']) == 500
        assert 'gclid' not in meta

    def test_attribution_metadata_never_breaks_checkout(self, monkeypatch):
        import billing
        import database

        def boom(*a, **kw):
            raise RuntimeError('db down')
        monkeypatch.setattr(database.Database, 'get_user', boom)
        assert billing._attribution_metadata('u1') == {}


# ------------------------------------------------- review follow-ups

class TestReviewFollowUps:
    def test_adopted_email_door_account_is_not_a_second_lead(
            self, client, google_returns, quiet):
        """/start already counted her; signing in with Google later is the
        same lead, not a new one."""
        from database import Database
        db = Database()
        uid = db.create_user('adopt@example.com', 'pending:adopt@example.com',
                             'Adopt')
        google_returns(client, 'g-adopt-1', 'adopt@example.com')
        assert Database().get_user(uid)['google_id'] == 'g-adopt-1'
        assert 'Lead' not in _names(_queued(client))

    def test_registration_is_once_per_account(self):
        sess = {}
        funnel_events.queue_trial_started(sess, 'u1', False)
        sess['fb_events'] = []  # drained by a render
        funnel_events.queue_trial_started(sess, 'u1', False)
        assert sess['fb_events'] == []

    def test_capi_start_trial_skipped_for_no_card_subject_adding_a_card(
            self, monkeypatch):
        import billing
        import trial_experiment

        class Db:
            def get_trial_experiment_log(self, uid):
                return {'trial_started_at': '2026-10-01 10:00:00'}
        user = {'id': 'u1', 'trial_card_arm': trial_experiment.ARM_NO_CARD}
        assert billing._no_card_trial_already_started(Db(), user) is True
        assert billing._no_card_trial_already_started(
            Db(), {'id': 'u2', 'trial_card_arm': 'card'}) is False

        class Empty:
            def get_trial_experiment_log(self, uid):
                return {}
        assert billing._no_card_trial_already_started(Empty(), user) is False

    def test_click_ids_are_capped_for_the_cookie(self, client):
        client.get('/onboard/kids?gclid=' + 'G' * 900,
                   headers={'User-Agent': CHROME})
        with client.session_transaction() as s:
            assert len(s['gclid']) == 255
