"""Untrusted text (email subjects, AI-copied titles, typed names) must never
become markup. One focused test per fix."""

import html as _html
import re

import pytest

EVIL = 'x --><img src=x onerror=alert(1)>'
EVIL_NAME = '<script>alert(1)</script>'


# 1. shadow artifact header cannot break out of its comment ------------------
def test_shadow_header_cannot_break_out_and_round_trips(monkeypatch):
    import report_store
    import oneshot_digest
    saved = {}
    monkeypatch.setattr(report_store, 'put',
                        lambda key, body, ctype, fallback_dir=None:
                        saved.update(body=body) or 'mem://x')
    oneshot_digest.save_shadow_artifact('a@b.com', EVIL, '<p>hi</p>')
    head = saved['body'].split('\n')[0]
    assert '<img' not in head
    assert head.count('-->') == 1 and head.endswith('-->')
    subject, source = oneshot_digest._peek_artifact_headers(saved['body'])
    assert subject == EVIL
    assert source == 'a@b.com'


# 2. inert pages for stored HTML ---------------------------------------------
def _assert_inert(resp):
    csp = resp.headers['Content-Security-Policy']
    assert 'sandbox' in csp
    assert 'allow-scripts' not in csp and 'allow-same-origin' not in csp
    assert resp.headers['Referrer-Policy'] == 'no-referrer'
    assert 'noindex' in resp.headers['X-Robots-Tag']
    assert resp.mimetype == 'text/html'


def test_shadow_view_is_inert(client, monkeypatch):
    import oneshot_digest
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    monkeypatch.setattr(oneshot_digest, 'read_shadow_artifact',
                        lambda name: '<script>steal()</script>')
    r = client.get('/admin/oneshot-shadows/view?key=k-test&file=x.html')
    assert r.status_code == 200
    _assert_inert(r)


def test_sandboxed_frame_escapes_and_has_no_script_permission():
    from web_server import _sandboxed_letter_frame
    frame = _sandboxed_letter_frame('<script>alert(1)</script>"x')
    assert '<script>' not in frame
    assert 'allow-scripts' not in frame and 'allow-same-origin' not in frame
    assert 'srcdoc="' in frame and '&lt;script&gt;' in frame


# 3. email HTML injection ------------------------------------------------------
def _capture_send(monkeypatch):
    import email_service
    cap = {}
    monkeypatch.setattr(
        email_service, 'send_customer_email',
        lambda to=None, subject=None, html_body=None, **kw:
        cap.update(subject=subject, html=html_body))
    return cap


def test_household_invite_escapes_hostile_names(monkeypatch):
    import email_service
    cap = _capture_send(monkeypatch)
    email_service.send_household_invite(
        inviter_name='Al <b>ix</b> & Co\r\nBcc: x@y.com',
        partner_first_name=EVIL_NAME,
        partner_email='p@example.com', token='tok', base_url='https://dailynest.io')
    assert '<script>' not in cap['html'] and '<b>' not in cap['html']
    assert '&lt;script&gt;' in cap['html']
    assert '&amp; Co' in cap['html'] and '&amp;amp;' not in cap['html']
    assert '\n' not in cap['subject'] and '\r' not in cap['subject']


def test_partner_invite_escapes_inviter(monkeypatch):
    import email_service
    cap = _capture_send(monkeypatch)
    email_service.send_partner_invite('p@example.com', '<i>Al</i>', 'a@b.com')
    assert '<i>Al</i>' not in cap['html']
    assert '&lt;i&gt;Al&lt;/i&gt;' in cap['html']


def test_first_name_builders_escape(monkeypatch):
    import email_service
    html_out = email_service._build_winback_v2_html(EVIL_NAME)
    assert '<script>' not in html_out and '&lt;script&gt;' in html_out
    html_out = email_service._build_mothers_day_referral_v2_html(
        EVIL_NAME, 'https://dailynest.io/r/x')
    assert '<script>' not in html_out
    html_out = email_service._build_grade_advance_html(EVIL_NAME, '', '', 'https://dailynest.io')
    assert '<script>' not in html_out
    _subj, html_out, _t = email_service.build_gmail_connected_email(
        'Pat', '<script>alert(1)</script>@evil.com')
    assert '<script>' not in html_out
    built = email_service.build_signup_confirmation_email(
        EVIL_NAME, 'tomorrow', 'daily', '7:00 AM')
    assert '<script>' not in built['html_body']
    assert '&lt;script&gt;' in built['html_body']
    # The plain-text part is never rendered as HTML, so it keeps the name as
    # typed (no "O&#x27;Brien").
    plain = email_service.build_signup_confirmation_email(
        "Pat O'Brien", 'tomorrow', 'daily', '7:00 AM')
    assert '&#x27;' not in plain['text_body']


def test_checkin_email_escapes_name():
    import lifecycle
    built = lifecycle.build_founder_checkin_email(EVIL_NAME, 'https://dailynest.io/u')
    assert '<script>' not in built['html_body']


# 4. invite limits ----------------------------------------------------------------
class TestInviteLimits:
    def _call(self, app, uid, form):
        from flask import session
        from web_server import household_invite
        with app.test_request_context('/household/invite', method='POST', data=form):
            session['user_id'] = uid
            resp = household_invite()
        return resp[1] if isinstance(resp, tuple) else resp.status_code, resp

    def test_name_capped_and_sixth_invite_refused(self, client, app, monkeypatch):
        from database import Database
        import email_service
        sent = []
        monkeypatch.setattr(email_service, 'send_household_invite',
                            lambda **kw: sent.append(kw))
        d = Database()
        uid = d.create_user('primary-lim@example.com', 'g-lim', 'Primary')
        d.backfill_households()
        status, _ = self._call(app, uid, {
            'partner_email': 'a0@example.com', 'partner_first_name': 'N' * 300})
        assert status == 200
        assert len(sent[0]['partner_first_name']) == 50
        for i in range(1, 5):
            status, _ = self._call(app, uid, {
                'partner_email': f'a{i}@example.com', 'partner_first_name': 'A'})
            assert status == 200
        status, resp = self._call(app, uid, {
            'partner_email': 'a5@example.com', 'partner_first_name': 'A'})
        assert status == 429
        msg = resp[0].get_json()['message']
        assert '!' not in msg and '—' not in msg
        assert len(sent) == 5

    def test_long_email_refused(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user('primary-long@example.com', 'g-long', 'Primary')
        d.backfill_households()
        status, _ = self._call(app, uid, {
            'partner_email': 'a' * 250 + '@example.com', 'partner_first_name': 'A'})
        assert status == 400


# 5. on-deck headline -----------------------------------------------------------------
def test_assign_confirm_template_gets_escaped_headline():
    import inspect
    import web_server
    src = inspect.getsource(web_server)
    assert 'headline=f"{_mk_escape(str(name))} <em>is on deck.</em>"' in src


def test_on_deck_confirm_page_escapes_name(client, app, monkeypatch):
    import web_server
    from markupsafe import escape
    with app.test_request_context('/'):
        out = web_server.render_template_string(
            web_server.ASSIGN_CONFIRM_TEMPLATE, avatar_bg='#fff', initial='X',
            headline=f"{escape(EVIL_NAME)} <em>is on deck.</em>",
            subhead='ok', item_text='t')
    assert '<script>alert' not in out and '&lt;script&gt;' in out


# 6. kid timeline ----------------------------------------------------------------------
def test_kid_timeline_meta_is_autoescaped():
    text = open('templates/kid_timeline.html', encoding='utf-8').read()
    assert "|safe" not in text
    from jinja2 import Environment
    env = Environment(autoescape=True)
    out = env.from_string("{{ parts|join(' · ') }}").render(
        parts=['<script>x</script>', 'Mr. Lee'])
    assert '<script>' not in out and '&lt;script&gt;' in out


# 7. sms founder review ------------------------------------------------------------------
def test_sms_review_escapes_text():
    import sms_moments
    ev = {'would_send': True, 'body': '<script>b</script>',
          'tomorrow': '2026-01-01',
          'items': [{'kind': 'wear', 'text': '<img src=x onerror=1>', 'kid': ''}]}
    out = sms_moments._morning_report_html(ev)
    assert '<script>' not in out and '<img' not in out
    assert '&lt;script&gt;' in out
    quiet = sms_moments._morning_report_html(
        {'would_send': False, 'skip_reason': '<b>x</b>', 'tomorrow': 't'})
    assert '<b>x</b>' not in quiet


# 8. digest_sender -------------------------------------------------------------------------
def test_https_href_only_emits_safe_links():
    from digest_sender import _https_href
    assert _https_href('javascript:alert(1)') == ''
    assert _https_href('http://x.com') == ''
    assert _https_href('data:text/html,hi') == ''
    assert _https_href('https://x.com/a?b="c"&d=1') == \
        'https://x.com/a?b=&quot;c&quot;&amp;d=1'


# 9. gmail id in an API path ---------------------------------------------------------------
def test_business_report_quotes_message_id():
    text = open('business_report_quality.py', encoding='utf-8').read()
    assert "messages/{quote(str(source_id), safe='')}" in text
    from urllib.parse import quote
    assert quote('a/../b?x=1', safe='') == 'a%2F..%2Fb%3Fx%3D1'


# 10. dangling tag ---------------------------------------------------------------------------
def test_strip_title_html_drops_dangling_tag_only():
    from title_utils import strip_title_html as f
    assert f('Field trip <img src=x onerror=alert(1)') == 'Field trip'
    assert f('Hello </scr') == 'Hello'
    assert f('K<3 party') == 'K<3 party'
    assert f('Arrive 5 < 8 pm') == 'Arrive 5 < 8 pm'
    assert f('<b>Bold</b> day') == 'Bold day'
