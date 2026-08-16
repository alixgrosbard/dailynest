"""Self-serve unsubscribe for DIGEST RECIPIENTS (co-parent / nanny).

Backstory: a recipient on someone else's account had to email the founder to
get off the digest (2026-07-29). The digest's visible footer link pointed at
{base}/unsubscribe with no ?u=&t= token — the account-holder marketing route —
so a recipient clicking it landed on "This link didn't work". The only real
exit was an admin endpoint.

These tests pin the fix end to end: the token identifies ONE digest_recipients
row (never the account holder), the route honors it without mutating on GET,
the send path stops delivering afterwards, and the ACCOUNT HOLDER's rendered
digest is byte-identical whether the flag is on or off.

Everything new is behind RECIPIENT_UNSUBSCRIBE_ENABLED (default OFF).
"""

import pytest
from datetime import date, timedelta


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



def _soon(days_ahead):
    """A date `days_ahead` in the future, as ISO.

    These fixtures used to hardcode 2026-08-15 / 2026-08-10. On
    2026-08-15 the calendar caught up with them: the to-do went
    past-dated and the event met the evening veto, so the briefing
    rendered EMPTY. An empty first briefing is handed to the
    quiet-start welcome email, which has no unsubscribe footer — so
    all ten footer tests here failed against an email they were never
    written about. Relative dates keep the digest non-empty on every
    future run, whatever the clock says.
    """
    return (date.today() + timedelta(days=days_ahead)).isoformat()


def _parsed():
    return {
        'summary': 'Two events and one action item this week.',
        'events': [{
            'title': 'Spring Concert', 'date': _soon(2), 'child': 'Jack',
            'location': 'School Auditorium', 'all_day': False,
            'source_subject': 'Spring Concert Reminder',
        }],
        'action_items': [{
            'task': 'Sign permission slip', 'child': 'Jack',
            'deadline': _soon(4), 'urgency': 'high',
            'source_subject': 'Field Trip Permission',
        }],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _run_digest(db, uid, to_emails, monkeypatch, flag_on):
    """Drive the CANONICAL send path (DigestSender.generate_and_send) and
    return the captured per-recipient sends. Not /admin/render-digest."""
    from digest_sender import DigestSender
    monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1' if flag_on else '')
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


# ------------------------------------------------------------------ token ---

class TestRecipientTokenIdentity:
    """The token must round-trip to exactly one digest_recipients row."""

    def test_token_resolves_to_exactly_one_recipient_row(self, temp_db):
        from email_service import (signed_recipient_unsubscribe_url,
                                   verify_recipient_unsubscribe_token)
        uid = temp_db.create_user('holder@x.com', 'g-1', 'Holder')
        rid_a = temp_db.add_recipient(uid, 'a@x.com', 'A Parent')
        rid_b = temp_db.add_recipient(uid, 'b@x.com', 'B Parent')
        assert rid_a != rid_b

        token_a = signed_recipient_unsubscribe_url(rid_a).split('&t=')[1]
        assert verify_recipient_unsubscribe_token(rid_a, token_a) is True
        assert verify_recipient_unsubscribe_token(rid_b, token_a) is False

    def test_token_is_keyed_to_recipient_not_account_holder(self, temp_db):
        # The whole point: a recipient has no account. The user-keyed token
        # must not validate as a recipient token and vice versa.
        from email_service import (signed_recipient_unsubscribe_url,
                                   verify_recipient_unsubscribe_token,
                                   signed_unsubscribe_url,
                                   verify_unsubscribe_token)
        uid = temp_db.create_user('holder2@x.com', 'g-2', 'Holder')
        rid = temp_db.add_recipient(uid, 'co@x.com', 'Co Parent')
        rtok = signed_recipient_unsubscribe_url(rid).split('&t=')[1]
        utok = signed_unsubscribe_url(uid).split('&t=')[1]
        assert verify_unsubscribe_token(uid, rtok) is False
        assert verify_recipient_unsubscribe_token(rid, utok) is False

    @pytest.mark.parametrize('bad', [
        '', 'deadbeef', 'x' * 32, '0123456789abcdef0123456789abcdef',
    ])
    def test_tampered_token_rejected(self, temp_db, bad):
        from email_service import verify_recipient_unsubscribe_token
        uid = temp_db.create_user('holder3@x.com', 'g-3', 'Holder')
        rid = temp_db.add_recipient(uid, 'co3@x.com', 'Co')
        assert verify_recipient_unsubscribe_token(rid, bad) is False

    def test_single_char_flip_rejected(self, temp_db):
        from email_service import (signed_recipient_unsubscribe_url,
                                   verify_recipient_unsubscribe_token)
        uid = temp_db.create_user('holder4@x.com', 'g-4', 'Holder')
        rid = temp_db.add_recipient(uid, 'co4@x.com', 'Co')
        tok = signed_recipient_unsubscribe_url(rid).split('&t=')[1]
        flipped = ('0' if tok[0] != '0' else '1') + tok[1:]
        assert verify_recipient_unsubscribe_token(rid, flipped) is False

    def test_token_signed_under_a_different_secret_rejected(self, temp_db,
                                                            monkeypatch):
        """No expiry exists in this HMAC scheme (deliberate — digest links must
        keep working for days), so secret rotation is the invalidation lever.
        A token minted under the old SECRET_KEY must stop verifying."""
        import email_service
        monkeypatch.setenv('SECRET_KEY', 'old-secret')
        tok = email_service.signed_recipient_unsubscribe_url('rec-9').split('&t=')[1]
        assert email_service.verify_recipient_unsubscribe_token('rec-9', tok) is True
        monkeypatch.setenv('SECRET_KEY', 'rotated-secret')
        assert email_service.verify_recipient_unsubscribe_token('rec-9', tok) is False


# ------------------------------------------------------------------ route ---

class TestRecipientUnsubscribeRoute:

    def _mk(self, temp_db, holder='owner@x.com', addr='co@x.com'):
        from email_service import signed_recipient_unsubscribe_url
        uid = temp_db.create_user(holder, 'g-' + holder, 'Owner')
        rid = temp_db.add_recipient(uid, addr, 'Co Parent')
        tok = signed_recipient_unsubscribe_url(rid).split('&t=')[1]
        return uid, rid, tok

    def test_get_does_not_mutate_prefetch_safe(self, app, temp_db):
        """A corporate mail scanner GETs every link in an email. That must not
        silently unsubscribe a co-parent."""
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='GET'):
            page = unsubscribe_recipient()
        assert temp_db.get_recipient(rid)['is_active'] == 1
        assert 'Stop receiving this digest?' in page
        assert '<form method="post"' in page

    def test_post_deactivates(self, app, temp_db):
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST',
                data={'confirm': '1'}):
            page = unsubscribe_recipient()
        assert temp_db.get_recipient(rid)['is_active'] == 0
        assert "You're unsubscribed" in page

    def test_one_click_post_returns_bare_2xx(self, app, temp_db):
        # Gmail/Apple RFC 8058: POST with no form body, expects a 2xx.
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST'):
            resp = unsubscribe_recipient()
        assert resp == ('', 200)
        assert temp_db.get_recipient(rid)['is_active'] == 0

    def test_post_is_idempotent(self, app, temp_db):
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        for _ in range(3):
            with app.test_request_context(
                    f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST',
                    data={'confirm': '1'}):
                page = unsubscribe_recipient()
            assert "You're unsubscribed" in page
            assert temp_db.get_recipient(rid)['is_active'] == 0

    def test_bad_token_does_not_deactivate(self, app, temp_db):
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t=bogus', method='POST',
                data={'confirm': '1'}):
            page = unsubscribe_recipient()
        assert temp_db.get_recipient(rid)['is_active'] == 1
        assert "didn't work" in page

    def test_bad_token_one_click_post_is_400(self, app, temp_db):
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t=bogus', method='POST'):
            resp = unsubscribe_recipient()
        assert resp == ('', 400)
        assert temp_db.get_recipient(rid)['is_active'] == 1

    def test_deleted_row_survives_gracefully(self, app, temp_db):
        from web_server import unsubscribe_recipient
        uid, rid, tok = self._mk(temp_db)
        temp_db.delete_recipient(rid)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST',
                data={'confirm': '1'}):
            page = unsubscribe_recipient()
        assert "You're unsubscribed" in page

    def test_same_address_on_two_accounts_unsubscribes_only_the_intended_one(
            self, app, temp_db):
        """Grandma is on both her daughters' digests. Clicking the link in ONE
        daughter's digest must not cut her off the other."""
        from email_service import signed_recipient_unsubscribe_url
        from web_server import unsubscribe_recipient
        uid1 = temp_db.create_user('mom1@x.com', 'g-m1', 'Mom One')
        uid2 = temp_db.create_user('mom2@x.com', 'g-m2', 'Mom Two')
        rid1 = temp_db.add_recipient(uid1, 'grandma@x.com', 'Grandma')
        rid2 = temp_db.add_recipient(uid2, 'grandma@x.com', 'Grandma')
        tok1 = signed_recipient_unsubscribe_url(rid1).split('&t=')[1]

        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid1}&t={tok1}', method='POST',
                data={'confirm': '1'}):
            unsubscribe_recipient()

        assert temp_db.get_recipient(rid1)['is_active'] == 0
        assert temp_db.get_recipient(rid2)['is_active'] == 1
        assert [r['email'] for r in temp_db.get_user_recipients(uid1)] == []
        assert [r['email'] for r in temp_db.get_user_recipients(uid2)] == \
            ['grandma@x.com']


# --------------------------------------------------------- rendered digest ---

class TestRenderedDigestFooter:
    """Rendered BYTES off the canonical send path, not parser dicts."""

    def _setup(self, temp_db):
        uid = temp_db.create_user('holder@example.com', 'g-h', 'Holder Parent')
        rid = temp_db.add_recipient(temp_db.get_user(uid)['id'],
                                    'coparent@example.com', 'Ricky Coparent')
        # An ordinary customer, not a brand-new one. Without a prior digest
        # the FIRST render here would carry the first-briefing banner (2026-
        # 08-01) and the second would not, so the byte-for-byte comparison
        # below would be comparing a first digest against a normal one.
        temp_db.log_digest(1, 1, 'prior digest', user_id=uid)
        return uid, rid

    def test_flag_off_is_byte_identical_to_today(self, temp_db, monkeypatch):
        uid, rid = self._setup(temp_db)
        sent = _run_digest(temp_db, uid,
                           ['holder@example.com', 'coparent@example.com'],
                           monkeypatch, flag_on=False)
        recip = _by_addr(sent, 'coparent@example.com')
        # Today's (defective) state: the recipient's visible footer is the
        # holder's untokenized link. Flag OFF must not change a byte of it.
        assert ('<a href="https://dailynest.io/unsubscribe" '
                'style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>'
                ) in recip['html']
        assert '/unsubscribe/recipient' not in recip['html']
        assert 'Stop receiving this digest' not in (recip['text'] or '')

    def test_flag_on_gives_recipient_a_working_footer_link(self, temp_db,
                                                           monkeypatch):
        from email_service import verify_recipient_unsubscribe_token
        uid, rid = self._setup(temp_db)
        sent = _run_digest(temp_db, uid,
                           ['holder@example.com', 'coparent@example.com'],
                           monkeypatch, flag_on=True)
        recip = _by_addr(sent, 'coparent@example.com')
        html = recip['html']
        # The dead untokenized link is GONE from the recipient's copy.
        assert ('<a href="https://dailynest.io/unsubscribe" '
                'style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>'
                ) not in html
        assert f'/unsubscribe/recipient?r={rid}&t=' in html
        assert 'Unsubscribe from this digest' in html
        # And the token in the RENDERED BYTES actually verifies.
        tok = html.split(f'/unsubscribe/recipient?r={rid}&t=')[1].split('"')[0]
        assert verify_recipient_unsubscribe_token(rid, tok) is True
        # Text part too.
        assert f'/unsubscribe/recipient?r={rid}&t=' in (recip['text'] or '')

    def test_holder_copy_unchanged_by_the_flag(self, temp_db, monkeypatch):
        uid, rid = self._setup(temp_db)
        off = _run_digest(temp_db, uid,
                          ['holder@example.com', 'coparent@example.com'],
                          monkeypatch, flag_on=False)
        on = _run_digest(temp_db, uid,
                         ['holder@example.com', 'coparent@example.com'],
                         monkeypatch, flag_on=True)
        holder_off = _by_addr(off, 'holder@example.com')
        holder_on = _by_addr(on, 'holder@example.com')
        assert holder_on['html'] == holder_off['html']
        assert holder_on['text'] == holder_off['text']
        assert '/unsubscribe/recipient' not in holder_on['html']
        assert '/unsubscribe/recipient' not in (holder_on['text'] or '')
        # Holder's List-Unsubscribe header stays the account-holder target.
        assert holder_on['headers']['List-Unsubscribe'] == \
            '<https://dailynest.io/settings>'

    def test_holder_who_is_also_a_recipient_row_keeps_the_holder_footer(
            self, temp_db, monkeypatch):
        """Some holders add their own address as a recipient too. Their copy
        must still look like the account holder's, not a co-parent's."""
        uid = temp_db.create_user('holder@example.com', 'g-self', 'Holder')
        temp_db.add_recipient(uid, 'holder@example.com', 'Holder')
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        holder = _by_addr(sent, 'holder@example.com')
        assert ('<a href="https://dailynest.io/unsubscribe" '
                'style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>'
                ) in holder['html']
        assert '/unsubscribe/recipient' not in holder['html']

    def test_recipient_header_carries_the_token_either_way(self, temp_db,
                                                           monkeypatch):
        # The header shipped 2026-07-03 and is deliberately NOT flag-gated;
        # darkening it would be a regression on deploy, not on rollback.
        uid, rid = self._setup(temp_db)
        for flag in (False, True):
            sent = _run_digest(temp_db, uid,
                               ['holder@example.com', 'coparent@example.com'],
                               monkeypatch, flag_on=flag)
            recip = _by_addr(sent, 'coparent@example.com')
            assert f'/unsubscribe/recipient?r={rid}&t=' in \
                recip['headers']['List-Unsubscribe']

    def test_footer_swap_fails_open_on_unknown_footer_shape(self):
        from digest_sender import apply_recipient_unsubscribe_footer
        html, text = apply_recipient_unsubscribe_footer(
            '<p>a digest with no footer anchor</p>', 'plain text',
            'https://dailynest.io', 'https://dailynest.io/unsubscribe/recipient?r=1&t=2')
        assert html == '<p>a digest with no footer anchor</p>'  # unchanged
        assert 'unsubscribe/recipient' in text

    def test_footer_swap_no_url_is_a_noop(self):
        from digest_sender import apply_recipient_unsubscribe_footer
        html, text = apply_recipient_unsubscribe_footer('<p>x</p>', 'y',
                                                        'https://dailynest.io', '')
        assert (html, text) == ('<p>x</p>', 'y')

    def test_footer_swap_never_raises_on_junk_input(self):
        from digest_sender import apply_recipient_unsubscribe_footer
        for bad_html, bad_text in ((None, None), (b'bytes', 12), ({}, [])):
            html, text = apply_recipient_unsubscribe_footer(
                bad_html, bad_text, 'https://dailynest.io',
                'https://dailynest.io/unsubscribe/recipient?r=1&t=2')
            assert html == bad_html


# ----------------------------------------------------- the loop, end to end ---

class TestSendPathStopsAfterUnsubscribe:

    def test_click_then_next_send_skips_the_address(self, app, temp_db,
                                                    monkeypatch):
        """Full loop on rendered bytes: recipient gets the digest, clicks the
        link from their own copy, the row flips, the next send skips them."""
        from email_service import verify_recipient_unsubscribe_token
        from web_server import unsubscribe_recipient

        uid = temp_db.create_user('holder@example.com', 'g-loop', 'Holder')
        rid = temp_db.add_recipient(uid, 'coparent@example.com', 'Ricky')

        # 1. Send with the flag on — recipient gets a working link.
        sent1 = _run_digest(temp_db, uid,
                            ['holder@example.com', 'coparent@example.com'],
                            monkeypatch, flag_on=True)
        assert sorted(s['to'] for s in sent1) == \
            ['coparent@example.com', 'holder@example.com']
        html = _by_addr(sent1, 'coparent@example.com')['html']
        link = ('https://dailynest.io/unsubscribe/recipient?r=' +
                html.split('/unsubscribe/recipient?r=')[1].split('"')[0])
        tok = link.split('&t=')[1]
        assert verify_recipient_unsubscribe_token(rid, tok) is True

        # 2. They click it (GET renders the confirm page, no write), then
        #    confirm (POST writes).
        path = link.replace('https://dailynest.io', '')
        with app.test_request_context(path, method='GET'):
            unsubscribe_recipient()
        assert temp_db.get_recipient(rid)['is_active'] == 1
        with app.test_request_context(path, method='POST',
                                      data={'confirm': '1'}):
            unsubscribe_recipient()
        assert temp_db.get_recipient(rid)['is_active'] == 0

        # 3. The digest send list (main.py builds it from get_user_recipients)
        #    no longer contains them, and the next send doesn't reach them.
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == []
        to_emails = ([r['email'] for r in temp_db.get_user_recipients(uid)]
                     + ['holder@example.com'])
        sent2 = _run_digest(temp_db, uid, to_emails, monkeypatch, flag_on=True)
        assert [s['to'] for s in sent2] == ['holder@example.com']

    def test_holder_still_receives_after_recipient_unsubscribes(
            self, app, temp_db, monkeypatch):
        from email_service import signed_recipient_unsubscribe_url
        from web_server import unsubscribe_recipient
        uid = temp_db.create_user('holder@example.com', 'g-loop2', 'Holder')
        rid = temp_db.add_recipient(uid, 'coparent@example.com', 'Ricky')
        tok = signed_recipient_unsubscribe_url(rid).split('&t=')[1]
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST',
                data={'confirm': '1'}):
            unsubscribe_recipient()
        sent = _run_digest(temp_db, uid, ['holder@example.com'],
                           monkeypatch, flag_on=True)
        assert [s['to'] for s in sent] == ['holder@example.com']
        assert '/unsubscribe/recipient' not in _by_addr(
            sent, 'holder@example.com')['html']
