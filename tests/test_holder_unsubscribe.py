"""The ACCOUNT HOLDER's unsubscribe: make the button work, and make it honest.

Backstory: a paying customer (2026-07-29) clicked Unsubscribe in his digest,
nothing happened, and he had to email the founder to get his digest stopped.
Two defects, both confirmed from the bytes of a real delivered digest:

  1. The v2 footer renders a BARE `{base}/unsubscribe` with no ?u=&t=. The
     route requires both, so valid=False and every holder who clicks it gets
     "This link didn't work".
  2. Even tokenized, /unsubscribe governs ANNOUNCEMENT blasts only. Its own
     copy says "Your daily digest keeps arriving as usual". So the thing he
     actually wanted stopped could not be stopped.

These tests pin the fix end to end: the RENDERED footer carries a verifying
token, GET never writes, each POST action does exactly its own thing, RFC 8058
one-click keeps working and stops the DIGEST, billing is never touched, and
with the flag off every byte is what ships today.

Everything new is behind HOLDER_UNSUBSCRIBE_FIX (kill switch; unset = ON since
2026-10-07, `0` restores the pre-fix behavior).
"""

import pytest


# ---------------------------------------------------------------- helpers ---

def _capture_sends(monkeypatch):
    """Monkeypatch the Resend wrapper and collect every outbound send.

    digest_sender imports send_email from email_service INSIDE the send loop,
    so patching the module attribute intercepts the canonical path.
    """
    import email_service
    sent = []

    def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                   from_email=None, from_name=None, idempotency_key=None):
        sent.append({
            'to': to, 'subject': subject, 'html': html_body,
            'text': text_body, 'headers': extra_headers or {},
            'idempotency_key': idempotency_key,
        })
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    return sent


def _parsed():
    from datetime import datetime, timedelta
    today = datetime.now().date()
    concert = (today + timedelta(days=5)).strftime('%Y-%m-%d')
    slip = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    return {
        'summary': 'Two events and one action item this week.',
        'events': [{
            'title': 'Spring Concert', 'date': concert, 'child': 'Jack',
            'location': 'School Auditorium', 'all_day': False,
            'source_subject': 'Spring Concert Reminder',
        }],
        'action_items': [{
            'task': 'Sign permission slip', 'child': 'Jack',
            'deadline': slip, 'urgency': 'high',
            'source_subject': 'Field Trip Permission',
        }],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _run_digest(db, uid, to_emails, monkeypatch, flag_on):
    """Drive the CANONICAL send path (DigestSender.generate_and_send) and
    return the captured per-recipient sends. Not /admin/render-digest."""
    from digest_sender import DigestSender
    monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1' if flag_on else '0')
    sent = _capture_sends(monkeypatch)
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=db, user_id=uid)
    sender.generate_and_send(to_emails, _parsed(), 3)
    return sent


def _by_addr(sent, addr):
    for s in sent:
        if s['to'] == addr:
            return s
    raise AssertionError(f'no send captured for {addr}: {[s["to"] for s in sent]}')


_BARE_FOOTER_ANCHOR = ('<a href="https://dailynest.io/unsubscribe" '
                       'style="color:#8a8a94;text-decoration:none;">'
                       'Unsubscribe</a>')

# Every column that could cost the customer money or lose their plan. None of
# them may be written by any unsubscribe action.
_BILLING_COLUMNS = ('stripe_customer_id', 'stripe_subscription_id',
                    'subscription_status', 'billing_tier', 'trial_ends_at')


def _billing_snapshot(db, uid):
    row = db.get_user(uid) or {}
    return {c: row.get(c) for c in _BILLING_COLUMNS}


# ------------------------------------------------------------------ token ---

class TestHolderTokenIdentity:

    def test_token_round_trips(self, temp_db):
        from email_service import (signed_unsubscribe_url,
                                   verify_unsubscribe_token)
        uid = temp_db.create_user('holder@x.com', 'g-1', 'Holder')
        other = temp_db.create_user('other@x.com', 'g-2', 'Other')
        url = signed_unsubscribe_url(uid)
        assert url.startswith('https://dailynest.io/unsubscribe?u=')
        tok = url.split('&t=')[1]
        assert verify_unsubscribe_token(uid, tok) is True
        # A leaked link can't opt out a different account.
        assert verify_unsubscribe_token(other, tok) is False

    @pytest.mark.parametrize('bad', [
        '', 'deadbeef', 'x' * 32, '0123456789abcdef0123456789abcdef',
    ])
    def test_tampered_token_rejected(self, temp_db, bad):
        from email_service import verify_unsubscribe_token
        uid = temp_db.create_user('holder2@x.com', 'g-3', 'Holder')
        assert verify_unsubscribe_token(uid, bad) is False

    def test_secret_rotation_invalidates_old_tokens(self, temp_db,
                                                    monkeypatch):
        from email_service import (signed_unsubscribe_url,
                                   verify_unsubscribe_token)
        uid = temp_db.create_user('holder3@x.com', 'g-4', 'Holder')
        monkeypatch.setenv('SECRET_KEY', 'secret-one')
        tok = signed_unsubscribe_url(uid).split('&t=')[1]
        assert verify_unsubscribe_token(uid, tok) is True
        monkeypatch.setenv('SECRET_KEY', 'secret-two')
        assert verify_unsubscribe_token(uid, tok) is False


# ------------------------------------------------------------ the flag ------

class TestFlagDefault:

    def test_flag_defaults_on(self, monkeypatch):
        # 2026-10-07: every customer email carries a link that can stop it.
        from email_service import holder_unsubscribe_fix_enabled
        monkeypatch.delenv('HOLDER_UNSUBSCRIBE_FIX', raising=False)
        assert holder_unsubscribe_fix_enabled() is True

    @pytest.mark.parametrize('val,expected', [
        ('1', True), ('true', True), ('YES', True), ('on', True),
        ('0', False), ('false', False), ('no', False), ('OFF', False),
        ('', True), ('maybe', True),
    ])
    def test_flag_parsing(self, monkeypatch, val, expected):
        from email_service import holder_unsubscribe_fix_enabled
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', val)
        assert holder_unsubscribe_fix_enabled() is expected


# --------------------------------------------------------- rendered digest ---

class TestRenderedDigestFooter:
    """Rendered BYTES off the canonical send path, not parser dicts."""

    def test_flag_off_is_byte_identical_to_today(self, temp_db, monkeypatch):
        uid = temp_db.create_user('holder@example.com', 'g-h', 'Holder Parent')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=False)
        holder = _by_addr(sent, 'holder@example.com')
        # Today's (defective) state: the bare untokenized anchor.
        assert _BARE_FOOTER_ANCHOR in holder['html']
        assert '/unsubscribe?u=' not in holder['html']
        assert 'Manage or stop these emails' not in (holder['text'] or '')
        assert holder['headers']['List-Unsubscribe'] == \
            '<https://dailynest.io/settings>'

    def test_untokenized_link_regression_footer_carries_a_real_token(
            self, temp_db, monkeypatch):
        """THE defect. With the fix on, the rendered footer link must carry a
        token that actually verifies, not a bare /unsubscribe."""
        from email_service import verify_unsubscribe_token
        uid = temp_db.create_user('holder@example.com', 'g-h2', 'Holder')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        html = _by_addr(sent, 'holder@example.com')['html']
        assert _BARE_FOOTER_ANCHOR not in html
        assert f'/unsubscribe?u={uid}&t=' in html
        tok = html.split(f'/unsubscribe?u={uid}&t=')[1].split('"')[0]
        assert verify_unsubscribe_token(uid, tok) is True
        # Label is unchanged; only the destination is fixed.
        assert '>Unsubscribe</a>' in html

    def test_text_part_gets_a_working_link_too(self, temp_db, monkeypatch):
        from email_service import verify_unsubscribe_token
        uid = temp_db.create_user('holder@example.com', 'g-h3', 'Holder')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        text = _by_addr(sent, 'holder@example.com')['text'] or ''
        assert f'/unsubscribe?u={uid}&t=' in text
        tok = text.split(f'/unsubscribe?u={uid}&t=')[1].strip().split()[0]
        assert verify_unsubscribe_token(uid, tok) is True

    def test_list_unsubscribe_header_points_at_the_working_url(
            self, temp_db, monkeypatch):
        uid = temp_db.create_user('holder@example.com', 'g-h4', 'Holder')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        hdr = _by_addr(sent, 'holder@example.com')['headers']
        assert f'/unsubscribe?u={uid}&t=' in hdr['List-Unsubscribe']
        # &a=digest is what makes native one-click stop the DIGEST.
        assert hdr['List-Unsubscribe'].endswith('&a=digest>')
        assert hdr['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'

    def test_recipient_copy_never_gets_the_holder_token(self, temp_db,
                                                        monkeypatch):
        """A co-parent must never receive a link keyed to the holder's
        user_id; that would let them stop the holder's digest."""
        uid = temp_db.create_user('holder@example.com', 'g-h5', 'Holder')
        temp_db.add_recipient(uid, 'coparent@example.com', 'Ricky')
        sent = _run_digest(temp_db, uid,
                           ['holder@example.com', 'coparent@example.com'],
                           monkeypatch, flag_on=True)
        recip = _by_addr(sent, 'coparent@example.com')
        assert f'u={uid}' not in recip['html']
        assert f'u={uid}' not in (recip['text'] or '')
        assert f'u={uid}' not in recip['headers']['List-Unsubscribe']

    def test_holder_who_is_also_a_recipient_row_still_gets_the_holder_link(
            self, temp_db, monkeypatch):
        uid = temp_db.create_user('holder@example.com', 'g-h6', 'Holder')
        temp_db.add_recipient(uid, 'holder@example.com', 'Holder')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        html = _by_addr(sent, 'holder@example.com')['html']
        assert f'/unsubscribe?u={uid}&t=' in html
        assert '/unsubscribe/recipient' not in html

    def test_footer_swap_fails_open_on_unknown_footer_shape(self):
        from digest_sender import apply_holder_unsubscribe_footer
        html, text = apply_holder_unsubscribe_footer(
            '<p>a digest with no footer anchor</p>', 'plain text',
            'https://dailynest.io', 'https://dailynest.io/unsubscribe?u=1&t=2')
        assert html == '<p>a digest with no footer anchor</p>'

    def test_footer_swap_no_url_is_a_noop(self):
        from digest_sender import apply_holder_unsubscribe_footer
        assert apply_holder_unsubscribe_footer(
            '<p>x</p>', 'y', 'https://dailynest.io', '') == ('<p>x</p>', 'y')

    def test_footer_swap_never_raises_on_junk_input(self):
        from digest_sender import apply_holder_unsubscribe_footer
        for bad_html, bad_text in ((None, None), (b'bytes', 12), ({}, [])):
            html, text = apply_holder_unsubscribe_footer(
                bad_html, bad_text, 'https://dailynest.io',
                'https://dailynest.io/unsubscribe?u=1&t=2')
            assert html == bad_html


# ------------------------------------------------------------ GET is safe ---

class TestGetNeverMutates:

    def _url(self, uid):
        from email_service import signed_unsubscribe_url
        return signed_unsubscribe_url(uid).replace('https://dailynest.io', '')

    def test_get_writes_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('get@example.com', 'g-g1', 'Get')
        before = temp_db.get_user(uid)
        with app.test_request_context(self._url(uid), method='GET'):
            page = unsubscribe()
        after = temp_db.get_user(uid)
        assert after['is_active'] == before['is_active'] == 1
        assert after.get('email_unsubscribed_at') is None
        assert temp_db.get_pause_until(uid) is None
        assert 'Taking a break?' in page

    def test_get_offers_pause_first_and_cancel_last(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('get2@example.com', 'g-g2', 'Get')
        with app.test_request_context(self._url(uid), method='GET'):
            page = unsubscribe()
        assert 'Taking a break?' in page
        assert 'Pause for a vacation' in page
        assert 'Pause for summer (1 to 3 months)' in page
        assert 'Cancel my account' in page
        assert 'value="pause_menu"' in page
        assert 'value="summer_menu"' in page
        assert 'value="cancel_menu"' in page
        # Cancel is last, not the first blue button. Stop is no longer
        # on the front door (it lives behind the survey).
        assert 'value="stop_digest"' not in page
        assert 'Stop daily digests and cancel my account' not in page
        pause_at = page.find('value="pause_menu"')
        summer_at = page.find('value="summer_menu"')
        cancel_at = page.find('value="cancel_menu"')
        assert 0 < pause_at < summer_at < cancel_at
        # The undo button only appears once digests are actually stopped.
        assert 'value="start_digest"' not in page
        # "Announcement emails" was rejected as internal jargon and the
        # category is paused (CRM_EMAILS_PAUSED). It must not come back.
        assert 'announcement' not in page.lower()
        assert 'value="announcements"' not in page
        # No dark patterns, no em-dashes in the customer-facing copy.
        assert 'are you sure' not in page.lower()
        assert '—' not in page and '&mdash;' not in page

    def test_pause_menu_is_a_read_only_step(self, app, temp_db, monkeypatch):
        """Button B navigates. It must not write anything."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('menu@example.com', 'g-g4', 'Menu')
        with app.test_request_context(self._url(uid), method='POST',
                                      data={'action': 'pause_menu'}):
            page = unsubscribe()
        assert 'How long for vacation?' in page
        assert 'value="pause_1week"' in page
        assert 'value="pause_2weeks"' in page
        assert 'value="pause_until"' in page
        assert 'type="date"' in page
        assert temp_db.get_pause_until(uid) is None
        assert temp_db.get_user(uid)['is_active'] == 1
        assert '—' not in page and '&mdash;' not in page

    def test_invalid_token_get_shows_bad_link_and_writes_nothing(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('bad@example.com', 'g-g3', 'Bad')
        with app.test_request_context(f'/unsubscribe?u={uid}&t=nope',
                                      method='GET'):
            page = unsubscribe()
        assert "Stop DailyNest emails" in page
        assert 'name="rescue_email"' in page
        assert temp_db.get_user(uid)['is_active'] == 1
        assert temp_db.get_user(uid).get('email_unsubscribed_at') is None

    def test_empty_token_rejected(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        with app.test_request_context('/unsubscribe', method='GET'):
            page = unsubscribe()
        assert "Stop DailyNest emails" in page
        assert 'name="rescue_email"' in page

    def test_valid_token_for_a_deleted_account_shows_bad_link(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from email_service import signed_unsubscribe_url
        from web_server import unsubscribe
        url = signed_unsubscribe_url('ghost-user-id').replace(
            'https://dailynest.io', '')
        with app.test_request_context(url, method='GET'):
            assert "This link didn't work" in unsubscribe()


# -------------------------------------------------------------- the writes ---

class TestPostActions:
    """Each action does exactly its own thing and nothing else."""

    def _ctx(self, uid):
        from email_service import signed_unsubscribe_url
        return signed_unsubscribe_url(uid).replace('https://dailynest.io', '')

    def _post(self, app, uid, action, **fields):
        from web_server import unsubscribe
        data = {'action': action}
        data.update(fields)
        with app.test_request_context(self._ctx(uid), method='POST',
                                      data=data):
            return unsubscribe()

    def test_stop_digest_sets_digests_stopped_at_only(self, app, temp_db,
                                                      monkeypatch):
        """THE dead-button fix (2026-07-30): stopping writes
        digests_stopped_at, NOT is_active. is_active means "account
        deactivated" and the remember-cookie restore refuses those, which is
        what trapped stopped customers out of the one-click undo."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stop@example.com', 'g-p1', 'Stop')
        billing_before = _billing_snapshot(temp_db, uid)
        page = self._post(app, uid, 'stop_digest')
        row = temp_db.get_user(uid)
        assert row.get('digests_stopped_at') is not None
        assert temp_db.digests_stopped(uid) is True
        # and NOTHING else — is_active is NOT the stop switch anymore.
        assert row['is_active'] == 1
        assert row.get('email_unsubscribed_at') is None
        assert temp_db.get_pause_until(uid) is None
        assert _billing_snapshot(temp_db, uid) == billing_before
        assert 'Your daily digests have stopped' in page
        # The undo is offered right on the result page, no login.
        assert 'value="start_digest"' in page
        assert 'Start digests again' in page

    def test_stop_digest_result_offers_the_existing_cancel_flow(
            self, app, temp_db, monkeypatch):
        """The button promised "and cancel my account", so the result page has
        to be explicit that the emails stopped, the ACCOUNT did not, and where
        to finish. It must point at the EXISTING deletion flow, not a new one,
        and it must explain the sign-in wall in plain words."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stop2@example.com', 'g-p1b', 'Stop')
        page = self._post(app, uid, 'stop_digest')
        assert '/account/delete-flow' in page
        assert 'Cancel my account' in page
        assert "Your account isn't cancelled yet" in page
        assert 'sign in' in page
        assert 'forwarded' in page
        # We do NOT build a parallel cancellation path.
        assert '/billing/portal' not in page
        assert '—' not in page and '&mdash;' not in page

    def test_stop_digest_does_not_delete_or_cancel_anything(
            self, app, temp_db, monkeypatch):
        """Stage 1 stops emails. It must not touch the account itself."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stop3@example.com', 'g-p1c', 'Stop')
        temp_db.update_user_billing(uid, stripe_customer_id='cus_keepme',
                                    stripe_subscription_id='sub_keepme')
        temp_db.add_child(uid, 'Jack')
        self._post(app, uid, 'stop_digest')
        row = temp_db.get_user(uid)
        assert row is not None                       # account still exists
        assert row['email'] == 'stop3@example.com'
        assert row['stripe_customer_id'] == 'cus_keepme'
        assert row['stripe_subscription_id'] == 'sub_keepme'
        assert len(temp_db.get_user_children(uid)) == 1   # nothing deleted

    @pytest.mark.parametrize('action,days', [
        ('pause_1week', 7), ('pause_2weeks', 14),
        ('pause_1month', 30), ('pause_2months', 60), ('pause_3months', 90),
    ])
    def test_fixed_pause_options_set_pause_until_only(self, app, temp_db,
                                                     monkeypatch, action,
                                                     days):
        from datetime import datetime, timedelta
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user(f'{action}@example.com', f'g-{action}', 'P')
        billing_before = _billing_snapshot(temp_db, uid)
        page = self._post(app, uid, action)
        expected = (datetime.now().date() + timedelta(days=days)).strftime(
            '%Y-%m-%d')
        assert temp_db.get_pause_until(uid) == expected
        assert temp_db.is_paused(uid) is True
        # and NOTHING else
        row = temp_db.get_user(uid)
        assert row['is_active'] == 1
        assert row.get('email_unsubscribed_at') is None
        assert _billing_snapshot(temp_db, uid) == billing_before
        assert 'Paused until' in page

    def test_pick_dates_sets_the_chosen_date(self, app, temp_db, monkeypatch):
        from datetime import datetime, timedelta
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('picker@example.com', 'g-pick', 'Picker')
        target = datetime.now().date() + timedelta(days=23)
        page = self._post(app, uid, 'pause_until',
                          until=target.strftime('%Y-%m-%d'))
        assert temp_db.get_pause_until(uid) == target.strftime('%Y-%m-%d')
        assert temp_db.get_user(uid)['is_active'] == 1
        assert 'Paused until' in page

    @pytest.mark.parametrize('offset_days', [0, -3, 61, 400])
    def test_pick_dates_rejects_out_of_range_and_writes_nothing(
            self, app, temp_db, monkeypatch, offset_days):
        """Same window as /settings/pause/set: tomorrow through 60 days out."""
        from datetime import datetime, timedelta
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user(f'r{offset_days}@example.com',
                                  f'g-r{offset_days}', 'R')
        bad = datetime.now().date() + timedelta(days=offset_days)
        page = self._post(app, uid, 'pause_until',
                          until=bad.strftime('%Y-%m-%d'))
        assert temp_db.get_pause_until(uid) is None
        assert 'How long for vacation?' in page            # back to the menu, no write

    @pytest.mark.parametrize('junk', ['', 'not-a-date', '2026-13-45', 'x' * 40])
    def test_pick_dates_rejects_junk_and_writes_nothing(self, app, temp_db,
                                                        monkeypatch, junk):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user(f'j{len(junk)}@example.com',
                                  f'g-j{len(junk)}', 'J')
        page = self._post(app, uid, 'pause_until', until=junk)
        assert temp_db.get_pause_until(uid) is None
        assert 'How long for vacation?' in page

    def test_unknown_action_writes_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('unk@example.com', 'g-p4', 'Unk')
        page = self._post(app, uid, 'delete_everything')
        row = temp_db.get_user(uid)
        assert row['is_active'] == 1
        assert row.get('email_unsubscribed_at') is None
        assert temp_db.get_pause_until(uid) is None
        assert 'Taking a break?' in page

    def test_invalid_token_post_writes_nothing(self, app, temp_db,
                                               monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('badpost@example.com', 'g-p5', 'Bad')
        with app.test_request_context(f'/unsubscribe?u={uid}&t=nope',
                                      method='POST',
                                      data={'action': 'stop_digest'}):
            page = unsubscribe()
        assert "Stop DailyNest emails" in page
        assert temp_db.get_user(uid)['is_active'] == 1
        assert temp_db.digests_stopped(uid) is False

    def test_stop_digest_is_idempotent(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('twice@example.com', 'g-p6', 'Twice')
        self._post(app, uid, 'stop_digest')
        self._post(app, uid, 'stop_digest')
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_user(uid)['is_active'] == 1

    def test_start_digest_clears_the_stop_and_nothing_else(self, app, temp_db,
                                                           monkeypatch):
        """The undo. Clears ONLY digests_stopped_at — it never re-activates a
        deactivated account and never touches billing."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('undo@example.com', 'g-p7', 'Undo')
        billing_before = _billing_snapshot(temp_db, uid)
        self._post(app, uid, 'stop_digest')
        assert temp_db.digests_stopped(uid) is True
        page = self._post(app, uid, 'start_digest')
        assert temp_db.digests_stopped(uid) is False
        row = temp_db.get_user(uid)
        assert row['is_active'] == 1
        assert row.get('email_unsubscribed_at') is None
        assert _billing_snapshot(temp_db, uid) == billing_before
        assert 'Your daily digests are back on' in page
        assert '—' not in page and '&mdash;' not in page

    def test_start_digest_never_reactivates_a_deactivated_account(
            self, app, temp_db, monkeypatch):
        """A Stripe-cancel / admin deactivation (is_active=0) is a different
        concept; the emailed undo button must not undo IT."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('deact@example.com', 'g-p8', 'Deact')
        temp_db.update_user(uid, is_active=0)          # admin/Stripe stop
        temp_db.set_digests_stopped(uid, True)
        self._post(app, uid, 'start_digest')
        row = temp_db.get_user(uid)
        assert temp_db.digests_stopped(uid) is False   # marker cleared
        assert row['is_active'] == 0                   # deactivation stands

    def test_choice_page_offers_the_undo_when_stopped(self, app, temp_db,
                                                      monkeypatch):
        """Re-opening the tokenized link after stopping must be the way back
        in: Start digests again leads, the stop button is gone."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('again@example.com', 'g-p9', 'Again')
        self._post(app, uid, 'stop_digest')
        with app.test_request_context(self._ctx(uid), method='GET'):
            page = unsubscribe()
        assert 'Your daily digests are currently stopped' in page
        assert 'value="start_digest"' in page
        assert 'value="stop_digest"' not in page
        assert 'value="pause_menu"' in page            # pause still offered
        assert 'value="summer_menu"' in page
        assert 'value="cancel_menu"' in page
        # GET wrote nothing: still stopped until they press the button.
        assert temp_db.digests_stopped(uid) is True

    def _household(self, temp_db):
        primary = temp_db.create_user('sprimary@example.com', 'g-sp1', 'P')
        partner = temp_db.create_user('spartner@example.com', 'g-sp2', 'Q')
        hh_id = temp_db.get_user(primary).get('household_id')
        assert hh_id
        temp_db.update_user(partner, household_id=hh_id, role='partner')
        return primary, partner

    def test_partner_stop_never_stops_the_household_primary(
            self, app, temp_db, monkeypatch):
        """A partner's link stops THEIR OWN copy. The pause / stop actions
        resolve shared state to the primary, so they must not run for a
        partner at all (Astra review of PR 616)."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        primary, partner = self._household(temp_db)
        for action in ('stop_digest', 'cancel_finish', 'pause_2weeks',
                       'pause_1month', 'cancel_stay'):
            self._post(app, partner, action)
        assert temp_db.digests_stopped(primary) is False
        assert temp_db.digests_stopped(partner) is False
        assert temp_db.get_pause_until(primary) is None
        assert temp_db.get_pause_until(partner) is None
        assert temp_db.digest_copy_stopped(partner) is False

    def test_partner_stop_my_copy_writes_only_their_own_row(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        primary, partner = self._household(temp_db)
        page = self._post(app, partner, 'stop_my_copy')
        assert temp_db.digest_copy_stopped(partner) is True
        assert temp_db.digest_copy_stopped(primary) is False
        assert temp_db.digests_stopped(primary) is False
        assert 'Everyone else on the household still gets theirs' in page
        self._post(app, partner, 'start_my_copy')
        assert temp_db.digest_copy_stopped(partner) is False

    def test_partner_landing_page_says_it_stops_only_their_copy(
            self, app, temp_db, monkeypatch):
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        primary, partner = self._household(temp_db)
        url = signed_unsubscribe_url(partner).replace(
            'https://dailynest.io', '')
        with app.test_request_context(url, method='GET'):
            page = unsubscribe()
        assert 'Stop your copy?' in page
        assert 'to this address only' in page
        assert 'value="stop_my_copy"' in page
        # No household-wide controls on a partner's page, and GET writes nothing.
        for household_action in ('pause_menu', 'summer_menu', 'cancel_menu',
                                 'stop_digest'):
            assert f'value="{household_action}"' not in page
        assert temp_db.digest_copy_stopped(partner) is False

    def test_primarys_own_link_still_offers_pause_and_cancel(
            self, app, temp_db, monkeypatch):
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        primary, partner = self._household(temp_db)
        url = signed_unsubscribe_url(primary).replace(
            'https://dailynest.io', '')
        with app.test_request_context(url, method='GET'):
            page = unsubscribe()
        assert 'value="pause_menu"' in page
        assert 'value="cancel_menu"' in page
        assert 'value="stop_my_copy"' not in page

    def test_partner_one_click_header_stops_their_copy_only(
            self, app, temp_db, monkeypatch):
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        primary, partner = self._household(temp_db)
        url = signed_unsubscribe_url(partner).replace(
            'https://dailynest.io', '') + '&a=digest'
        with app.test_request_context(url, method='POST'):
            resp = unsubscribe()
        assert resp == ('', 200)
        assert temp_db.digest_copy_stopped(partner) is True
        assert temp_db.digests_stopped(primary) is False
        assert temp_db.digests_stopped(partner) is False


class TestUnsubscribeRetentionLadder:
    """Unsubscribe is a fork: vacation, summer, then cancel with a why-survey
    and a stay-free offer. Cancel last. Founder 2026-08-21."""

    def _ctx(self, uid):
        from email_service import signed_unsubscribe_url
        return signed_unsubscribe_url(uid).replace('https://dailynest.io', '')

    def _post(self, app, uid, action, **fields):
        from web_server import unsubscribe
        data = {'action': action}
        data.update(fields)
        with app.test_request_context(self._ctx(uid), method='POST',
                                      data=data):
            return unsubscribe()

    def test_summer_menu_is_read_only(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('summer@example.com', 'g-sum', 'S')
        page = self._post(app, uid, 'summer_menu')
        assert 'Pause for summer' in page
        assert 'value="pause_1month"' in page
        assert 'value="pause_2months"' in page
        assert 'value="pause_3months"' in page
        assert temp_db.get_pause_until(uid) is None
        assert temp_db.get_user(uid)['is_active'] == 1
        assert '—' not in page and '&mdash;' not in page

    def test_cancel_menu_is_read_only_and_asks_why(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('why@example.com', 'g-why', 'W')
        page = self._post(app, uid, 'cancel_menu')
        assert 'Mind telling us why?' in page
        assert 'value="too_expensive"' in page
        assert 'value="cancel_reason"' in page
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.get_user(uid)['is_active'] == 1
        assert '—' not in page and '&mdash;' not in page

    def test_cancel_reason_logs_and_offers_a_free_year(
            self, app, temp_db, monkeypatch):
        import json
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('offer@example.com', 'g-off', 'O')
        page = self._post(app, uid, 'cancel_reason', reason='too_expensive')
        assert 'Want to stay?' in page
        assert 'A year is on us' in page
        assert 'value="cancel_stay"' in page
        assert 'value="cancel_finish"' in page
        # Survey logged, digest still running, billing untouched.
        assert temp_db.digests_stopped(uid) is False
        with temp_db._connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT detail FROM digest_quality_events "
                        "WHERE user_id = ? AND kind = 'deletion_reason'",
                        (uid,))
            rows = [json.loads(r[0]) for r in cur.fetchall()]
        assert rows == [{'reason': 'too_expensive', 'note': '',
                         'source': 'unsubscribe'}]

    def test_kids_dont_need_skips_the_offer_and_stops_mail(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('aged@example.com', 'g-age', 'A')
        page = self._post(app, uid, 'cancel_reason', reason='kids_dont_need')
        assert 'Want to stay?' not in page
        assert 'Your daily digests have stopped' in page
        assert temp_db.digests_stopped(uid) is True
        assert '/account/delete-flow' in page

    def test_skip_survey_still_offers_the_free_year(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('skip@example.com', 'g-sk', 'K')
        page = self._post(app, uid, 'cancel_reason', skip='1')
        assert 'Want to stay?' in page
        assert temp_db.digests_stopped(uid) is False

    def test_cancel_stay_grants_the_year_and_keeps_the_digest(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stay@example.com', 'g-stay', 'Stay')
        billing_before = _billing_snapshot(temp_db, uid)
        resp = self._post(app, uid, 'cancel_stay')
        assert getattr(resp, 'status_code', None) == 303
        loc = resp.headers['Location']
        assert 'stayed=1' in loc
        from urllib.parse import urlparse
        parsed = urlparse(loc)
        path = parsed.path + ('?' + parsed.query if parsed.query else '')
        from web_server import unsubscribe
        with app.test_request_context(path, method='GET'):
            page = unsubscribe()
        assert "You're staying" in page
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.get_pause_until(uid) is None
        after = _billing_snapshot(temp_db, uid)
        assert after['stripe_subscription_id'] == billing_before['stripe_subscription_id']
        assert after['stripe_customer_id'] == billing_before['stripe_customer_id']
        # The stay grant is the one billing write: a year of trial.
        assert after['trial_ends_at'] != billing_before['trial_ends_at']
        assert '—' not in page and '&mdash;' not in page

    def test_cancel_stay_turns_mail_back_on(self, app, temp_db, monkeypatch):
        """Bugbot: cancel_stay said mail keeps coming but left
        digests_stopped_at set if they had already stopped."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stay2@example.com', 'g-st2', 'Stay')
        temp_db.set_digests_stopped(uid, True)
        self._post(app, uid, 'cancel_stay')
        assert temp_db.digests_stopped(uid) is False

    def test_cancel_stay_refresh_does_not_stack_the_year(
            self, app, temp_db, monkeypatch):
        """Bugbot: a second POST (double-click / refresh) must not add
        another 365 days."""
        from datetime import datetime, timedelta
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('stay3@example.com', 'g-st3', 'Stay')
        base = datetime.now().replace(microsecond=0) + timedelta(days=10)
        temp_db.update_user_billing(uid, trial_ends_at=base.isoformat())
        self._post(app, uid, 'cancel_stay')
        first = temp_db.get_user(uid)['trial_ends_at']
        resp2 = self._post(app, uid, 'cancel_stay')
        assert getattr(resp2, 'status_code', None) == 303
        assert temp_db.get_user(uid)['trial_ends_at'] == first
        with temp_db._connection() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM digest_quality_events "
                "WHERE user_id = ? AND kind = 'retention_offer_accepted'",
                (uid,)).fetchone()[0]
        assert n == 1

    def test_cancel_finish_stops_mail_and_points_at_delete_flow(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = temp_db.create_user('fin@example.com', 'g-fin', 'F')
        page = self._post(app, uid, 'cancel_finish')
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_user(uid)['is_active'] == 1
        assert '/account/delete-flow' in page
        assert 'Cancel my account' in page


# ------------------------------------------------------ RFC 8058 one-click ---

class TestOneClick:
    """Gmail's native Unsubscribe button: bare POST, no form body, wants 2xx.

    PINNED DECISION: on a DAILY digest, that press stops the DIGEST. The
    marker lives in the URL (&a=digest) because a bare one-click POST has no
    body to carry intent, and only the digest's List-Unsubscribe header sets
    it. Announcement blasts keep today's announcement-only behavior.
    """

    def _url(self, uid, suffix=''):
        from email_service import signed_unsubscribe_url
        return signed_unsubscribe_url(uid).replace(
            'https://dailynest.io', '') + suffix

    def test_one_click_from_a_digest_stops_the_digest(self, app, temp_db,
                                                      monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('oc1@example.com', 'g-o1', 'OC')
        billing_before = _billing_snapshot(temp_db, uid)
        with app.test_request_context(self._url(uid, '&a=digest'),
                                      method='POST'):
            body, status = unsubscribe()
        assert (body, status) == ('', 200)
        row = temp_db.get_user(uid)
        assert temp_db.digests_stopped(uid) is True
        assert row['is_active'] == 1          # never the deactivation column
        assert row.get('email_unsubscribed_at') is None
        assert _billing_snapshot(temp_db, uid) == billing_before

    def test_one_click_without_the_marker_keeps_announcement_semantics(
            self, app, temp_db, monkeypatch):
        """An announcement blast's one-click must not stop the paid digest."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('oc2@example.com', 'g-o2', 'OC')
        with app.test_request_context(self._url(uid), method='POST'):
            body, status = unsubscribe()
        assert (body, status) == ('', 200)
        row = temp_db.get_user(uid)
        assert row['is_active'] == 1
        assert row.get('email_unsubscribed_at') is not None

    def test_one_click_with_bad_token_is_400_and_writes_nothing(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('oc3@example.com', 'g-o3', 'OC')
        with app.test_request_context(f'/unsubscribe?u={uid}&t=nope&a=digest',
                                      method='POST'):
            body, status = unsubscribe()
        assert (body, status) == ('', 400)
        assert temp_db.get_user(uid)['is_active'] == 1
        assert temp_db.digests_stopped(uid) is False

    def test_one_click_is_idempotent(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe
        uid = temp_db.create_user('oc4@example.com', 'g-o4', 'OC')
        for _ in range(2):
            with app.test_request_context(self._url(uid, '&a=digest'),
                                          method='POST'):
                body, status = unsubscribe()
            assert status == 200
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_user(uid)['is_active'] == 1


# ------------------------------------------------------------- flag OFF -----

class TestFlagOffIsTodaysBehavior:

    def test_get_still_mutates_announcements_with_flag_off(self, app, temp_db,
                                                           monkeypatch):
        """Today's behavior, warts and all. Rollback must restore it."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '0')
        from email_service import signed_unsubscribe_url
        from web_server import unsubscribe
        uid = temp_db.create_user('off1@example.com', 'g-f1', 'Off')
        url = signed_unsubscribe_url(uid).replace('https://dailynest.io', '')
        with app.test_request_context(url, method='GET'):
            page = unsubscribe()
        assert "You're unsubscribed" in page
        assert 'Your daily digest keeps arriving as usual' in page
        assert temp_db.get_user(uid).get('email_unsubscribed_at') is not None
        assert temp_db.get_user(uid)['is_active'] == 1

    def test_flag_off_never_even_calls_the_footer_swap(self, temp_db,
                                                       monkeypatch):
        """Structural proof that flag OFF leaves the rendered bytes untouched:
        booby-trap the swap so it explodes if the send path reaches it."""
        import digest_sender

        def _boom(*a, **k):
            raise AssertionError('footer swap ran with the flag OFF')

        monkeypatch.setattr(digest_sender, 'apply_holder_unsubscribe_footer',
                            _boom)
        uid = temp_db.create_user('off3@example.com', 'g-f3', 'Off')
        sent = _run_digest(temp_db, uid, ['off3@example.com'],
                           monkeypatch, flag_on=False)
        assert _BARE_FOOTER_ANCHOR in _by_addr(sent, 'off3@example.com')['html']

    def test_one_click_with_flag_off_never_stops_a_digest(self, app, temp_db,
                                                          monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '0')
        from email_service import signed_unsubscribe_url
        from web_server import unsubscribe
        uid = temp_db.create_user('off2@example.com', 'g-f2', 'Off')
        url = signed_unsubscribe_url(uid).replace('https://dailynest.io', '')
        with app.test_request_context(url + '&a=digest', method='POST'):
            body, status = unsubscribe()
        assert (body, status) == ('', 200)
        assert temp_db.get_user(uid)['is_active'] == 1


# ----------------------------------------------------- the loop, end to end ---

class TestClickLoopStopsTheDigest:

    def test_click_then_next_run_skips_the_user(self, app, temp_db,
                                                monkeypatch):
        """ACCEPTANCE ARTIFACT. Rendered bytes -> real Flask route -> the
        scheduler's own run function refusing to send."""
        from email_service import verify_unsubscribe_token
        from web_server import unsubscribe

        uid = temp_db.create_user('richard@example.com', 'g-loop', 'Richard')

        # 1. Canonical send. The holder's footer link is real.
        sent = _run_digest(temp_db, uid, ['richard@example.com'],
                           monkeypatch, flag_on=True)
        html = _by_addr(sent, 'richard@example.com')['html']
        link = ('https://dailynest.io/unsubscribe?u=' +
                html.split('/unsubscribe?u=')[1].split('"')[0])
        assert verify_unsubscribe_token(uid, link.split('&t=')[1]) is True

        # 2. He clicks it. GET writes nothing. Pause is first, cancel is last.
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        path = link.replace('https://dailynest.io', '')
        with app.test_request_context(path, method='GET'):
            page = unsubscribe()
        assert 'Taking a break?' in page
        assert 'Pause for a vacation' in page
        assert 'Cancel my account' in page
        assert temp_db.get_user(uid)['is_active'] == 1

        # 3. He goes through cancel and finishes. POST writes
        #    digests_stopped_at — NOT is_active, so his login (remember
        #    cookie included) still works and the undo stays reachable.
        with app.test_request_context(path, method='POST',
                                      data={'action': 'cancel_finish'}):
            unsubscribe()
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_user(uid)['is_active'] == 1

        # 4. The next scheduled run skips him: run_digest_for_household's
        #    digests-stopped gate (the replacement for the old active-member
        #    skip) refuses to send and records why on the digest_jobs row.
        hh_id = temp_db.get_user(uid).get('household_id')
        assert hh_id
        # He is still an ACTIVE member — stopping digests no longer
        # deactivates the account.
        assert temp_db.fetch_active_users_for_household(hh_id) != []

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent_after = _capture_sends(monkeypatch)
        assert main.run_digest_for_household(hh_id) is None
        assert sent_after == []
        last_job = temp_db.get_latest_digest_job(uid)
        assert last_job is not None
        assert last_job.get('status') == 'paused'
        assert 'digests stopped by account holder' in (last_job.get('error') or '')

    def test_stopping_the_digest_never_cancels_billing(self, app, temp_db,
                                                       monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from email_service import signed_unsubscribe_url
        from web_server import unsubscribe
        uid = temp_db.create_user('paying@example.com', 'g-bill', 'Paying')
        temp_db.update_user_billing(uid, stripe_customer_id='cus_123',
                                    stripe_subscription_id='sub_123')
        url = signed_unsubscribe_url(uid).replace('https://dailynest.io', '')
        for action in ('stop_digest', 'start_digest', 'pause_menu',
                       'pause_1week', 'pause_2weeks', 'pause_until',
                       'summer_menu', 'pause_1month', 'pause_3months',
                       'cancel_menu', 'cancel_finish'):
            with app.test_request_context(url, method='POST',
                                          data={'action': action}):
                unsubscribe()
        row = temp_db.get_user(uid)
        assert row['stripe_customer_id'] == 'cus_123'
        assert row['stripe_subscription_id'] == 'sub_123'

    def test_update_user_structurally_cannot_write_billing(self, temp_db):
        """Belt and braces on the above: the only write the stop-digest path
        makes is db.update_user, whose allowlist has no billing field in it,
        so a future typo can't reach Stripe state either."""
        import inspect
        from database import Database
        src = inspect.getsource(Database.update_user)
        for col in ('stripe_customer_id', 'stripe_subscription_id',
                    'subscription_status'):
            assert col not in src
