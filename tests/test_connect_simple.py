"""Focused template tests; no production app, OAuth, database, or email calls."""
import importlib.util
from pathlib import Path

from flask import render_template
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('preview_onboarding', ROOT / 'scripts/preview_onboarding.py')
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)


def render(**overrides):
    app = preview.create_app()
    with app.test_request_context('/onboard/connect'):
        context = preview.context_for()
        context.update(overrides)
        return render_template('login.html', **context)


def test_normal_connect_uses_existing_actions_and_visible_sample():
    html = render()
    assert 'School emails.<br><em>One calmer morning.</em>' in html
    assert 'SAMPLE · NOT YOUR INBOX' in html
    assert 'Pick up at 1:30 pm' in html and 'Changed from 3:00 pm' in html
    assert 'href="/auth/google" class="connect-primary"' in html
    assert 'href="/start?later=1"' in html
    assert 'Google grants access to read your mailbox, including mail beyond school senders.' in html
    assert 'We can’t send, change, or delete your messages.' in html
    assert '/static/onboarding-demo/index.html' in html
    assert html.index('class="connect-primary"') < html.index('class="connect-details connect-family"')
    assert 'href="/onboard/kids"' in html
    assert 'class="trust-tiles"' not in html
    assert '<details class="connect-details connect-provider">' in html
    assert '<summary>Don’t use Gmail?</summary>' in html
    assert '<form class="dn-provider-notify-form" action="/waitlist" method="post">' in html
    assert html.count('<form') == 1


def test_family_order_check_ignores_a_child_name_in_earlier_page_metadata():
    app = preview.create_app()
    with app.test_request_context('/onboard/connect?utm_source=Maya'):
        context = preview.context_for()
        context['pending_kids'] = [dict(name='Maya', grade=2, school='Sample School')]
        html = render_template('login.html', **context)
    button_start = html.index('class="connect-primary"')
    # The base template's canonical URL includes the name before any page UI.
    assert html.index('Maya') < button_start
    family_start = html.index('<details class="connect-details connect-family">')
    family_end = html.index('</details>', family_start)
    assert button_start < family_start
    assert 'Maya' in html[family_start:family_end]


@pytest.mark.parametrize('state,expected,href', [
    ('retry', 'We still need Gmail', '/auth/google'),
    ('reconnect', 'Reconnect Gmail', '/auth/google?force_consent=1'),
    ('returning', 'Welcome back', '/auth/google'),
    ('inapp', "Almost there.", '/auth/google'),
    ('sms', 'inapp-phone-form', '/auth/google'),
    ('legacy', 'Connect Gmail', '/auth/google'),
    ('signin', 'Connect your Gmail to get started', '/auth/google?signin=1'),
])
def test_recovery_and_legacy_paths_keep_their_existing_ui(state, expected, href):
    html = render(**preview.context_for(state))
    assert expected in html
    assert f'href="{href}"' in html
    assert 'class="connect-primary"' not in html
    assert 'onboarding-demo/connect.css' not in html
    assert 'dn-provider-notify-form' in html or state in ('inapp', 'sms')
    if state in ('inapp', 'sms'):
        assert 'name="send_link" value="1"' in html
        assert 'method="post" action="/start"' in html


def test_names_and_schools_are_escaped_in_summary_and_details():
    html = render(pending_kids=[dict(name='<script>alert(1)</script>', school='<img src=x onerror=alert(2)>', grade=2)])
    assert '<script>alert(1)</script>' not in html
    assert '<img src=x' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert '&lt;img src=x onerror=alert(2)&gt;' in html


def test_google_hide_guard_and_card_experiment_copy_remain():
    html = render(hide_google_button=True)
    assert 'class="connect-primary"' not in html
    assert 'href="/start?later=1"' in html
    assert "Card required. You won't be charged until the trial ends." in html
    for values in ({'trial_card_experiment_on': True}, {'card_free_on': True}):
        html = render(**values)
        assert 'Card required.' not in html


def test_sample_has_real_return_links_and_no_collection_or_fake_handoff():
    html = (ROOT / 'static/onboarding-demo/index.html').read_text()
    js = (ROOT / 'static/onboarding-demo/app.js').read_text()
    assert 'href="/onboard/connect"' in html
    assert 'Fictional sample for' in html
    assert 'Illustrative sample with fictional emails. This is not your inbox or a live scan.' in html
    assert 'id="mail-search"' in html
    assert 'id="source-dialog"' in html
    assert all(f'data-case="{key}"' in html for key in ('school', 'camp', 'soccer'))
    assert 'type="email"' not in html and '<form' not in html
    assert 'placement-dialog' not in html and 'connect-view' not in html
    assert 'function name(){return \'Alex\';}' in js
    assert all(term not in js for term in ('fetch(', 'localStorage', 'sessionStorage', "$('continue').onclick"))


def test_preview_disables_analytics_and_network_actions():
    client = preview.create_app().test_client()
    response = client.get('/onboard/connect')
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'googletagmanager.com' not in html
    assert 'connect.facebook.net' not in html
    assert 'clarity.ms' not in html
    assert "connect-src 'none'" in response.headers['Content-Security-Policy']
    assert client.post('/start').status_code == 405
