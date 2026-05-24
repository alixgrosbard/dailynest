"""Tests for the household pairing flow (invite + OAuth + partner creation)."""

import pytest


class TestSendHouseholdInvite:
    def test_calls_send_email_with_correct_to_and_subject(self, monkeypatch):
        import email_service
        captured = {}

        def fake_send_email(to=None, subject=None, html_body=None, text_body=None, **kw):
            # Support both kw-only and positional call shapes
            captured['to'] = to
            captured['subject'] = subject
            captured['html_body'] = html_body
            return {'id': 'test-resend-id'}

        monkeypatch.setattr(email_service, "send_email", fake_send_email)

        result = email_service.send_household_invite(
            inviter_name="Alix",
            partner_first_name="Jeff",
            partner_email="jeff@example.com",
            token="abc123token",
            base_url="https://dailynest.io",
        )
        assert captured['to'] == "jeff@example.com"
        assert "Alix" in captured['subject']
        assert "DailyNest household" in captured['subject']

    def test_body_includes_pair_url_with_token(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda to=None, subject=None, html_body=None, **kw: captured.setdefault('html', html_body))

        email_service.send_household_invite(
            inviter_name="Alix",
            partner_first_name="Jeff",
            partner_email="jeff@example.com",
            token="xyz-the-token-xyz",
            base_url="https://dailynest.io/",  # trailing slash should be stripped
        )
        assert "https://dailynest.io/pair/xyz-the-token-xyz" in captured['html']
        # No double slashes from base_url stripping
        assert "https://dailynest.io//pair" not in captured['html']

    def test_partner_first_name_appears_in_greeting(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda to=None, subject=None, html_body=None, **kw: captured.setdefault('html', html_body))
        email_service.send_household_invite(
            inviter_name="Alix",
            partner_first_name="Jeff",
            partner_email="jeff@example.com",
            token="t1",
            base_url="https://dailynest.io",
        )
        assert "Jeff" in captured['html']

    def test_fallback_when_partner_first_name_empty(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda to=None, subject=None, html_body=None, **kw: captured.setdefault('html', html_body))
        email_service.send_household_invite(
            inviter_name="Alix",
            partner_first_name="",
            partner_email="jeff@example.com",
            token="t2",
            base_url="https://dailynest.io",
        )
        # Fallback to "there" so the greeting doesn't read "Hi ,"
        assert "Hi there," in captured['html']


class TestHouseholdInviteRoute:
    """Pre-existing test-env gotcha (see TestOnboardChildrenContinue in
    test_web.py): SESSION_COOKIE_SECURE=True + SESSION_COOKIE_DOMAIN
    in web_server.py mean the test client's session cookie doesn't reach
    the server on http://localhost requests. Workaround: drive the route
    via app.test_request_context with the session pre-populated and call
    the view function directly, bypassing the cookie round-trip.
    """

    def _call_route(self, app, uid, form_data):
        from flask import session
        from web_server import household_invite
        with app.test_request_context(
            '/household/invite',
            method='POST',
            data=form_data,
        ):
            if uid is not None:
                session['user_id'] = uid
            return household_invite()

    def test_invite_creates_row_and_sends_email(self, client, app, monkeypatch):
        from database import Database
        d = Database()
        uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.backfill_households()

        captured = {}
        import email_service
        monkeypatch.setattr(email_service, "send_household_invite",
                            lambda **kw: captured.update(kw) or {'id': 'r1'})

        resp = self._call_route(app, uid, {
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        # Flask view returns (response, status) tuple from jsonify(...), N
        # Normalize to status code regardless of return shape.
        status = resp[1] if isinstance(resp, tuple) else resp.status_code
        assert status == 200
        # Verify the invite row exists
        hh_id = d.get_user(uid)['household_id']
        invite = None
        with d._connection() as conn:
            import sqlite3
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM household_invites WHERE household_id = ?", (hh_id,)
            ).fetchone()
            invite = dict(row) if row else None
        assert invite is not None
        assert invite['partner_email'] == 'jeff@example.com'
        # Verify the email was sent with the correct token
        assert captured.get('partner_email') == 'jeff@example.com'
        assert captured.get('token') == invite['token']

    def test_invite_blocks_when_partner_email_already_a_customer(self, client, app):
        from database import Database
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.create_user("jeff@example.com", "g-jeff", "Jeff")  # already a customer
        d.backfill_households()

        resp = self._call_route(app, primary_uid, {
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        status = resp[1] if isinstance(resp, tuple) else resp.status_code
        assert status == 409

    def test_invite_blocks_when_household_already_has_partner(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("p@example.com", "g-p", "P")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        # Add an existing partner
        partner_uid = d.create_user("existing@example.com", "g-e", "Existing")
        d.update_user(partner_uid, household_id=hh_id, role='partner')

        resp = self._call_route(app, uid, {
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        status = resp[1] if isinstance(resp, tuple) else resp.status_code
        assert status == 409

    def test_invite_requires_auth(self, client, app):
        # No user_id in session — should bounce with 401.
        resp = self._call_route(app, None, {
            'partner_email': 'x@y.com',
            'partner_first_name': 'X',
        })
        status = resp[1] if isinstance(resp, tuple) else resp.status_code
        assert status == 401


class TestPairLandingPage:
    def test_valid_token_renders_trust_page(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")

        resp = client.get(f'/pair/{invite["token"]}')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'Continue with Google' in body
        # Body mentions kid-related email
        assert 'kid-related' in body or 'School, activities, appointments' in body

    def test_invalid_token_renders_invalid_page(self, client, app):
        resp = client.get('/pair/totally-not-a-real-token')
        assert resp.status_code == 200  # friendly page, not 404
        body = resp.get_data(as_text=True)
        assert 'no longer active' in body.lower()

    def test_expired_token_renders_expired_page(self, client, app):
        from database import Database
        from datetime import datetime, timedelta
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")
        # Force the expiry into the past
        with d._connection() as conn:
            past = (datetime.utcnow() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute("UPDATE household_invites SET expires_at = ? WHERE id = ?",
                         (past, invite['id']))

        resp = client.get(f'/pair/{invite["token"]}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'expired' in body.lower()
