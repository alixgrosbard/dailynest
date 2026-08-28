"""Not-on-Gmail capture on the sign-in wall and FAQ.

DailyNest is Gmail-only. That honesty stays. This is the next step for
someone on Outlook/Yahoo: one email field, we'll tell them when we
support other inboxes. source=provider_notify so they do not get the
pre-launch waitlist confirmation ("as soon as DailyNest is ready").
"""
import re

import pytest

from database import Database


NOTIFY_LEAD = "Not on Gmail? Get notified when we support your provider."
THANKS = "We'll email you when we support other inboxes."


@pytest.fixture(autouse=True)
def _session_cookie_on_localhost(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


def _csrf_from(html):
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, 'csrf_token missing from page'
    return m.group(1)


class TestCaptureIsOnTheWalls:
    def test_login_has_the_field(self, client):
        html = client.get('/auth/login').get_data(as_text=True)
        assert NOTIFY_LEAD in html
        assert 'source" value="provider_notify"' in html
        assert THANKS in html

    def test_faq_has_the_field_and_stays_gmail_only(self, client):
        html = client.get('/faq').get_data(as_text=True)
        assert NOTIFY_LEAD in html
        assert 'only works with Gmail' in html
        assert 'Leave your email on this page' in html
        assert THANKS in html


class TestProviderNotifyWaitlist:
    def test_json_post_lands_in_waitlist_without_launch_email(
            self, client, monkeypatch):
        sent = []

        def fake_send(**kw):
            sent.append(kw)
            return True

        monkeypatch.setattr('email_service.send_email', fake_send)
        html = client.get('/auth/login').get_data(as_text=True)
        token = _csrf_from(html)
        resp = client.post(
            '/waitlist',
            json={
                'email': 'outlook-mom@example.com',
                'source': 'provider_notify',
                'csrf_token': token,
            },
            headers={'Accept': 'application/json'},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['ok'] is True
        assert data['new'] is True
        assert THANKS in data['message']

        rows = Database().get_all_waitlist()
        assert any(
            r['email'] == 'outlook-mom@example.com'
            and r['source'] == 'provider_notify'
            for r in rows
        )

        subjects = [s.get('subject', '') for s in sent]
        assert not any('New waitlist signup' in s for s in subjects)
        assert not any(
            "You're on the DailyNest waitlist" in s for s in subjects
        )

    def test_regular_waitlist_still_sends_confirmation(
            self, client, monkeypatch):
        sent = []

        def fake_send(**kw):
            sent.append(kw)
            return True

        monkeypatch.setattr('email_service.send_email', fake_send)
        html = client.get('/auth/login').get_data(as_text=True)
        token = _csrf_from(html)
        resp = client.post(
            '/waitlist',
            json={
                'email': 'waitlist-mom@example.com',
                'source': 'main_site',
                'csrf_token': token,
            },
            headers={'Accept': 'application/json'},
        )
        assert resp.status_code == 200
        subjects = [s.get('subject', '') for s in sent]
        assert any("You're on the DailyNest waitlist" in s for s in subjects)
