"""Kids, then Gmail. Search Start never hops to accounts.google.com first.

Why live was Gmail-first: PR 77 (commit 6bdabbe, 2026-08-20) sent Chrome
and Safari Start buttons to /auth/google so ads would not wait on an
email. The July 31 email-first work (ad0c594) put Google last, but only
after a typed address — and only while SIGNUP_LINK_CONNECT chose the
homepage door. PR 77 undid that door for Search. Kids always sat behind
@login_required, so the kid form never painted without Google.

These tests pin the intended funnel: Start → name/school/grade → Connect
Gmail. Email-magic-link is not the Search door. Purchase stays on Stripe
success.
"""
import pytest

import kids_first


CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
INSTAGRAM_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5_1; en_US)"
)
INSTAGRAM_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; SM-S918B; wv) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Version/4.0 Chrome/119.0.6045.163 Mobile "
    "Safari/537.36 Instagram 309.1.0.41.113 Android"
)


@pytest.fixture(autouse=True)
def _session_cookie_on_localhost(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


def _body(resp):
    return resp.get_data(as_text=True)


def _add_emma(client):
    return client.post('/onboard/kids', data={
        'name': 'Emma',
        'school': 'PS 234',
        'grade': '2',
        'action': 'add',
    }, headers={'User-Agent': CHROME})


class TestKidsFirstDoor:
    def test_logged_out_kids_form_is_public(self, client):
        resp = client.get('/onboard/kids', headers={'User-Agent': CHROME})
        assert resp.status_code == 200
        html = _body(resp)
        assert 'name="name"' in html
        assert 'name="school"' in html
        assert 'name="grade"' in html
        assert 'Your kid' in html

    def test_school_and_grade_are_required_markers(self, client):
        html = _body(client.get('/onboard/kids'))
        assert 'name="school"' in html and 'required' in html
        assert 'name="grade"' in html

    def test_extras_are_collapsed(self, client):
        html = _body(client.get('/onboard/kids'))
        extras_at = html.index('class="kid-extras"')
        nick_at = html.index('name="nicknames"')
        camp_at = html.index('name="program_name_0"')
        assert '<details' in html[:extras_at + 1] or '<details class="kid-extras"' in html
        assert nick_at > extras_at
        assert camp_at > extras_at
        # School and grade sit outside the fold.
        school_at = html.index('name="school"')
        grade_at = html.index('name="grade"')
        details_at = html.index('<details')
        assert school_at < details_at
        assert grade_at < details_at

    def test_logged_out_children_redirects_to_kids(self, client):
        resp = client.get('/onboard/children')
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']
        assert '/auth/login' not in resp.headers['Location']

    def test_added_flash_is_success_not_error(self, client):
        resp = _add_emma(client)
        assert resp.status_code == 302
        html = _body(client.get('/onboard/kids'))
        assert 'Added Emma.' in html
        assert 'alert alert-success' in html
        assert 'alert alert-error' not in html

    def test_success_flash_css_is_not_pink(self):
        import os
        path = os.path.join(os.path.dirname(__file__), '..',
                            'templates', 'base.html')
        src = open(path, encoding='utf-8').read()
        start = src.index('.alert-success {')
        end = src.index('}', start)
        block = src[start:end]
        assert '--good-bg' in block
        assert '--good' in block
        assert '--coral' not in block
        assert '--danger' not in block


class TestKidsStayInSession:
    def test_done_flag_alone_does_not_unlock_gmail(self):
        sess = {}
        kids_first.mark_kids_done(sess)
        assert not kids_first.kids_ready_for_gmail(sess)

    def test_one_saved_kid_unlocks_gmail(self):
        sess = {}
        kids_first.add_pending_kid(sess, {
            'name': 'Emma', 'school': 'PS 234', 'grade': 2,
        })
        assert kids_first.kids_ready_for_gmail(sess)

    def test_leftover_school_prefill_matches_the_saved_school_only(self):
        sess = {}
        kids_first.add_pending_kid(sess, {
            'name': 'Emma', 'school': 'PS 234', 'grade': 2,
        })
        blank = {'name': '', 'school': 'PS 234', 'grade': None,
                 'nicknames': [], 'programs': []}
        assert kids_first.is_leftover_school_prefill(blank, sess)
        other = dict(blank, school='Camp Vega')
        assert not kids_first.is_leftover_school_prefill(other, sess)
        named = dict(blank, name='Jack')
        assert not kids_first.is_leftover_school_prefill(named, sess)
        graded = dict(blank, grade=1)
        assert not kids_first.is_leftover_school_prefill(graded, sess)
        empty_shelf = {'name': '', 'school': 'PS 234', 'grade': None}
        assert not kids_first.is_leftover_school_prefill(empty_shelf, {})

    def test_add_then_done_keeps_kids_on_the_gmail_screen(self, client):
        _add_emma(client)
        resp = client.post('/onboard/kids', data={
            'name': '', 'school': '', 'grade': '', 'action': 'done',
        })
        assert resp.status_code == 302
        assert '/onboard/connect' in resp.headers['Location']
        assert '/auth/login' not in resp.headers['Location']
        html = _body(client.get('/onboard/connect'))
        assert 'Emma' in html
        assert 'PS 234' in html
        assert 'Continue with Google' in html
        assert 'href="/auth/google"' in html

    def test_thats_everyone_with_prefilled_school_goes_to_gmail(self, client):
        """After Emma is saved the school box still says PS 234. That's
        everyone posts that leftover, not a second kid."""
        _add_emma(client)
        html = _body(client.get('/onboard/kids'))
        assert 'value="PS 234"' in html
        resp = client.post('/onboard/kids', data={
            'name': '', 'school': 'PS 234', 'grade': '', 'action': 'done',
        })
        assert resp.status_code == 302
        assert '/onboard/connect' in resp.headers['Location']
        with client.session_transaction() as sess:
            kids = kids_first.get_pending_kids(sess)
            assert len(kids) == 1
            assert kids[0]['name'] == 'Emma'
            assert kids_first.kids_ready_for_gmail(sess)

    def test_thats_everyone_started_second_kid_stays_for_the_name(self, client):
        """A different school with no name is kid 2, not leftover prefill."""
        _add_emma(client)
        resp = client.post('/onboard/kids', data={
            'name': '', 'school': 'Camp Vega', 'grade': '', 'action': 'done',
        })
        assert resp.status_code == 200
        html = _body(resp)
        assert 'a first name' in html
        assert '/onboard/connect' not in (resp.headers.get('Location') or '')
        with client.session_transaction() as sess:
            assert len(kids_first.get_pending_kids(sess)) == 1
            assert not kids_first.kids_step_done(sess)

    def test_thats_everyone_on_the_first_kid_goes_to_gmail(self, client):
        resp = client.post('/onboard/kids', data={
            'name': 'Emma',
            'school': 'PS 234',
            'grade': '2',
            'action': 'done',
        }, headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert '/onboard/connect' in resp.headers['Location']
        html = _body(client.get('/onboard/connect'))
        assert 'Emma' in html
        assert 'Continue with Google' in html

    def test_missing_school_does_not_save(self, client):
        html = _body(client.post('/onboard/kids', data={
            'name': 'Emma', 'grade': '2', 'action': 'add',
        }))
        assert 'Emma' not in html or 'Add school' in html or 'school' in html.lower()
        with client.session_transaction() as sess:
            assert kids_first.get_pending_kids(sess) == []

    def test_gmail_deny_keeps_the_kids(self, client):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})
        resp = client.get('/auth/callback?error=access_denied')
        assert resp.status_code == 302
        loc = resp.headers['Location']
        assert '/onboard/connect' in loc
        assert '/auth/login' not in loc
        assert 'gmail_retry=1' in loc
        html = _body(client.get('/onboard/connect?show_login=1&gmail_retry=1'))
        assert 'Emma' in html
        assert 'PS 234' in html
        assert 'Continue with Google' in html
        assert '/start' not in loc

    def test_missing_gmail_scope_keeps_the_kids(self, client, monkeypatch):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})

        def _boom(_args):
            raise ValueError(
                "Google didn't grant all required permissions. "
                "Please try again and make sure to click 'Allow' on all permissions."
            )

        monkeypatch.setattr('web_server.handle_oauth_callback', _boom)
        resp = client.get('/auth/callback?code=x&state=y')
        assert resp.status_code == 302
        assert '/onboard/connect' in resp.headers['Location']
        assert '/auth/login' not in resp.headers['Location']
        assert 'gmail_retry=1' in resp.headers['Location']
        html = _body(client.get(resp.headers['Location']))
        assert 'Emma' in html
        assert 'Continue with Google' in html

    def test_skip_query_stays_on_the_kid_form(self, client):
        resp = client.get('/onboard/kids?skip=1')
        assert resp.status_code == 200
        html = _body(resp)
        assert 'name="name"' in html
        assert "I'll add my kids later" not in html
        with client.session_transaction() as sess:
            assert kids_first.get_pending_kids(sess) == []
            assert not kids_first.kids_step_done(sess)
            assert not kids_first.kids_ready_for_gmail(sess)

    def test_skip_post_does_not_open_gmail(self, client):
        resp = client.post('/onboard/kids', data={'action': 'skip'})
        assert resp.status_code == 200
        assert '/onboard/connect' not in (resp.headers.get('Location') or '')
        html = _body(resp)
        assert 'Add at least one kid' in html
        with client.session_transaction() as sess:
            assert not kids_first.kids_ready_for_gmail(sess)

    def test_empty_thats_everyone_stays_on_the_kid_form(self, client):
        resp = client.post('/onboard/kids', data={
            'name': '', 'school': '', 'grade': '', 'action': 'done',
        })
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Add at least one kid' in html
        assert 'name="name"' in html
        with client.session_transaction() as sess:
            assert kids_first.get_pending_kids(sess) == []
            assert not kids_first.kids_ready_for_gmail(sess)

    def test_public_kids_form_has_no_skip_link(self, client):
        html = _body(client.get('/onboard/kids'))
        assert "I'll add my kids later" not in html
        assert 'skip=1' not in html

    def test_connect_url_is_the_gmail_step(self, client):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})
        resp = client.get('/onboard/connect')
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Connect Gmail' in html
        assert 'Emma' in html
        assert 'Continue with Google' in html

    def test_connect_without_kids_sends_back_to_the_kid_form(self, client):
        resp = client.get('/onboard/connect')
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']

    def test_sign_in_stays_on_auth_login(self, client):
        resp = client.get('/auth/login')
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Connect your Gmail to get started' in html
        assert 'signin=1' in html
        assert 'href="/auth/google?signin=1"' in html

    def test_sign_in_google_goes_to_google_without_kids(self, client, monkeypatch):
        """A returning parent on a new phone has no cookies. Sign in
        still has to reach Google, not the kid form."""
        def _auth_url(force_consent=False, prompt_override=None):
            return 'https://accounts.google.com/o/oauth2/auth?x=1', 'st'

        monkeypatch.setattr('web_server.get_authorization_url', _auth_url)
        resp = client.get('/auth/google?signin=1', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert 'accounts.google.com' in resp.headers['Location']
        assert '/onboard/kids' not in resp.headers['Location']

    def test_connect_gmail_button_has_no_signin_skip(self, client):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})
        html = _body(client.get('/onboard/connect'))
        assert 'href="/auth/google"' in html
        assert 'signin=1' not in html

    def test_chrome_google_without_kids_goes_to_the_kid_form(self, client):
        resp = client.get('/auth/google', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']
        assert 'accounts.google.com' not in resp.headers['Location']

    def test_chrome_google_after_kids_goes_to_google(self, client, monkeypatch):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})

        def _auth_url(force_consent=False, prompt_override=None):
            return 'https://accounts.google.com/o/oauth2/auth?x=1', 'st'

        monkeypatch.setattr('web_server.get_authorization_url', _auth_url)
        resp = client.get('/auth/google', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert 'accounts.google.com' in resp.headers['Location']

    def test_logged_in_reconnect_still_goes_to_google(self, client, monkeypatch):
        def _auth_url(force_consent=False, prompt_override=None):
            return 'https://accounts.google.com/o/oauth2/auth?x=1', 'st'

        monkeypatch.setattr('web_server.get_authorization_url', _auth_url)
        with client.session_transaction() as sess:
            sess['user_id'] = 'existing-parent'
        resp = client.get('/auth/google', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert 'accounts.google.com' in resp.headers['Location']


class TestCommitAfterOauth:
    def test_commit_writes_name_school_grade(self, temp_db):
        uid = temp_db.create_user('mom@example.com', 'g-1', 'Mom')
        sess = {}
        kids_first.add_pending_kid(sess, {
            'name': 'Emma',
            'school': 'PS 234',
            'grade': 2,
            'nicknames': ['Em'],
            'programs': [{'name': 'Camp Vega', 'type': 'day_camp'}],
        })
        kids_first.mark_kids_done(sess)
        n = kids_first.commit_pending_kids(temp_db, uid, sess)
        assert n == 1
        kids = temp_db.get_user_children(uid)
        assert len(kids) == 1
        assert kids[0]['name'] == 'Emma'
        assert kids[0]['school'] == 'PS 234'
        assert kids[0]['grade'] == 2
        assert sess.get(kids_first.PENDING_KIDS_KEY) is None

    def test_new_user_with_kids_skips_the_kid_form(
            self, client, monkeypatch, temp_db):
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})

        def _ok(_args):
            uid = temp_db.create_user('new@example.com', 'g-new', 'New')
            return {
                'user_id': uid,
                'is_new_user': True,
                'onboarding_complete': False,
                'email': 'new@example.com',
            }

        monkeypatch.setattr('web_server.handle_oauth_callback', _ok)
        with client.session_transaction() as sess:
            sess['oauth_state'] = 'test'
        resp = client.get('/auth/callback?code=x&state=test')
        assert resp.status_code == 302
        assert '/onboard/schedule' in resp.headers['Location']
        assert '/onboard/children' not in resp.headers['Location']
        kids = temp_db.get_user_children(
            temp_db.get_user_by_email('new@example.com')['id'])
        assert kids[0]['name'] == 'Emma'
        assert kids[0]['school'] == 'PS 234'


class TestInAppKeepsKidsThenGmail:
    def test_instagram_kids_form_escape_reopens_kids(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        html = _body(client.get(
            '/onboard/kids', headers={'User-Agent': INSTAGRAM_ANDROID}))
        assert 'name="school"' in html
        assert 'id="inapp-escape-btn"' in html
        assert '/onboard/kids' in html
        assert 'intent://' in html

    def test_instagram_login_after_kids_shows_google(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})
        html = _body(client.get(
            '/onboard/connect', headers={'User-Agent': INSTAGRAM_IOS}))
        assert 'Emma' in html
        assert 'Continue with Google' in html
        assert 'Open this in your browser' in html
        assert 'Google inside Instagram' in html
        login = client.get('/auth/login', headers={'User-Agent': INSTAGRAM_IOS})
        assert login.status_code == 302
        assert '/onboard/connect' in login.headers['Location']

    def test_instagram_connect_escape_reopens_connect(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        _add_emma(client)
        client.post('/onboard/kids', data={'action': 'done'})
        html = _body(client.get(
            '/onboard/connect', headers={'User-Agent': INSTAGRAM_ANDROID}))
        assert 'id="inapp-escape-btn"' in html
        assert '/onboard/connect' in html
        assert 'intent://' in html

    def test_handoff_token_restores_kids(self, client):
        import inapp_browser
        sess = {}
        kids_first.add_pending_kid(sess, {
            'name': 'Emma', 'school': 'PS 234', 'grade': 2,
        })
        token = inapp_browser.mint_sms_token(
            {'_pending_kids': kids_first.get_pending_kids(sess),
             inapp_browser.MARKER: '1'})
        resp = client.get(f'/onboard/kids?dnh=1&ht={token}')
        assert resp.status_code == 200
        assert 'Emma' in _body(resp)


class TestPurchaseStaysOnStripe:
    def test_gmail_connect_is_still_lead_not_purchase(self):
        import os
        root = os.path.join(os.path.dirname(__file__), '..')
        with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as fh:
            src = fh.read()
        oauth = src.split("elif result['is_new_user']:")[1].split(
            "elif not result['onboarding_complete']:")[0]
        assert "_queue_gads_event('lead')" in oauth
        assert "_queue_gads_event('purchase')" not in oauth
