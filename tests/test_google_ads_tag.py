"""Google Ads tag: base on every page, conversions only on success.

Ads currently fire on parentos.io / tryverbatim.com. dailynest.io had no
tag, so paid traffic had no conversion signal.

  Base config     templates/base.html <head>, every render
  purchase        /billing/success, fired on the dashboard that loads after
                  the Stripe redirect (not the checkout button)
  lead            Mother's Day thank-you, new Gmail connect, new /start
                  account. Returning logins and card-free trial do not
                  fire purchase. Unknown queue names are ignored.
"""
import os

import pytest


ROOT = os.path.join(os.path.dirname(__file__), '..')

AW_ID = 'AW-17802871319'
PURCHASE_SEND_TO = 'AW-17802871319/YTIxCLPox58cEJeEialC'
LEAD_SEND_TO = 'AW-17802871319/HukSCMWTgtEbEJeEialC'


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _body(resp):
    return resp.get_data(as_text=True)


class TestBaseTagOnEveryPage:
    def test_base_html_loads_gtag_and_configs_the_ads_account(self):
        src = _read('templates/base.html')
        assert f'googletagmanager.com/gtag/js?id={AW_ID}' in src
        assert f"gtag('config', '{AW_ID}')" in src

    def test_conversion_ids_only_fire_from_the_queued_event_branches(self):
        """A landing-page render must not emit purchase or lead by default.
        The send_to IDs live inside `{% if ev == ... %}` so they only
        render when the session queue says so."""
        src = _read('templates/base.html')
        assert "session.pop('gads_events'" in src
        purchase_at = src.index(PURCHASE_SEND_TO)
        lead_at = src.index(LEAD_SEND_TO)
        window = src[max(0, purchase_at - 200):purchase_at]
        assert "ev == 'purchase'" in window
        window = src[max(0, lead_at - 200):lead_at]
        assert "ev == 'lead'" in window

    def test_landing_page_has_the_base_tag_and_no_conversion(self, client):
        body = _body(client.get('/'))
        assert f'gtag/js?id={AW_ID}' in body
        assert f"gtag('config', '{AW_ID}')" in body
        assert PURCHASE_SEND_TO not in body
        assert LEAD_SEND_TO not in body

    def test_privacy_and_faq_also_carry_the_base_tag(self, client):
        for path in ('/privacy', '/faq'):
            body = _body(client.get(path))
            assert f'gtag/js?id={AW_ID}' in body, path
            assert PURCHASE_SEND_TO not in body, path
            assert LEAD_SEND_TO not in body, path


class TestQueuedConversionsFireOnce:
    @pytest.fixture(autouse=True)
    def _session_cookie_on_localhost(self, app, monkeypatch):
        """Production scopes the session cookie to .dailynest.io. The
        test client talks to localhost, so a cookie set by
        session_transaction would never come back on the next request."""
        monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)

    def test_purchase_fires_on_the_page_that_loads_then_drains(self, client):
        with client.session_transaction() as sess:
            sess['gads_events'] = ['purchase']
        first = _body(client.get('/'))
        assert PURCHASE_SEND_TO in first
        assert LEAD_SEND_TO not in first
        assert "gtag('event', 'conversion'" in first
        second = _body(client.get('/'))
        assert PURCHASE_SEND_TO not in second

    def test_lead_fires_on_the_page_that_loads_then_drains(self, client):
        with client.session_transaction() as sess:
            sess['gads_events'] = ['lead']
        first = _body(client.get('/'))
        assert LEAD_SEND_TO in first
        assert PURCHASE_SEND_TO not in first
        second = _body(client.get('/'))
        assert LEAD_SEND_TO not in second

    def test_unknown_queue_names_do_not_emit_a_conversion(self, client):
        with client.session_transaction() as sess:
            sess['gads_events'] = ['nope', 'PageView']
        body = _body(client.get('/'))
        assert PURCHASE_SEND_TO not in body
        assert LEAD_SEND_TO not in body


class TestCallSites:
    def test_purchase_is_queued_only_from_billing_success(self):
        src = _read('web_server.py')
        assert src.count("_queue_gads_event('purchase')") == 1
        # Card-free trial ends on the dashboard with no Stripe page. That
        # is not a paid subscription, so it must not share this call.
        card_free = src.split("if card_free_trial_enabled():", 1)[1][:2500]
        assert "_queue_gads_event('purchase')" not in card_free

    def test_lead_is_queued_from_the_three_signup_success_doors(self):
        src = _read('web_server.py')
        assert src.count("_queue_gads_event('lead')") == 3
        mothers = src.split("def mothers_day_lead")[1].split("def mothers_day_stop")[0]
        assert "_queue_gads_event('lead')" in mothers
        oauth = src.split("elif result['is_new_user']:")[1].split(
            "elif not result['onboarding_complete']:")[0]
        assert "_queue_gads_event('lead')" in oauth
        start = src.split("def signup_start")[1].split("def _signup_account_or_none")[0]
        assert "_queue_gads_event('lead')" in start

    def test_helper_dedupes_and_ignores_junk(self, app):
        from flask import session
        from web_server import _queue_gads_event
        with app.test_request_context('/'):
            _queue_gads_event('lead')
            _queue_gads_event('lead')
            _queue_gads_event('purchase')
            _queue_gads_event('nope')
            assert session['gads_events'] == ['lead', 'purchase']


class TestMothersDayThankYou:
    def test_capture_get_does_not_fire_lead(self, client):
        body = _body(client.get('/mothers-day'))
        assert f'gtag/js?id={AW_ID}' in body
        assert LEAD_SEND_TO not in body
        assert PURCHASE_SEND_TO not in body

    def test_successful_submit_fires_lead_on_the_thank_you(self, client, monkeypatch):
        monkeypatch.setattr('demo_funnel.send_demo_briefing', lambda *a, **k: None)
        resp = client.post('/mothers-day/lead', data={'email': 'mom@example.com'})
        assert resp.status_code == 200
        body = _body(resp)
        assert 'Your first briefing' in body
        assert LEAD_SEND_TO in body
        assert PURCHASE_SEND_TO not in body

    def test_bad_email_does_not_fire_lead(self, client):
        resp = client.post('/mothers-day/lead', data={'email': 'not-an-email'})
        assert resp.status_code == 400
        body = _body(resp)
        assert LEAD_SEND_TO not in body
        assert PURCHASE_SEND_TO not in body

    def test_thank_you_does_not_refire_on_the_next_page(self, client, monkeypatch):
        monkeypatch.setattr('demo_funnel.send_demo_briefing', lambda *a, **k: None)
        client.post('/mothers-day/lead', data={'email': 'mom@example.com'})
        later = _body(client.get('/'))
        assert LEAD_SEND_TO not in later


class TestInappHandoffDoesNotCarryTheQueue:
    def test_gads_events_are_not_in_the_escape_url(self):
        import inapp_browser as ib
        params = ib.carry_params(
            {'gads_events': ['lead', 'purchase'], 'fb_events': ['Lead']},
            app_name='Instagram',
        )
        blob = '&'.join(f'{k}={v}' for k, v in params.items())
        values = [str(v) for v in params.values()]
        assert 'gads_events' not in blob
        assert 'purchase' not in values
        assert 'lead' not in values
        assert AW_ID not in blob
