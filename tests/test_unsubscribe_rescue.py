"""Bare /unsubscribe rescue (2026-08-25).

Jordan's partner clicked Unsubscribe in a briefing and got "This link
didn't work" because the footer had no token. This page asks for the
inbox and emails a working link. GET never writes. Unknown addresses
get the same "check your inbox" copy.
"""

from email_service import recipient_unsubscribe_enabled


class TestRecipientFlagDefaultOn:
    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv('RECIPIENT_UNSUBSCRIBE_ENABLED', raising=False)
        assert recipient_unsubscribe_enabled() is True

    def test_zero_is_off(self, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '0')
        assert recipient_unsubscribe_enabled() is False


class TestBareUnsubscribeRescue:
    def test_get_without_token_is_a_form_not_an_error(self, app, temp_db):
        from web_server import unsubscribe
        with app.test_request_context('/unsubscribe', method='GET'):
            page = unsubscribe()
        assert "This link didn't work" not in page
        assert 'Stop DailyNest emails' in page
        assert 'name="rescue_email"' in page

    def test_post_for_a_recipient_emails_their_link_and_does_not_flip(
            self, app, temp_db, monkeypatch):
        from email_service import verify_recipient_unsubscribe_token
        from web_server import unsubscribe

        sent = []

        def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                       from_email=None, from_name=None, idempotency_key=None):
            sent.append({'to': to, 'subject': subject, 'html': html_body,
                         'text': text_body})
            return {'id': 'rescue-1'}

        monkeypatch.setattr('email_service.send_email', _fake_send)

        uid = temp_db.create_user('jordan@x.com', 'g-j', 'Jordan Parent')
        rid = temp_db.add_recipient(uid, 'partner@x.com', 'Partner')

        with app.test_request_context(
                '/unsubscribe', method='POST',
                data={'rescue': '1', 'rescue_email': 'Partner@x.com'}):
            page = unsubscribe()

        assert 'Check your inbox' in page
        assert temp_db.get_recipient(rid)['is_active'] == 1
        assert len(sent) == 1
        assert sent[0]['to'] == 'partner@x.com'
        assert f'/unsubscribe/recipient?r={rid}' in sent[0]['html']
        after = sent[0]['html'].split(f'/unsubscribe/recipient?r={rid}')[1]
        tok = after.split('t=')[1].split('"')[0]
        assert verify_recipient_unsubscribe_token(rid, tok) is True
        assert 'Stop this briefing' in sent[0]['html']

    def test_unknown_address_gets_its_own_address_link(self, app, temp_db,
                                                       monkeypatch):
        # Formerly this sent nothing and still said "check your inbox": a
        # waitlist or invite address had no working opt-out. It now gets a
        # link that records the opt-out against the address itself.
        from web_server import unsubscribe
        sent = []
        monkeypatch.setattr(
            'email_service.send_email',
            lambda *a, **k: sent.append(k) or {'id': 'x'})
        with app.test_request_context(
                '/unsubscribe', method='POST',
                data={'rescue': '1', 'rescue_email': 'nobody@x.com'}):
            page = unsubscribe()
        assert 'Check your inbox' in page
        assert len(sent) == 1 and sent[0]['to'] == 'nobody@x.com'
        from email_service import signed_address_unsubscribe_url
        import html as _html
        assert signed_address_unsubscribe_url('nobody@x.com') in \
            _html.unescape(sent[0]['html_body'])

    def test_get_never_sends(self, app, temp_db, monkeypatch):
        from web_server import unsubscribe
        called = []
        monkeypatch.setattr(
            'email_service.send_email',
            lambda *a, **k: called.append(1))
        uid = temp_db.create_user('h@x.com', 'g-h', 'H')
        temp_db.add_recipient(uid, 'p@x.com', 'P')
        with app.test_request_context('/unsubscribe', method='GET'):
            unsubscribe()
        assert called == []
