"""Google Ads tag: base on every page, conversions only on success.

Ads currently fire on parentos.io / tryverbatim.com. dailynest.io had no
tag, so paid traffic had no conversion signal.

  Base config     templates/base.html <head>, every render
  purchase        /billing/success, fired on the dashboard that loads after
                  the Stripe redirect (not the checkout button)
  lead            Mother's Day thank-you, new Gmail connect, new /start
                  account. Returning logins do not fire purchase. Unknown
                  queue names are ignored.

trial_card_required experiment (2026-08-21): purchase now means "a trial
actually started" and fires once per subject in BOTH arms (card arm at
/billing/success, no_card arm at the no-card finalize), deduped by the
atomic trial_started_at claim. Non-subjects keep the old shape: purchase
only on /billing/success, and a fleet-wide card-free flip fires nothing.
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
    def test_purchase_fires_at_trial_start_only_and_never_on_a_click(self):
        """trial_card_required experiment (2026-08-21): the purchase label
        now means "a trial actually started", BOTH arms, once per subject.
        Four queue sites, and every one is either the billing_success
        return or gated on record_trial_started — the atomic once-only
        trial_started_at claim — so a refresh, a webhook retry, or a
        no_card user adding a card on day 28 cannot re-fire. Still never
        on a CTA click: every site runs server-side after the fact and
        drains through the session queue."""
        src = _read('web_server.py')
        assert src.count("_queue_gads_event('purchase')") == 4
        # billing_success keeps the unconditional fire for NON-subjects
        # (today's behavior) and the claim-gated fire for subjects.
        success = src.split('def billing_success')[1].split(
            'def billing_index')[0]
        assert success.count("_queue_gads_event('purchase')") == 2
        assert 'record_trial_started' in success
        # The two no-card trial-start sites (onboarding finalize + the
        # post-onboarding magic-link connect) fire ONLY when the atomic
        # claim grants.
        for site_anchor in ("if card_free_trial_enabled()",
                            "elif result.get('is_connect_attach')"):
            window = src.split(site_anchor, 1)[1][:2600]
            if "_queue_gads_event('purchase')" in window:
                before = window.split("_queue_gads_event('purchase')")[0]
                assert 'record_trial_started' in before[-400:], site_anchor

    def test_card_free_non_subjects_still_do_not_fire_purchase(self):
        """A fleet-wide CARD_FREE_TRIAL flip (no experiment arm) keeps the
        old behavior: no purchase conversion at the no-card finalize.
        record_trial_started returns False for anyone without an arm, so
        the gate above is also this guarantee — pin the helper's contract."""
        import trial_experiment
        assert trial_experiment.in_experiment({'trial_card_arm': None}) is False
        assert trial_experiment.in_experiment({}) is False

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
