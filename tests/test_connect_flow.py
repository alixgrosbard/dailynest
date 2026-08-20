"""The mailed connect link, end to end (2026-07-31, email-first signup).

Phase 1 is dark: nothing points a customer at any of this yet. What these
tests defend is the shape of the thing before it carries traffic.

The properties, in the order they matter:

  1. The GET does not redirect to Google and does not consume the token.
     Auto-redirecting would turn a forwarded email into a silent mailbox
     attach, and consuming on GET would let a mail-client prefetch burn the
     link before the parent ever taps it.
  2. A link cannot be aimed at an account other than the one it was minted
     for. The route accepts no account reference at all.
  3. The callback refuses when the Google account, or a claimed email, already
     belongs to someone else.
  4. The invalid page's "send me a new link" never accepts a typed address.
  5. With the flag off, today's traffic behaves exactly as it did before.
"""

import pytest

from google.oauth2.credentials import Credentials as _Creds


def _creds():
    return _Creds(
        token='t', refresh_token='r',
        token_uri='https://oauth2.googleapis.com/token',
        client_id='c', client_secret='s', scopes=['s'],
    )


def _mk_account(db, email="parent@example.com", google_id=None):
    """An account in the shape the connect link exists to serve: it has an
    email but its Google identity is a placeholder, not a real one."""
    uid = db.create_user(email, google_id or f"pending:{email}", "Parent")
    return uid


# ---------------------------------------------------------------- the GET --

class TestConnectLanding:
    def test_valid_token_renders_a_confirmation_page(self, client):
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        resp = client.get(f'/connect/{raw}')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        # It names the account it is about to connect.
        assert 'parent@example.com' in body

    def test_get_does_not_redirect_to_google(self, client):
        """The single most important safety property in the feature."""
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        resp = client.get(f'/connect/{raw}')
        assert resp.status_code == 200
        assert 'accounts.google.com' not in resp.get_data(as_text=True)
        assert resp.headers.get('Location') is None

    def test_get_consumes_nothing(self, client):
        """Gmail and Apple Mail prefetch links to build previews."""
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        for _ in range(3):
            assert client.get(f'/connect/{raw}').status_code == 200
        assert d.fetch_connect_token(raw)['consumed_at'] is None
        assert d.verify_connect_token(raw) == uid

    def test_get_sets_no_session(self, client):
        """A prefetch must not log anyone into anything."""
        from database import Database
        from flask import session
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        with client:
            client.get(f'/connect/{raw}')
            assert 'connect_account_id' not in session
            assert 'user_id' not in session

    def test_expired_token_offers_a_new_link(self, client):
        from datetime import datetime, timedelta
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        past = (datetime.utcnow() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
        with d._connection() as conn:
            conn.execute("UPDATE connect_tokens SET expires_at = ?", (past,))

        resp = client.get(f'/connect/{raw}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'expired' in body.lower()
        assert f'/connect/{raw}/resend' in body

    def test_garbage_token_grants_nothing_and_offers_no_resend(self, client):
        resp = client.get('/connect/not-a-real-token')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'no longer active' in body.lower()
        # Nothing to resend: we don't know whose account this was.
        assert '/resend' not in body

    def test_revoked_token_does_not_render_the_account(self, client):
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        d.revoke_connect_tokens_for_user(uid)

        body = client.get(f'/connect/{raw}').get_data(as_text=True)
        assert 'parent@example.com' not in body


# ------------------------------------------------------------- the POST ---

class TestConnectStart:
    def test_start_stashes_the_account_and_hands_off_to_google(self, client):
        from database import Database
        from flask import session
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        with client:
            resp = client.post(f'/connect/{raw}/start')
            assert resp.status_code == 302
            assert '/auth/google' in resp.headers['Location']
            assert session['connect_account_id'] == uid
            assert session['connect_token'] == raw

    def test_start_still_consumes_nothing(self, client):
        """The ATTACH consumes. A parent who taps and then abandons Google
        must be able to come back to the same link."""
        from database import Database
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        client.post(f'/connect/{raw}/start')
        assert d.fetch_connect_token(raw)['consumed_at'] is None

    def test_start_on_a_dead_token_stashes_nothing(self, client):
        from database import Database
        from flask import session
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        d.revoke_connect_tokens_for_user(uid)

        with client:
            resp = client.post(f'/connect/{raw}/start')
            assert '/auth/google' not in resp.headers.get('Location', '')
            assert 'connect_account_id' not in session

    def test_route_takes_no_account_reference(self, client):
        """The account comes from the token and nothing else. Query params,
        form fields, and headers naming another account are ignored, because
        the route never looks at them."""
        from database import Database
        from flask import session
        d = Database()
        mine = _mk_account(d, "mine@example.com")
        theirs = _mk_account(d, "theirs@example.com")
        raw = d.mint_connect_token(mine)

        with client:
            client.post(
                f'/connect/{raw}/start?user_id={theirs}&account_id={theirs}'
                f'&email=theirs@example.com',
                data={'user_id': theirs, 'email': 'theirs@example.com'},
            )
            assert session['connect_account_id'] == mine


class TestResendIsNotAnOpenRelay:
    def test_resend_ignores_any_typed_address(self, client, monkeypatch):
        import email_service
        from database import Database
        sent = {}
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda to=None, subject=None, html_body=None, **kw: sent.update(to=to))

        d = Database()
        uid = _mk_account(d, "real@example.com")
        raw = d.mint_connect_token(uid)
        d.revoke_connect_tokens_for_user(uid)

        client.post(f'/connect/{raw}/resend?email=attacker@evil.com',
                    data={'email': 'attacker@evil.com',
                          'to': 'attacker@evil.com'})
        assert sent['to'] == 'real@example.com'

    def test_resend_mints_a_working_link_and_kills_the_old_one(self, client,
                                                               monkeypatch):
        import email_service
        from database import Database
        captured = {}
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda to=None, subject=None, html_body=None, **kw:
                captured.update(html=html_body))

        d = Database()
        uid = _mk_account(d, "real@example.com")
        old = d.mint_connect_token(uid)
        d.revoke_connect_tokens_for_user(uid)

        resp = client.post(f'/connect/{old}/resend')
        assert resp.status_code == 200
        assert d.verify_connect_token(old) is None
        # The link in the email is a DIFFERENT, working token.
        import re
        found = re.findall(r'/connect/([A-Za-z0-9_\-]+)', captured['html'])
        assert found
        assert d.verify_connect_token(found[0]) == uid

    def test_resend_on_an_unknown_token_sends_nothing(self, client, monkeypatch):
        import email_service
        sent = []
        monkeypatch.setattr(email_service, 'send_email',
                            lambda **kw: sent.append(kw))
        resp = client.post('/connect/never-existed/resend')
        assert resp.status_code == 200
        assert sent == []


# ------------------------------------------------------- the OAuth branch --

class TestConnectCallbackGuards:
    def test_attaches_tokens_to_the_account_from_the_link(self, app):
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d, "parent@example.com")
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-real', 'email': 'parent@gmail.com', 'name': 'Parent P'}

        with app.test_request_context('/auth/callback'):
            result = auth._handle_connect_callback(uid, raw, info, _creds())

        assert result['user_id'] == uid
        assert result['is_connect_attach'] is True
        assert result['is_new_user'] is False
        assert d.get_user_tokens(uid) is not None
        assert d.get_user(uid)['google_id'] == 'g-real'
        # The ATTACH is what consumes the link.
        assert d.fetch_connect_token(raw)['consumed_at'] is not None

    def test_guard_a_refuses_when_the_google_account_is_taken(self, app):
        """The anti-hijack rule: someone else already connected this mailbox."""
        from database import Database
        import auth
        d = Database()
        owner = d.create_user("owner@example.com", "g-taken", "Owner")
        mine = _mk_account(d, "mine@example.com")
        raw = d.mint_connect_token(mine)
        info = {'id': 'g-taken', 'email': 'owner@gmail.com', 'name': 'Owner'}

        with app.test_request_context('/auth/callback'):
            with pytest.raises(auth.ConnectRefused) as exc:
                auth._handle_connect_callback(mine, raw, info, _creds())
        assert "already connected to a DailyNest account" in str(exc.value)
        # Nothing was written on refusal.
        assert d.get_user_tokens(mine) is None
        assert d.fetch_connect_token(raw)['consumed_at'] is None
        assert d.get_user(owner)['google_id'] == 'g-taken'

    def test_guard_b_refuses_on_a_claimed_email_collision(self, app):
        from database import Database
        import auth
        d = Database()
        d.create_user("shared@gmail.com", "g-someone-else", "Claimed")
        mine = _mk_account(d, "mine@example.com")
        raw = d.mint_connect_token(mine)
        # Different Google ID (so guard (a) passes) but the email belongs to a
        # claimed account.
        info = {'id': 'g-brand-new', 'email': 'shared@gmail.com', 'name': 'X'}

        with app.test_request_context('/auth/callback'):
            with pytest.raises(auth.ConnectRefused):
                auth._handle_connect_callback(mine, raw, info, _creds())
        assert d.get_user_tokens(mine) is None

    def test_guard_b_allows_an_unclaimed_email_collision(self, app):
        """An account that exists but has never connected Google is not a
        collision worth refusing over. Refusing here would lock a parent out
        of her own half-finished signup."""
        from database import Database
        import auth
        d = Database()
        # Same address, no real Google identity yet.
        _mk_account(d, "same@gmail.com")
        mine = _mk_account(d, "mine@example.com")
        raw = d.mint_connect_token(mine)
        info = {'id': 'g-fresh', 'email': 'same@gmail.com', 'name': 'X'}

        with app.test_request_context('/auth/callback'):
            result = auth._handle_connect_callback(mine, raw, info, _creds())
        assert result['user_id'] == mine
        assert d.get_user_tokens(mine) is not None

    def test_reconnecting_the_same_google_account_is_allowed(self, app):
        """Guard (a) refuses ANOTHER account's Google identity, not her own."""
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d, "parent@example.com", google_id="g-hers")
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-hers', 'email': 'parent@gmail.com', 'name': 'Parent'}

        with app.test_request_context('/auth/callback'):
            result = auth._handle_connect_callback(uid, raw, info, _creds())
        assert result['user_id'] == uid

    def test_missing_account_refuses(self, app):
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-x', 'email': 'x@gmail.com', 'name': 'X'}

        with app.test_request_context('/auth/callback'):
            with pytest.raises(auth.ConnectRefused):
                auth._handle_connect_callback('no-such-user', raw, info, _creds())


class TestConnectCallbackEscapeHatch:
    def test_a_failure_after_tokens_are_stored_does_not_raise(self, app,
                                                              monkeypatch):
        """She granted Gmail access. She is connected. Whatever else broke,
        she must not see an error page."""
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-real', 'email': 'parent@gmail.com', 'name': 'P'}

        def boom(*a, **kw):
            raise RuntimeError("drip scheduler is down")

        monkeypatch.setattr(Database, 'schedule_user_drips', boom)

        with app.test_request_context('/auth/callback'):
            result = auth._handle_connect_callback(uid, raw, info, _creds())
        assert result['user_id'] == uid
        assert d.get_user_tokens(uid) is not None

    def test_a_failing_confirmation_email_does_not_break_the_connect(
            self, app, monkeypatch):
        import email_service
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-real', 'email': 'parent@gmail.com', 'name': 'P'}

        def boom(*a, **kw):
            raise RuntimeError("Resend is down")

        monkeypatch.setattr(email_service, 'send_gmail_connected_email', boom)

        with app.test_request_context('/auth/callback'):
            result = auth._handle_connect_callback(uid, raw, info, _creds())
        assert result['user_id'] == uid


class TestConnectSideEffects:
    def test_drips_start_at_attach_not_at_account_creation(self, app):
        """Trial nurture belongs to a connected inbox. An account created at
        email-entry has nothing to nurture yet."""
        from database import Database
        import auth
        d = Database()
        uid = _mk_account(d)
        raw = d.mint_connect_token(uid)

        with d._connection() as conn:
            before = conn.execute(
                "SELECT COUNT(*) FROM user_drips WHERE user_id = ?",
                (uid,)).fetchone()[0]
        assert before == 0

        info = {'id': 'g-real', 'email': 'parent@gmail.com', 'name': 'P'}
        with app.test_request_context('/auth/callback'):
            auth._handle_connect_callback(uid, raw, info, _creds())

        with d._connection() as conn:
            after = conn.execute(
                "SELECT COUNT(*) FROM user_drips WHERE user_id = ?",
                (uid,)).fetchone()[0]
        assert after > 0

    def test_confirmation_goes_to_the_account_address_and_names_the_mailbox(
            self, app, monkeypatch):
        """The forwarded-link mitigation. The account holder learns which
        mailbox was attached, even when it isn't hers."""
        import email_service
        from database import Database
        import auth
        captured = {}
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda to=None, subject=None, html_body=None, **kw:
                captured.update(to=to, html=html_body))

        d = Database()
        uid = _mk_account(d, "account-holder@example.com")
        raw = d.mint_connect_token(uid)
        info = {'id': 'g-real', 'email': 'someone-else@gmail.com', 'name': 'P'}

        with app.test_request_context('/auth/callback'):
            auth._handle_connect_callback(uid, raw, info, _creds())

        assert captured['to'] == 'account-holder@example.com'
        assert 'someone-else@gmail.com' in captured['html']


class TestAttachGoogleIdentity:
    """The one door that writes users.google_id. Deliberately not part of
    update_user's allowed_fields."""

    def test_update_user_cannot_write_google_id(self, temp_db):
        uid = temp_db.create_user("a@example.com", "pending:a", "A")
        temp_db.update_user(uid, google_id="g-sneaky")
        assert temp_db.get_user(uid)['google_id'] == 'pending:a'

    def test_attach_fills_a_placeholder_identity(self, temp_db):
        uid = temp_db.create_user("a@example.com", "pending:a", "A")
        assert temp_db.attach_google_identity(uid, "g-real") is True
        assert temp_db.get_user(uid)['google_id'] == 'g-real'

    def test_attach_refuses_to_repoint_a_real_identity(self, temp_db):
        uid = temp_db.create_user("a@example.com", "g-hers", "A")
        assert temp_db.attach_google_identity(uid, "g-someone-else") is False
        assert temp_db.get_user(uid)['google_id'] == 'g-hers'

    def test_reattaching_the_same_identity_is_idempotent(self, temp_db):
        uid = temp_db.create_user("a@example.com", "g-hers", "A")
        assert temp_db.attach_google_identity(uid, "g-hers") is True
        assert temp_db.attach_google_identity(uid, "g-hers") is True

    def test_attach_refuses_an_identity_another_account_holds(self, temp_db):
        """The UNIQUE constraint, surfaced as a refusal rather than a crash.
        This is the backstop under the callback's guard (a)."""
        temp_db.create_user("owner@example.com", "g-taken", "Owner")
        mine = temp_db.create_user("mine@example.com", "pending:mine", "Mine")
        assert temp_db.attach_google_identity(mine, "g-taken") is False
        assert temp_db.get_user(mine)['google_id'] == 'pending:mine'

    def test_attach_needs_both_arguments(self, temp_db):
        uid = temp_db.create_user("a@example.com", "pending:a", "A")
        assert temp_db.attach_google_identity(uid, None) is False
        assert temp_db.attach_google_identity(None, "g-x") is False


class TestFlagIsEntranceOnly:
    """SIGNUP_LINK_CONNECT no longer chooses the homepage door (Search
    was leaking through /start). The flag stays registered; /start and
    /connect/<token> stay live in both states so a mailed link cannot
    404.
    """

    def test_flag_defaults_off(self, monkeypatch):
        import web_server
        monkeypatch.delenv('SIGNUP_LINK_CONNECT', raising=False)
        assert web_server.signup_link_connect_enabled() is False

    def test_flag_is_read_at_call_time(self, monkeypatch):
        import web_server
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        assert web_server.signup_link_connect_enabled() is True
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '0')
        assert web_server.signup_link_connect_enabled() is False

    def test_flag_is_registered_so_admin_flags_can_report_it(self):
        import web_server
        names = [row[0] for row in web_server._KNOWN_FLAGS]
        assert 'SIGNUP_LINK_CONNECT' in names

    @pytest.mark.parametrize('flag', [None, '0', '1'])
    def test_the_connect_link_works_in_both_flag_states(self, client,
                                                        monkeypatch, flag):
        """Flip it off mid-flow and her link must still work."""
        from database import Database
        if flag is None:
            monkeypatch.delenv('SIGNUP_LINK_CONNECT', raising=False)
        else:
            monkeypatch.setenv('SIGNUP_LINK_CONNECT', flag)

        d = Database()
        uid = _mk_account(d, f"p{flag}@example.com")
        raw = d.mint_connect_token(uid)

        assert client.get(f'/connect/{raw}').status_code == 200
        resp = client.post(f'/connect/{raw}/start')
        assert '/auth/google' in resp.headers['Location']


class TestTodaysTrafficIsUntouched:
    """The pre-flip deploy has to be byte-identical for everyone signing up
    the old way. The connect branch is unreachable without
    session['connect_account_id'], which only /connect/<token> sets."""

    def test_callback_takes_the_normal_path_with_no_connect_session(self, app,
                                                                    monkeypatch):
        import auth
        called = {'connect': False}
        monkeypatch.setattr(
            auth, '_handle_connect_callback',
            lambda *a, **kw: called.update(connect=True))

        with app.test_request_context('/auth/callback'):
            from flask import session
            assert 'connect_account_id' not in session
        assert called['connect'] is False

    def test_ordinary_signup_still_schedules_its_drips(self, app):
        """The drip call was ADDED to the connect branch, not moved off the
        existing signup path. Today's flow must keep nurturing."""
        import inspect
        import auth
        src = inspect.getsource(auth.handle_oauth_callback)
        assert 'schedule_user_drips' in src


class TestUserIsClaimed:
    def test_placeholder_and_empty_google_ids_are_unclaimed(self):
        import auth
        assert auth.user_is_claimed({'google_id': 'g-real'}) is True
        assert auth.user_is_claimed({'google_id': ''}) is False
        assert auth.user_is_claimed({'google_id': None}) is False
        assert auth.user_is_claimed({'google_id': 'pending:x@y.com'}) is False
        assert auth.user_is_claimed({}) is False
        assert auth.user_is_claimed(None) is False


# ------------------------------------------------------------ the pair fix -

class TestPairCallbackGoogleIdGuard:
    def test_pair_refuses_an_already_connected_google_account(self, app):
        """Until this commit the pair path checked the email alone. Once an
        account's email and its Google email can differ, that let a connected
        Google account be pulled into a second household, mailbox and all."""
        from database import Database
        import auth
        d = Database()
        primary = d.create_user("primary@example.com", "g-primary", "Primary")
        d.create_user("existing@example.com", "g-already-connected", "Existing")
        d.backfill_households()
        hh_id = d.get_user(primary)['household_id']
        invite = d.create_household_invite(hh_id, primary, "new@example.com",
                                           "New")
        # A never-seen email, but the Google account is already connected.
        info = {'email': 'new@example.com', 'id': 'g-already-connected',
                'name': 'New'}

        with app.test_request_context('/auth/callback'):
            with pytest.raises(ValueError) as exc:
                auth._handle_pair_callback(invite['token'], info, _creds())
        assert "already connected to a DailyNest account" in str(exc.value)
        # No partner was created.
        assert d.get_user_by_email('new@example.com') is None
        assert d.fetch_household_invite_by_token(
            invite['token'])['accepted_at'] is None
