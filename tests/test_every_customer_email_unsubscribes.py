"""Every email that reaches a customer carries a working unsubscribe link.

Founder, 2026-10-07: "a working unsubscribe link at the bottom of every email
we send to customers." This file renders each customer email type and asserts,
for the right person:

  * the HTML has a visible link to that person's own signed unsubscribe URL,
  * the plain-text part has the same URL (when the email has a text part),
  * the List-Unsubscribe header points at it (RFC 8058 one-click marker on
    every signed link).

"The right person" means: an account holder gets their own holder link, a
co-parent gets the recipient link for their own digest_recipients row (which
stops only their copy), and an address we know nothing about gets the bare
/unsubscribe page, which mails them a working link.

THE BUG THIS PINS (Oct 7 2026): in a co-parent's copy of the one-brain letter,
the plain text said "Stop receiving this digest: .../unsubscribe/recipient?r="
but the HTML footer, the part Gmail shows, still had the account holder's dead
link. The swap matched one exact lowercase string and the one-brain footer
prints `color:#8A8A94`. See TestCoParentHtmlFooter.

When you add a customer email, send it with email_service.send_customer_email
(or the letter's per-recipient swap) and add it to CUSTOMER_EMAILS below.
TestEverySendSiteIsAccountedFor fails if a new send site is not classified.
"""
import html as html_lib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from urllib.parse import urlparse, parse_qs

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_service
from database import Database

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 'https://dailynest.io'

HOLDER = 'holder@example.com'
COPARENT = 'coparent@example.com'
STRANGER = 'stranger@example.com'
PARTNER = 'partner@example.com'

# 10:30 in the fixture family's own timezone (America/New_York, EDT), so the
# routine-window steps (founder check-in, reconnect) send whatever hour the
# suite runs at. lifecycle takes a naive UTC clock.
IN_THE_SEND_WINDOW = datetime(2026, 10, 7, 14, 30)


# ------------------------------------------------------------- fixtures ----

@pytest.fixture
def world(tmp_path, monkeypatch):
    path = str(tmp_path / 'unsub.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'unsub-test-secret')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    monkeypatch.setenv('QUIET_START_EMAIL', '0')
    for var in ('HOLDER_UNSUBSCRIBE_FIX', 'RECIPIENT_UNSUBSCRIBE_ENABLED',
                'SEND_HOLD_FOR_REVIEW_ENABLED', 'RENDER_MANIFEST_ENABLED'):
        monkeypatch.delenv(var, raising=False)
    db = Database(db_path=path)
    uid = db.create_user(HOLDER, 'g-holder', 'Holly Holder')
    db.update_user(uid, timezone='America/New_York')
    rid = db.add_recipient(uid, COPARENT, name='Cole Coparent',
                           relationship='parent')
    # An established customer: no first-letter banner, no first-letter rules.
    db.log_digest(1, 1, 'prior letter', user_id=uid)
    return {'db': db, 'uid': uid, 'rid': rid}


@pytest.fixture
def sent(monkeypatch):
    """Every send_email call, whoever makes it."""
    captured = []

    def _fake(to=None, subject=None, html_body=None, text_body=None,
              extra_headers=None, **kw):
        captured.append({'to': to, 'subject': subject, 'html': html_body or '',
                         'text': text_body, 'headers': extra_headers or {},
                         'kw': kw})
        return {'id': f're_{len(captured)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake)
    return captured


# -------------------------------------------------------------- helpers ----

def holder_url(w):
    return email_service.signed_unsubscribe_url(w['uid'])


def recipient_url(w):
    return email_service.signed_recipient_unsubscribe_url(w['rid'])


def _unsub_hrefs(html):
    return [html_lib.unescape(h) for h in re.findall(
        r'''href\s*=\s*["']([^"']*/unsubscribe[^"']*)["']''', html or '',
        re.IGNORECASE)]


def _unsub_urls_in_text(text):
    return re.findall(r'https?://\S*/unsubscribe\S*', text or '')


def _header_url(headers):
    value = (headers or {}).get('List-Unsubscribe') or ''
    m = re.match(r'<([^>]+)>', value)
    return m.group(1) if m else ''


def _strip_digest_marker(url):
    return url[:-len('&a=digest')] if url.endswith('&a=digest') else url


def assert_unsubscribes(msg, expected, text_part=True, one_click=True):
    """`msg` carries `expected` in the HTML footer, the text and the header."""
    hrefs = _unsub_hrefs(msg['html'])
    assert expected in hrefs, (
        f"HTML for {msg['to']} has no visible link to {expected}; "
        f"its unsubscribe links are {hrefs}")
    # No bare, untokenized link survives next to the real one.
    bare = [h for h in hrefs if '?' not in h]
    assert not bare, f"a dead bare unsubscribe link is still in the HTML: {bare}"
    if text_part:
        assert msg['text'], f"{msg['subject']!r} has no text part"
        assert expected in _unsub_urls_in_text(msg['text']), (
            f"text for {msg['to']} lacks {expected}: "
            f"{_unsub_urls_in_text(msg['text'])}")
        assert not [u for u in _unsub_urls_in_text(msg['text'])
                    if '?' not in u], 'bare link left in the text part'
    header = msg['headers'].get('List-Unsubscribe')
    assert header, f"no List-Unsubscribe header on {msg['subject']!r}"
    assert _strip_digest_marker(_header_url(msg['headers'])) == expected
    if one_click:
        assert msg['headers'].get('List-Unsubscribe-Post') == \
            'List-Unsubscribe=One-Click'


def assert_right_person(url, w, who):
    """The token in `url` verifies for exactly this person, not someone else."""
    q = parse_qs(urlparse(_strip_digest_marker(url)).query)
    if who == 'holder':
        assert q['u'] == [w['uid']]
        assert email_service.verify_unsubscribe_token(w['uid'], q['t'][0])
        assert not email_service.verify_recipient_unsubscribe_token(
            w['rid'], q['t'][0])
    else:
        assert '/unsubscribe/recipient' in url
        assert q['r'] == [w['rid']]
        assert email_service.verify_recipient_unsubscribe_token(
            w['rid'], q['t'][0])
        assert not email_service.verify_unsubscribe_token(w['uid'], q['t'][0])


def _join_waitlist(web_server, email):
    """POST the join page's JSON signup (its Origin is the CSRF defence)."""
    return web_server.app.test_client().post(
        '/waitlist', json={'email': email, 'source': 'main_site'},
        headers={'Origin': 'https://join.dailynest.io'})


def _by_to(sent, addr):
    for m in sent:
        if m['to'] == addr:
            return m
    raise AssertionError(f"nothing sent to {addr}: {[m['to'] for m in sent]}")


# ---------------------------------------------------------- the letters ----

def _letter_day():
    return (date.today() + timedelta(days=2)).isoformat()


def one_brain_parsed():
    return {
        '_one_brain_two_layer': True,
        'summary': 'Soccer.',
        'events': [{'title': 'Soccer Practice', 'date': _letter_day(),
                    'child': 'Jack', 'event_id': 'ev1', 'id': 'ev1',
                    'layer': 'must_know'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


def v2_parsed():
    due = (date.today() + timedelta(days=5)).isoformat()
    return {
        'summary': 'Two events and one action item this week.',
        'events': [{'title': 'Spring Concert', 'date': _letter_day(),
                    'child': 'Jack', 'location': 'School Auditorium',
                    'all_day': False,
                    'source_subject': 'Spring Concert Reminder'}],
        'action_items': [{'task': 'Sign permission slip', 'child': 'Jack',
                          'deadline': due, 'urgency': 'high',
                          'source_subject': 'Field Trip Permission'}],
        'schedule_changes': [], 'items_to_bring': [],
    }


def _sender(w):
    from digest_sender import DigestSender
    s = DigestSender(None, BASE, w['db'], user_id=w['uid'])
    s._maybe_send_quiet_start = lambda to_emails: False
    return s


class TestCoParentHtmlFooter:
    """The Oct 7 2026 bug, pinned on the real one-brain letter."""

    def test_old_exact_string_swap_missed_the_one_brain_footer(self, world):
        """Root cause, kept as a test: the one-brain footer prints its colour
        in capitals, so the old one-string match found nothing to swap."""
        html = _sender(world).generate_and_send(
            [HOLDER], one_brain_parsed(), 1, dry_run=True)['html']
        old_pattern = (f'<a href="{BASE}/unsubscribe" '
                       'style="color:#8a8a94;text-decoration:none;">'
                       'Unsubscribe</a>')
        assert old_pattern not in html
        assert old_pattern.lower() in html.lower()

    def test_coparent_html_footer_carries_their_own_stop_link(
            self, world, sent):
        assert _sender(world).generate_and_send(
            [HOLDER, COPARENT], one_brain_parsed(), 1) is True
        mine = _by_to(sent, COPARENT)
        expected = recipient_url(world)
        assert_right_person(expected, world, 'recipient')
        # The HTML (what Gmail shows) - the part that was broken.
        assert _unsub_hrefs(mine['html']) == [expected]
        assert 'Unsubscribe from this digest</a>' in mine['html']
        # The text part and the header agree.
        assert_unsubscribes(mine, expected)
        # And the holder's account link / Cancel link never reach a co-parent.
        assert holder_url(world) not in mine['html']
        assert 'Cancel anytime' not in mine['html']

    def test_holder_copy_has_the_holders_own_link(self, world, sent):
        _sender(world).generate_and_send(
            [HOLDER, COPARENT], one_brain_parsed(), 1)
        mine = _by_to(sent, HOLDER)
        expected = holder_url(world)
        assert_right_person(mine['headers']['List-Unsubscribe'][1:-1],
                            world, 'holder')
        assert _unsub_hrefs(mine['html']) == [expected]
        assert_unsubscribes(mine, expected)
        assert recipient_url(world) not in mine['html']

    def test_swap_is_case_and_style_insensitive(self):
        from digest_sender import (apply_recipient_unsubscribe_footer,
                                   apply_holder_unsubscribe_footer)
        for colour in ('#8A8A94', '#8a8a94'):
            html = (f'<div><a href="{BASE}/unsubscribe" '
                    f'style="color:{colour};text-decoration:none;">'
                    'Unsubscribe</a></div>')
            out, _ = apply_recipient_unsubscribe_footer(
                html, 'x', BASE, f'{BASE}/unsubscribe/recipient?r=1&t=2')
            assert 'recipient?r=1&t=2' in out and f'{BASE}/unsubscribe"' not in out
            out, _ = apply_holder_unsubscribe_footer(
                html, 'x', BASE, f'{BASE}/unsubscribe?u=1&t=2')
            assert '?u=1&t=2' in out and f'{BASE}/unsubscribe"' not in out

    def test_text_swaps_the_bare_line_instead_of_adding_a_second(self):
        from digest_sender import apply_recipient_unsubscribe_footer
        text = f'Hello\nUnsubscribe: {BASE}/unsubscribe'
        _, out = apply_recipient_unsubscribe_footer(
            '<p>x</p>', text, BASE, f'{BASE}/unsubscribe/recipient?r=1&t=2')
        assert out == (f'Hello\nStop receiving this digest: '
                       f'{BASE}/unsubscribe/recipient?r=1&t=2')
        # A second pass (a held letter being re-prepared) adds nothing.
        _, again = apply_recipient_unsubscribe_footer(
            '<p>x</p>', out, BASE, f'{BASE}/unsubscribe/recipient?r=1&t=2')
        assert again == out


class TestDailyLetter:

    @pytest.mark.parametrize('parsed_fn', [one_brain_parsed, v2_parsed],
                             ids=['one_brain', 'v2'])
    def test_holder_and_coparent_each_get_their_own(self, world, sent,
                                                    parsed_fn):
        assert _sender(world).generate_and_send(
            [HOLDER, COPARENT], parsed_fn(), 1) is True
        assert_unsubscribes(_by_to(sent, HOLDER), holder_url(world))
        assert_unsubscribes(_by_to(sent, COPARENT), recipient_url(world))
        assert_right_person(recipient_url(world), world, 'recipient')
        assert_right_person(holder_url(world), world, 'holder')

    def test_holder_header_stops_the_digest_not_just_announcements(
            self, world, sent):
        _sender(world).generate_and_send([HOLDER], one_brain_parsed(), 1)
        assert _header_url(_by_to(sent, HOLDER)['headers']).endswith(
            '&a=digest')

    def test_an_address_that_is_neither_gets_its_own_not_the_holders(
            self, world, sent):
        """A second account on the send gets a link keyed to THEIR account."""
        other = world['db'].create_user(STRANGER, 'g-other', 'Sam Stranger')
        _sender(world).generate_and_send(
            [HOLDER, STRANGER], one_brain_parsed(), 1)
        mine = _by_to(sent, STRANGER)
        theirs = email_service.signed_unsubscribe_url(other)
        assert _unsub_hrefs(mine['html']) == [theirs]
        assert holder_url(world) not in mine['html']
        assert _strip_digest_marker(_header_url(mine['headers'])) == theirs


class TestReleasedLetters:
    """Frozen/parked letters, hand letters and live-ledger advance letters all
    leave through web_server._send_held_digest_snapshot."""

    def _hold(self, world):
        html = _sender(world).generate_and_send(
            [HOLDER], one_brain_parsed(), 1, dry_run=True)['html']
        text = f'Open Dashboard: {BASE}/dashboard\nUnsubscribe: {BASE}/unsubscribe'
        hold_id = world['db'].create_held_digest(
            world['uid'], HOLDER, 'first_letter_freeze|' + json.dumps({
                'account_ownership': {
                    'recipient': world['uid'], 'rows': 0, 'owners': [],
                },
            }), html,
            subject='Your daily briefing', text_body=text,
            recipients=json.dumps([HOLDER, COPARENT]))
        return world['db'].get_held_digest(hold_id)

    def test_released_snapshot_each_recipient_their_own(self, world, sent):
        import web_server
        hold = self._hold(world)
        ok, errors = web_server._send_held_digest_snapshot(
            hold, [HOLDER, COPARENT])
        assert errors == [] and list(ok) == [HOLDER, COPARENT]
        assert_unsubscribes(_by_to(sent, HOLDER), holder_url(world))
        assert_unsubscribes(_by_to(sent, COPARENT), recipient_url(world))
        # The stored hold keeps its bytes (the history row is written from it).
        assert f'{BASE}/unsubscribe"' in hold['html']

    def test_hand_letter_goes_through_the_same_footer(self, world, sent):
        import hand_send
        user = world['db'].get_user(world['uid'])
        html = _sender(world).generate_and_send(
            [HOLDER], one_brain_parsed(), 1, dry_run=True)['html']
        text = f'Hello\nUnsubscribe: {BASE}/unsubscribe'
        result = hand_send.send_hand_letter(
            world['db'], user, 'Your daily briefing', html, text=text,
            repeat=True)
        assert result['status'] in ('sent', 'sent_unrecorded'), result
        assert_unsubscribes(_by_to(sent, HOLDER), holder_url(world))
        assert_unsubscribes(_by_to(sent, COPARENT), recipient_url(world))


# ------------------------------------------------- everything else we send --

def _kid(name='Jack'):
    return {'name': name, 'first_name': name, 'new_label': '2nd grade',
            'new_grade_text': '2nd grade', 'school': 'ECFS', 'skipped': False,
            'skip_reason': None}


def _grade_ask(w, to):
    subject, html, text = email_service.build_grade_ask_email(
        'Holly', [{'name': 'Eleanor', 'links': [('K', 'https://x/1')]}])
    email_service.send_grade_ask_email(to, subject, html, text)


# name -> (callable(world, to), address it goes to, 'holder'|'recipient'|'bare')
CUSTOMER_EMAILS = {
    'partner_invite': (lambda w, to: email_service.send_partner_invite(
        to, 'Holly Holder', HOLDER), COPARENT, 'recipient'),
    'household_invite': (lambda w, to: email_service.send_household_invite(
        'Holly Holder', 'Sam', to, 'tok123', BASE), STRANGER, 'address'),
    'abandoned_billing': (lambda w, to: email_service.send_abandoned_billing_email(
        to, 'Holly Holder'), HOLDER, 'holder'),
    'incomplete_onboarding': (
        lambda w, to: email_service.send_incomplete_onboarding_email(
            to, 'Holly Holder'), HOLDER, 'holder'),
    'grade_ask': (_grade_ask, HOLDER, 'holder'),
    'trial_ending_no_card': (lambda w, to: email_service.send_trial_ending_email(
        to, 'Holly Holder', 'no_card', 'Nov 6'), HOLDER, 'holder'),
    'trial_ending_final': (lambda w, to: email_service.send_trial_ending_email(
        to, 'Holly Holder', 'no_card_final', 'Nov 6'), HOLDER, 'holder'),
    'trial_ending_card_on_file': (
        lambda w, to: email_service.send_trial_ending_email(
            to, 'Holly Holder', 'card_on_file', 'Nov 6',
            charge_label='$119 as one payment'), HOLDER, 'holder'),
    'signup_confirmation': (
        lambda w, to: email_service.send_signup_confirmation_email(
            to, 'Holly Holder', 'tomorrow at 7:00 AM', 'every day', '7:00 AM'),
        HOLDER, 'holder'),
    'quiet_start': (lambda w, to: email_service.send_quiet_start_email(
        to, 'Holly', '7:00 AM'), HOLDER, 'holder'),
    'reauth_reconnect': (lambda w, to: email_service.send_reauth_reconnect_email(
        to, 'Holly Holder'), HOLDER, 'holder'),
    'recipient_removed_notice': (
        lambda w, to: email_service.send_recipient_removed_notice(
            to, 'Holly', 'Cole', COPARENT, 'October 7, 2026'), HOLDER, 'holder'),
    'grade_advance': (lambda w, to: email_service.send_grade_advance_email(
        to, 'Holly', [_kid()]), HOLDER, 'holder'),
    'fall_check': (lambda w, to: email_service.send_fall_check_email(
        to, 'Holly', [_kid()]), HOLDER, 'holder'),
    'fall_check_no_kids': (
        lambda w, to: email_service.send_fall_check_no_kids_email(to, 'Holly'),
        HOLDER, 'holder'),
    'winback': (lambda w, to: email_service.send_winback_email(to, 'Holly'),
                HOLDER, 'holder'),
    'mothers_day_referral': (
        lambda w, to: email_service.send_mothers_day_referral_email(
            to, 'Holly', f'{BASE}/mothers-day?ref=abc'), HOLDER, 'holder'),
    'household_announcement': (
        lambda w, to: email_service.send_household_announcement(
            w['db'].get_user(w['uid']), {'billing_tier': 'individual'}),
        HOLDER, 'holder'),
    'summer_camp': (lambda w, to: email_service.send_summer_camp_email(
        w['db'].get_user(w['uid'])), HOLDER, 'holder'),
    'forward_in_confirmation': (
        lambda w, to: email_service.send_forward_in_confirmation(
            to, 'added', {'events': 1, 'actions': 0}),
        HOLDER, 'holder'),
    'connect_link': (lambda w, to: email_service.send_connect_link_email(
        to, 'Holly Holder', f'{BASE}/connect/abc'), HOLDER, 'holder'),
    'gmail_connected': (lambda w, to: email_service.send_gmail_connected_email(
        to, 'Holly Holder', 'holly@gmail.com'), HOLDER, 'holder'),
}

# Text part? These two ship HTML only (Resend derives the text from it).
NO_TEXT_PART = {'household_invite', 'household_announcement'}


class TestEmailServiceEmails:

    @pytest.mark.parametrize('name', sorted(CUSTOMER_EMAILS))
    def test_html_text_and_header_carry_the_right_persons_link(
            self, world, sent, monkeypatch, name):
        monkeypatch.setenv('WINBACK_APPROVED', '1')
        fire, to, who = CUSTOMER_EMAILS[name]
        fire(world, to)
        assert len(sent) == 1, f'{name} sent {len(sent)} emails'
        msg = sent[0]
        assert msg['to'] == to
        if who == 'holder':
            expected = holder_url(world)
        elif who == 'recipient':
            expected = recipient_url(world)
        else:
            # A person with no account: their own address link.
            expected = email_service.signed_address_unsubscribe_url(to)
            token = parse_qs(urlparse(expected).query)['t'][0]
            assert email_service.verify_address_unsubscribe_token(to, token)
            assert not email_service.verify_address_unsubscribe_token(
                COPARENT, token)
        if who != 'address':
            assert_right_person(expected, world, who)
        assert_unsubscribes(msg, expected, text_part=name not in NO_TEXT_PART)

    def test_anything_with_no_unsubscribe_gets_one_small_footer_line(self):
        html, text = email_service.with_unsubscribe(
            '<html><body><p>Hi</p></body></html>', 'Hi',
            f'{BASE}/unsubscribe?u=1&t=2')
        assert html.count('/unsubscribe') == 1
        assert html.rstrip().endswith('</div></body></html>')
        assert '#8A8A94' in html          # the letter footer's mute colour
        assert text.endswith(f'Unsubscribe: {BASE}/unsubscribe?u=1&t=2\n')

    def test_a_signed_link_already_there_is_left_alone(self):
        url = f'{BASE}/unsubscribe?u=1&t=2'
        html = f'<body><a href="{url}">Unsubscribe</a></body>'
        out_html, out_text = email_service.with_unsubscribe(html, url, 'other')
        assert out_html == html
        assert out_text == url


class TestLifecycleAndDrips:

    def test_lifecycle_emails(self, world, sent):
        import lifecycle
        user = world['db'].get_user(world['uid'])
        built = lifecycle.build_welcome_email('Holly')
        out = lifecycle._send_lifecycle(
            world['db'], user, 'onboarding', 'welcome',
            episode_id='ep1', trigger='test', subject=built['subject'],
            html_body=built['html_body'], text_body=built['text_body'],
            now=IN_THE_SEND_WINDOW)
        assert out == 'sent', out
        assert_unsubscribes(sent[0], holder_url(world))

    def test_founder_checkin_note(self, world, sent):
        import lifecycle
        user = world['db'].get_user(world['uid'])
        out = lifecycle._send_founder_checkin_step(
            world['db'], user, 'test', now=IN_THE_SEND_WINDOW)
        assert out == 'sent', out
        assert_unsubscribes(sent[0], holder_url(world))

    def test_reconnect_email_via_lifecycle(self, world, sent):
        import lifecycle
        user = world['db'].get_user(world['uid'])
        built = lifecycle.build_reconnect_email(1, 'Holly', HOLDER)
        lifecycle._send_lifecycle(
            world['db'], user, 'reconnect', 'reconnect_1', episode_id='e',
            trigger='t', subject=built['subject'],
            html_body=built['html_body'], text_body=built['text_body'],
            now=IN_THE_SEND_WINDOW)
        assert_unsubscribes(sent[0], holder_url(world))

    @pytest.mark.parametrize('drip', [4, 7, 8, 9])
    def test_trial_drips(self, world, sent, monkeypatch, drip):
        import drip_scheduler
        # Open every gate that is about WHEN or WHETHER to send; this test is
        # about what the email that does go out carries.
        monkeypatch.setattr(drip_scheduler, 'crm_emails_paused', lambda: False)
        monkeypatch.setattr(drip_scheduler, '_legacy_daytime_window',
                            lambda *a, **k: True)
        world['db'].update_user(world['uid'], is_active=1,
                                onboarding_complete=1)
        # Drip 9 is for a family with no recipients yet.
        if drip == 9:
            world['db'].deactivate_recipient(world['rid'], source='admin')
        assert drip_scheduler.send_drip(
            world['uid'], drip, db=world['db']) is True
        assert_unsubscribes(sent[0], holder_url(world))


class TestOtherSenders:

    def test_demo_funnel_briefing_has_its_leads_stop_link_and_header(
            self, world, sent):
        import demo_funnel
        lead_id = world['db'].upsert_demo_funnel_lead(
            STRANGER, utm_source='test')
        lead = world['db'].get_demo_funnel_lead(lead_id)
        assert demo_funnel.send_demo_briefing(lead_id, 1) is True
        msg = sent[0]
        stop = demo_funnel.stop_url_for_lead(lead)
        assert stop in msg['html']
        assert msg['headers']['List-Unsubscribe'] == f'<{stop}>'
        assert msg['headers']['List-Unsubscribe-Post'] == \
            'List-Unsubscribe=One-Click'

    def test_demo_funnel_one_click_post_stops_the_lead(self, world):
        import demo_funnel
        import web_server
        lead_id = world['db'].upsert_demo_funnel_lead(
            STRANGER, utm_source='test')
        lead = world['db'].get_demo_funnel_lead(lead_id)
        token = demo_funnel.token_for_lead(lead)
        client = web_server.app.test_client()
        resp = client.post(f'/mothers-day/stop?t={token}')
        assert resp.status_code == 200
        assert world['db'].get_demo_funnel_lead(lead_id)['status'] != \
            'demo_funnel'

    def test_rollout_announcement(self, world, sent):
        import rollout_announcement
        world['db'].update_user(world['uid'], is_active=1)
        result = rollout_announcement.send_to_user(world['uid'], world['db'])
        assert result.get('sent') is True, result
        assert_unsubscribes(sent[0], holder_url(world))

    def test_calendar_connect_guinea_pig(self, world, sent, monkeypatch):
        import calendar_connect
        monkeypatch.setattr(calendar_connect, 'calendar_connect_enabled',
                            lambda email: True)
        world['db'].create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
        calendar_connect.send_guinea_pig_email('alixgrosbard@gmail.com')
        mine = sent[0]
        assert _unsub_hrefs(mine['html']) and not [
            h for h in _unsub_hrefs(mine['html']) if '?' not in h]
        assert '?u=' in _header_url(mine['headers'])
        assert '?u=' in (_unsub_urls_in_text(mine['text']) or [''])[0]

    def test_waitlist_confirmation_carries_the_addresses_own_link(
            self, world, sent):
        import web_server
        resp = _join_waitlist(web_server, STRANGER)
        assert resp.status_code == 200, resp.status_code
        msg = _by_to(sent, STRANGER)
        expected = email_service.signed_address_unsubscribe_url(STRANGER)
        assert_unsubscribes(msg, expected)


class TestHoldersLinkLeadsToAPageThatStopsTheEmails:

    def test_holder_link_lands_on_the_choice_page(self, world):
        import web_server
        url = holder_url(world).replace(BASE, '')
        client = web_server.app.test_client()
        page = client.get(url).get_data(as_text=True)
        assert 'Pause for a vacation' in page
        assert 'Cancel my account' in page
        # GET never writes.
        assert not world['db'].digests_stopped(world['uid'])

    def test_holder_one_click_from_the_letter_header_stops_the_digest(
            self, world, sent):
        import web_server
        _sender(world).generate_and_send([HOLDER], one_brain_parsed(), 1)
        header = _header_url(_by_to(sent, HOLDER)['headers'])
        resp = web_server.app.test_client().post(header.replace(BASE, ''))
        assert resp.status_code == 200
        assert world['db'].digests_stopped(world['uid'])

    def test_coparent_link_stops_only_their_own_copy(self, world):
        import web_server
        other = world['db'].add_recipient(
            world['uid'], 'nanny@example.com', name='Nina Nanny')
        url = recipient_url(world).replace(BASE, '')
        client = web_server.app.test_client()
        page = client.get(url).get_data(as_text=True)
        assert 'Stop receiving this digest?' in page
        assert world['db'].get_recipient(world['rid'])['is_active'] == 1
        client.post(url, data={'confirm': '1'})
        assert world['db'].get_recipient(world['rid'])['is_active'] == 0
        assert world['db'].get_recipient(other)['is_active'] == 1
        assert not world['db'].digests_stopped(world['uid'])


class TestHouseholdPartnerCopy:
    """A paired household partner is an ACCOUNT on the household's one letter.
    Their stop link must stop their copy only; the household letter belongs to
    the primary (Astra's review of PR 616)."""

    def _partner(self, world):
        db = world['db']
        pid = db.create_user(PARTNER, 'g-partner', 'Pat Partner')
        hh = db.get_user(world['uid']).get('household_id')
        assert hh
        db.update_user(pid, household_id=hh, role='partner')
        return pid

    def test_partner_copy_of_the_letter_carries_their_own_link(
            self, world, sent):
        pid = self._partner(world)
        _sender(world).generate_and_send(
            [HOLDER, PARTNER], one_brain_parsed(), 1)
        mine = _by_to(sent, PARTNER)
        theirs = email_service.signed_unsubscribe_url(pid)
        assert _unsub_hrefs(mine['html']) == [theirs]
        assert holder_url(world) not in mine['html']
        # The header presses "stop this digest", which for a partner the route
        # turns into a stop of THEIR copy only.
        assert _header_url(mine['headers']) == theirs + '&a=digest'
        assert_unsubscribes(mine, theirs)

    def test_partner_stop_leaves_the_primary_and_others_untouched(
            self, world, sent):
        import web_server
        pid = self._partner(world)
        client = web_server.app.test_client()
        url = email_service.signed_unsubscribe_url(pid).replace(BASE, '')
        page = client.get(url).get_data(as_text=True)
        assert 'to this address only' in page
        assert not world['db'].digest_copy_stopped(pid)          # GET: no write
        client.post(url, data={'action': 'stop_my_copy'})
        db = world['db']
        assert db.digest_copy_stopped(pid) is True
        assert db.digests_stopped(world['uid']) is False
        assert db.get_recipient(world['rid'])['is_active'] == 1

        # Tomorrow's letter: the partner is skipped, nobody else is.
        assert _sender(world).generate_and_send(
            [HOLDER, PARTNER, COPARENT], one_brain_parsed(), 1) is True
        assert sorted(m['to'] for m in sent) == sorted([HOLDER, COPARENT])
        assert_unsubscribes(_by_to(sent, HOLDER), holder_url(world))
        assert_unsubscribes(_by_to(sent, COPARENT), recipient_url(world))

        # And they can start it again.
        client.post(url, data={'action': 'start_my_copy'})
        assert db.digest_copy_stopped(pid) is False
        sent.clear()
        _sender(world).generate_and_send(
            [HOLDER, PARTNER], one_brain_parsed(), 1)
        assert PARTNER in [m['to'] for m in sent]

    def test_partner_one_click_from_the_letter_header_stops_only_their_copy(
            self, world, sent):
        import web_server
        pid = self._partner(world)
        _sender(world).generate_and_send(
            [HOLDER, PARTNER], one_brain_parsed(), 1)
        header = _header_url(_by_to(sent, PARTNER)['headers'])
        resp = web_server.app.test_client().post(header.replace(BASE, ''))
        assert resp.status_code == 200
        assert world['db'].digest_copy_stopped(pid) is True
        assert world['db'].digests_stopped(world['uid']) is False

    def test_failed_partner_save_never_says_it_worked(
            self, world, sent, monkeypatch):
        import web_server
        from database import Database
        pid = self._partner(world)
        monkeypatch.setattr(Database, 'set_digest_copy_stopped',
                            lambda self, uid, stopped: False)
        client = web_server.app.test_client()
        url = email_service.signed_unsubscribe_url(pid).replace(BASE, '')
        resp = client.post(url, data={'action': 'stop_my_copy'})
        page = resp.get_data(as_text=True)
        assert resp.status_code == 500
        assert "didn't save" in page
        assert 'Your copy is stopped' not in page
        assert world['db'].digest_copy_stopped(pid) is False

    def test_failed_partner_one_click_is_not_a_2xx(
            self, world, sent, monkeypatch):
        import web_server
        from database import Database
        pid = self._partner(world)
        _sender(world).generate_and_send(
            [HOLDER, PARTNER], one_brain_parsed(), 1)
        header = _header_url(_by_to(sent, PARTNER)['headers'])
        monkeypatch.setattr(Database, 'set_digest_copy_stopped',
                            lambda self, uid, stopped: False)
        resp = web_server.app.test_client().post(header.replace(BASE, ''))
        assert resp.status_code == 500
        assert world['db'].digest_copy_stopped(pid) is False
        assert world['db'].digests_stopped(world['uid']) is False

    def test_released_letter_skips_a_stopped_partner_only(self, world):
        import web_server
        pid = self._partner(world)
        db = world['db']
        hold_id = db.create_held_digest(
            world['uid'], HOLDER, 'first_letter_freeze|{}',
            '<html><body>letter</body></html>', subject='Your daily briefing',
            text_body='letter',
            recipients=json.dumps([HOLDER, PARTNER, COPARENT]))
        before = web_server._held_digest_recipients(db.get_held_digest(hold_id))
        assert before == [HOLDER, PARTNER, COPARENT]
        db.set_digest_copy_stopped(pid, True)
        after = web_server._held_digest_recipients(db.get_held_digest(hold_id))
        assert after == [HOLDER, COPARENT]

    def test_the_primary_is_never_dropped_by_the_partner_mark(
            self, world, sent):
        # Even a mark on the primary's own row (it should never be set) can't
        # stop the holder's own copy: the filter only ever drops OTHER addresses.
        world['db'].set_digest_copy_stopped(world['uid'], True)
        _sender(world).generate_and_send(
            [HOLDER, COPARENT], one_brain_parsed(), 1)
        assert HOLDER in [m['to'] for m in sent]


class TestAddressOptOut:
    """People with no account (invite targets, the waitlist, sample leads)
    get a signed, address-specific link, and the next send to that address is
    skipped. Other addresses are unaffected."""

    OTHER = 'other.invitee@example.com'

    def _url(self, addr):
        return email_service.signed_address_unsubscribe_url(addr).replace(
            BASE, '')

    def test_link_get_is_safe_and_post_opts_out(self, world):
        import web_server
        client = web_server.app.test_client()
        url = self._url(STRANGER)
        page = client.get(url).get_data(as_text=True)
        assert 'Yes, stop them' in page
        assert world['db'].is_email_suppressed(STRANGER) is False   # GET: no write
        resp = client.post(url, data={'confirm': '1'})
        assert "You're unsubscribed" in resp.get_data(as_text=True)
        assert world['db'].is_email_suppressed(STRANGER) is True
        assert world['db'].is_email_suppressed(self.OTHER) is False

    def test_one_click_post_opts_out_with_a_bare_2xx(self, world):
        import web_server
        resp = web_server.app.test_client().post(
            self._url(STRANGER), data={'List-Unsubscribe': 'One-Click'})
        assert resp.status_code == 200 and resp.get_data() == b''
        assert world['db'].is_email_suppressed(STRANGER) is True

    def test_a_token_for_one_address_opts_out_no_other(self, world):
        import web_server
        mine = email_service.signed_address_unsubscribe_url(STRANGER)
        forged = mine.replace(
            'stranger%40example.com', 'victim%40example.com')
        assert 'victim' in forged
        resp = web_server.app.test_client().post(
            forged.replace(BASE, ''), data={'confirm': '1'})
        assert resp.status_code == 200          # the bad-link page
        assert world['db'].is_email_suppressed('victim@example.com') is False
        assert world['db'].is_email_suppressed(STRANGER) is False

    def test_household_invite_to_an_opted_out_address_is_skipped(
            self, world, sent, capsys):
        world['db'].suppress_email(STRANGER, source='test')
        out = email_service.send_household_invite(
            'Holly Holder', 'Sam', STRANGER, 'tok1', BASE)
        assert out == {'skipped': 'suppressed'}
        assert sent == []
        assert 'opted out' in capsys.readouterr().out
        # A different invitee is unaffected.
        email_service.send_household_invite(
            'Holly Holder', 'Olive', self.OTHER, 'tok2', BASE)
        assert [m['to'] for m in sent] == [self.OTHER]

    def test_partner_invite_to_an_opted_out_address_is_skipped(
            self, world, sent):
        world['db'].suppress_email(COPARENT, source='test')
        out = email_service.send_partner_invite(COPARENT, 'Holly Holder', HOLDER)
        assert out == {'skipped': 'suppressed'}
        assert sent == []
        email_service.send_partner_invite(self.OTHER, 'Holly Holder', HOLDER)
        assert [m['to'] for m in sent] == [self.OTHER]

    def test_waitlist_confirmation_is_skipped_after_opt_out(self, world, sent):
        import web_server
        world['db'].suppress_email(STRANGER, source='test')
        _join_waitlist(web_server, STRANGER)
        assert sent == []
        _join_waitlist(web_server, self.OTHER)
        assert [m['to'] for m in sent] == [self.OTHER]

    def test_demo_briefing_is_skipped_after_the_address_opts_out(
            self, world, sent):
        import demo_funnel
        lead_id = world['db'].upsert_demo_funnel_lead(STRANGER, utm_source='t')
        world['db'].suppress_email(STRANGER, source='address_link')
        assert demo_funnel.send_demo_briefing(lead_id, 1) is False
        assert sent == []
        other_id = world['db'].upsert_demo_funnel_lead(self.OTHER, utm_source='t')
        assert demo_funnel.send_demo_briefing(other_id, 1) is True
        assert [m['to'] for m in sent] == [self.OTHER]

    def test_rescue_form_now_mails_an_unknown_address_its_link(
            self, world, sent):
        import web_server
        web_server._UNSUB_RESCUE_BY_IP.clear()
        web_server._UNSUB_RESCUE_BY_EMAIL.clear()
        resp = web_server.app.test_client().post(
            '/unsubscribe', data={'rescue': '1', 'rescue_email': STRANGER})
        assert 'Check your inbox' in resp.get_data(as_text=True)
        msg = _by_to(sent, STRANGER)
        expected = email_service.signed_address_unsubscribe_url(STRANGER)
        assert expected in html_lib.unescape(msg['html'])
        assert expected in msg['text']

    def test_invite_and_waitlist_emails_use_the_signed_link_not_the_bare_page(
            self, world, sent):
        email_service.send_household_invite(
            'Holly Holder', 'Sam', STRANGER, 'tok', BASE)
        hrefs = _unsub_hrefs(sent[0]['html'])
        assert hrefs and all('/unsubscribe/address?e=' in h for h in hrefs)
        assert email_service.BARE_UNSUBSCRIBE_URL not in hrefs


class TestDemoStopRouteGetNeverWrites:

    def _lead(self, world):
        import demo_funnel
        lead_id = world['db'].upsert_demo_funnel_lead(STRANGER, utm_source='t')
        lead = world['db'].get_demo_funnel_lead(lead_id)
        return lead_id, demo_funnel.token_for_lead(lead)

    def test_get_shows_a_confirmation_and_changes_nothing(self, world):
        import web_server
        lead_id, token = self._lead(world)
        before = world['db'].get_demo_funnel_lead(lead_id)['status']
        resp = web_server.app.test_client().get(f'/mothers-day/stop?t={token}')
        page = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'Yes, stop the samples' in page
        assert world['db'].get_demo_funnel_lead(lead_id)['status'] == before
        assert world['db'].is_email_suppressed(STRANGER) is False

    def test_confirm_post_stops_the_lead_and_the_address(self, world):
        import web_server
        lead_id, token = self._lead(world)
        resp = web_server.app.test_client().post(
            f'/mothers-day/stop?t={token}', data={'confirm': '1'})
        assert "sample list" in resp.get_data(as_text=True)
        assert world['db'].get_demo_funnel_lead(lead_id)['status'] != 'demo_funnel'
        assert world['db'].is_email_suppressed(STRANGER) is True

    def test_one_click_post_stops_the_lead_with_a_bare_200(self, world):
        import web_server
        lead_id, token = self._lead(world)
        resp = web_server.app.test_client().post(
            f'/mothers-day/stop?t={token}',
            data={'List-Unsubscribe': 'One-Click'})
        assert resp.status_code == 200 and resp.get_data() == b''
        assert world['db'].get_demo_funnel_lead(lead_id)['status'] != 'demo_funnel'

    def test_bad_token_writes_nothing(self, world):
        import web_server
        lead_id, _ = self._lead(world)
        resp = web_server.app.test_client().post(
            '/mothers-day/stop?t=bogus', data={'confirm': '1'})
        assert resp.status_code == 404
        assert world['db'].get_demo_funnel_lead(lead_id)['status'] == 'demo_funnel'


# ------------------------------------------------------------- ratchet -----

# Files that call send_email / sendgrid_send / email_service.send_email
# directly, and why each is allowed to. A new file here must be classified:
#   CUSTOMER: sends through send_customer_email or carries its own signed link
#             and headers, and is covered by a test above.
#   FOUNDER:  mail to the founder only (alerts, reports, previews), no link.
SEND_SITE_FILES = {
    # CUSTOMER
    'email_service.py': 'CUSTOMER (send_customer_email wraps send_email)',
    'digest_sender.py': 'CUSTOMER (the letter: per-recipient swap + headers)',
    'lifecycle.py': 'CUSTOMER (_send_lifecycle adds footer + headers)',
    'drip_scheduler.py': 'CUSTOMER (send_customer_email)',
    'demo_funnel.py': 'CUSTOMER (lead stop link + headers)',
    'rollout_announcement.py': 'CUSTOMER (send_customer_email)',
    'calendar_connect.py': 'CUSTOMER (send_customer_email)',
    'web_server.py': 'CUSTOMER + admin previews (see below)',
    # FOUNDER
    'oneshot_digest.py': 'FOUNDER (shadow copy to NOTIFY_EMAIL)',
    'sms_moments.py': 'FOUNDER (morning recap to NOTIFY_EMAIL)',
    'founder_ops.py': 'FOUNDER (alert outbox)',
    'gmail_client.py': 'DEAD (GmailClient.send_email has no caller; the '
                       'letter goes through Resend)',
    'founder_notify.py': 'FOUNDER',
    'notifications.py': 'FOUNDER',
    'business_report.py': 'FOUNDER',
    'business_report_repairs.py': 'FOUNDER',
    'coverage_sweep.py': 'FOUNDER',
    'digest_policy_gate.py': 'FOUNDER',
    'simple_letter_daily.py': 'FOUNDER (simple test letter to NOTIFY_EMAIL)',
    'verified_reader_daily.py': 'FOUNDER (verified-reader test letter copy to NOTIFY_EMAIL, never the family)',
}

_SEND_CALL = re.compile(
    r'(?<![\w.])(?:email_service\.)?(?:send_email|sendgrid_send)\(|'
    r'import send_email|send_email as sendgrid_send')


class TestEverySendSiteIsAccountedFor:

    def test_no_unclassified_file_sends_email(self):
        found = set()
        for root, dirs, files in os.walk(REPO):
            dirs[:] = [d for d in dirs if d not in (
                'tests', 'scripts', 'docs', '.git', '.claude', 'node_modules',
                'migrations', 'static', 'templates')]
            for f in files:
                if f.endswith('.py'):
                    path = os.path.join(root, f)
                    rel = os.path.relpath(path, REPO)
                    if _SEND_CALL.search(open(path, encoding='utf-8').read()):
                        found.add(rel)
        unclassified = sorted(found - set(SEND_SITE_FILES))
        assert not unclassified, (
            'These files send email but are not classified in SEND_SITE_FILES '
            f'of this test: {unclassified}. A customer email must go through '
            'email_service.send_customer_email and be added to CUSTOMER_EMAILS.')

    def test_customer_senders_in_email_service_use_the_wrapper(self):
        """The only direct send_email( calls left in email_service.py are the
        wrapper itself and the unsubscribe rescue note, which IS the
        unsubscribe."""
        src = open(os.path.join(REPO, 'email_service.py')).read()
        direct = re.findall(r'^\s*(?:return |result = )?send_email\(', src,
                            re.MULTILINE)
        assert len(direct) == 2, direct

    def test_web_server_sends_to_customers_use_the_wrapper(self):
        """The admin routes that mail a real customer use the wrapper; what is
        left on bare send_email is an admin preview to the address the admin
        typed, or the waitlist confirmation (its own visible mailto link)."""
        src = open(os.path.join(REPO, 'web_server.py')).read()
        assert 'send_customer_email as send_email' in src
