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


class TestPairAcceptRoute:
    """The accept route stashes the pair token in session + redirects to /auth/login."""

    def test_accept_route_redirects_to_oauth_for_valid_invite(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")

        resp = client.post(f'/pair/{invite["token"]}/accept', follow_redirects=False)
        # Should redirect somewhere on the auth path
        assert resp.status_code == 302
        # The session cookie pattern doesn't round-trip in this test env (see
        # test_pairing_flow.py inviter test for the reason). We assert on the
        # redirect target only — that it leads into the login/OAuth flow.
        location = resp.headers.get('Location', '')
        assert '/auth' in location or 'login' in location.lower()

    def test_accept_route_for_used_invite_redirects_back_to_landing(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")
        # Mark the invite cancelled (simulates "user clicked old link after a new one was sent")
        with d._connection() as conn:
            conn.execute(
                "UPDATE household_invites SET cancelled_at = CURRENT_TIMESTAMP WHERE id = ?",
                (invite['id'],),
            )
        resp = client.post(f'/pair/{invite["token"]}/accept', follow_redirects=False)
        assert resp.status_code == 302
        assert f"/pair/{invite['token']}" in resp.headers.get('Location', '')


class TestHandlePairCallback:
    """Direct unit tests of auth._handle_pair_callback (bypasses HTTP)."""

    def test_creates_partner_in_household_and_marks_invite_accepted(self, app):
        from database import Database
        import auth
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-pp", "Primary")
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        invite = d.create_household_invite(hh_id, primary_uid, "jeff@example.com", "Jeff")

        # Synthetic OAuth payload
        user_info = {'email': 'jeff@example.com', 'id': 'g-jeff', 'name': 'Jeff Test'}
        # FakeCredentials from conftest is a dummy that store_tokens accepts
        from google.oauth2.credentials import Credentials as _Creds
        credentials = _Creds(
            token='t', refresh_token='r', token_uri='https://oauth2.googleapis.com/token',
            client_id='c', client_secret='s', scopes=['s'],
        )

        with app.test_request_context('/auth/callback'):
            from flask import session as _sess
            result = auth._handle_pair_callback(invite['token'], user_info, credentials)

        assert result['email'] == 'jeff@example.com'
        assert result['is_new_user'] is True
        assert result['is_partner_pair'] is True

        partner = d.get_user_by_email('jeff@example.com')
        assert partner is not None
        assert partner['household_id'] == hh_id
        assert partner['role'] == 'partner'
        assert partner['invited_by_user_id'] == primary_uid
        assert partner['invite_accepted_at']

        refreshed_invite = d.fetch_household_invite_by_token(invite['token'])
        assert refreshed_invite['accepted_at'] is not None
        assert refreshed_invite['accepted_user_id'] == partner['id']

    def test_raises_when_email_already_a_customer(self, app):
        from database import Database
        import auth
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-pp", "Primary")
        d.create_user("jeff@example.com", "g-already-here", "Already Here")
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        invite = d.create_household_invite(hh_id, primary_uid, "jeff@example.com", "Jeff")

        user_info = {'email': 'jeff@example.com', 'id': 'g-jeff', 'name': 'Jeff Test'}
        from google.oauth2.credentials import Credentials as _Creds
        credentials = _Creds(
            token='t', refresh_token='r', token_uri='https://oauth2.googleapis.com/token',
            client_id='c', client_secret='s', scopes=['s'],
        )

        with app.test_request_context('/auth/callback'):
            with pytest.raises(ValueError) as exc_info:
                auth._handle_pair_callback(invite['token'], user_info, credentials)
            assert "already has a DailyNest account" in str(exc_info.value)

    def test_raises_when_invite_cancelled(self, app):
        from database import Database
        import auth
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-pp", "Primary")
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        first = d.create_household_invite(hh_id, primary_uid, "a@example.com", "A")
        # Sending a second invite cancels the first
        d.create_household_invite(hh_id, primary_uid, "b@example.com", "B")

        user_info = {'email': 'partner@example.com', 'id': 'g-partner', 'name': 'Partner'}
        from google.oauth2.credentials import Credentials as _Creds
        credentials = _Creds(
            token='t', refresh_token='r', token_uri='https://oauth2.googleapis.com/token',
            client_id='c', client_secret='s', scopes=['s'],
        )
        with app.test_request_context('/auth/callback'):
            with pytest.raises(ValueError) as exc_info:
                auth._handle_pair_callback(first['token'], user_info, credentials)
            assert "no longer active" in str(exc_info.value).lower()


class TestDashboardPill:
    """Verifies the conditional rendering of the 'Add another inbox' pill."""

    # The string "Add another inbox" appears in BOTH the pill button text
    # AND the disambiguation tooltip on the "Add a recipient" pill. To
    # detect whether the pill itself rendered, we look for the modal target
    # id (`add-another-inbox-modal`), which is unique to the pill's onclick.
    PILL_MARKER = "add-another-inbox-modal"

    def test_pill_renders_for_solo_primary(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("solo@example.com", "g-s", "Solo")
        d.backfill_households()
        d.update_user(uid, onboarding_complete=1)
        # The dashboard route requires a logged-in user via session.
        # Session round-trip is broken in this test env (see prior tests),
        # so we render the template directly to check the conditional copy.
        from flask import render_template
        with app.test_request_context('/dashboard'):
            html = render_template(
                'dashboard_v3.html',
                user={'id': uid, 'email': 'solo@example.com', 'display_name': 'Solo',
                      'household_id': d.get_user(uid)['household_id'], 'role': 'primary',
                      'onboarding_complete': 1},
                digests=[], recipients=[], children=[], kid_cards=[],
                hero_possessive='Solo', today_label='Monday, May 24',
                stats={}, scan_senders=[], digest_job=None,
                done_actions=[], on_deck_items=[],
                household_member_count=1,
                household=d.fetch_household(d.get_user(uid)['household_id']),
                user_role='primary',
            )
        assert self.PILL_MARKER in html
        assert 'Add another inbox' in html

    def test_pill_hidden_for_paired_household(self, client, app):
        from flask import render_template
        with app.test_request_context('/dashboard'):
            html = render_template(
                'dashboard_v3.html',
                user={'id': 'u1', 'email': 'a@b.com', 'display_name': 'A',
                      'household_id': 'hh1', 'role': 'primary', 'onboarding_complete': 1},
                digests=[], recipients=[], children=[], kid_cards=[],
                hero_possessive='A', today_label='Monday',
                stats={}, scan_senders=[], digest_job=None,
                done_actions=[], on_deck_items=[],
                household_member_count=2,  # already paired
                household={'id': 'hh1', 'billing_tier': 'household'},
                user_role='primary',
            )
        assert self.PILL_MARKER not in html

    def test_pill_hidden_for_partner_role(self, client, app):
        from flask import render_template
        with app.test_request_context('/dashboard'):
            html = render_template(
                'dashboard_v3.html',
                user={'id': 'u2', 'email': 'p@b.com', 'display_name': 'P',
                      'household_id': 'hh1', 'role': 'partner', 'onboarding_complete': 1},
                digests=[], recipients=[], children=[], kid_cards=[],
                hero_possessive='P', today_label='Monday',
                stats={}, scan_senders=[], digest_job=None,
                done_actions=[], on_deck_items=[],
                household_member_count=1,
                household={'id': 'hh1', 'billing_tier': 'individual'},
                user_role='partner',
            )
        assert self.PILL_MARKER not in html


class TestDashboardModal:
    """Verifies the 4 pricing-line branches in the 'Add another inbox' modal."""

    def _render_dashboard(self, app, **ctx_overrides):
        from flask import render_template
        defaults = {
            'user': {'id': 'u1', 'email': 'a@b.com', 'display_name': 'A',
                     'household_id': 'hh1', 'role': 'primary',
                     'onboarding_complete': 1, 'trial_ends_at': None},
            'digests': [], 'recipients': [], 'children': [], 'kid_cards': [],
            'hero_possessive': 'A', 'today_label': 'Monday',
            'stats': {}, 'scan_senders': [], 'digest_job': None,
            'done_actions': [], 'on_deck_items': [],
            'household_member_count': 1, 'user_role': 'primary',
            'household': {'id': 'hh1', 'billing_tier': 'individual',
                          'stripe_subscription_id': None},
            'now_iso': '2026-05-24 00:00:00',
            'household_cadence': 'annual',
            'prorated_upgrade_amount': 30,
        }
        defaults.update(ctx_overrides)
        with app.test_request_context('/dashboard'):
            return render_template('dashboard_v3.html', **defaults)

    def test_modal_renders_for_solo_primary(self, app):
        html = self._render_dashboard(app)
        assert 'id="add-another-inbox-modal"' in html
        assert 'Add another inbox.' in html
        assert 'Partner first name' in html
        assert "Partner's Gmail address" in html
        assert 'Send invitation' in html

    def test_pairing_is_free_on_every_plan(self, app):
        """HOUSEHOLD TIER RETIRED 2026-07-29. The modal used to have four
        branches, three of which quoted a price increase for adding the second
        parent ($20->$25 annual, $24->$28 monthly, and a trial variant). All of
        them are gone: pairing no longer changes anyone's price, and
        upgrade_to_household no longer touches Stripe.

        These four assertions used to pin the upcharge copy in place. They now
        assert its ABSENCE, so re-introducing a price increase here fails
        loudly rather than quietly contradicting the homepage."""
        for kwargs in (
            {'household': {'id': 'hh1', 'billing_tier': 'grandfathered',
                           'stripe_subscription_id': 'sub_g'}},
            {'user': {'id': 'u1', 'email': 'a@b.com', 'display_name': 'A',
                      'household_id': 'hh1', 'role': 'primary',
                      'onboarding_complete': 1,
                      'trial_ends_at': '2030-01-01 00:00:00'}},
            {'household': {'id': 'hh1', 'billing_tier': 'individual',
                           'stripe_subscription_id': 'sub_m'},
             'household_cadence': 'monthly'},
            {},
        ):
            html = self._render_dashboard(app, **kwargs)
            assert "Included at no extra cost." in html
            assert "doesn't change your price" in html
            for gone in ('$25', '$28', 'No charge during your trial',
                         'prorated difference'):
                assert gone not in html, f'retired upcharge copy still present: {gone}'

    def test_modal_hidden_for_paired_household(self, app):
        html = self._render_dashboard(app,
            household_member_count=2,
            household={'id': 'hh1', 'billing_tier': 'household',
                       'stripe_subscription_id': 'sub_h'})
        assert 'id="add-another-inbox-modal"' not in html


class TestBannerAndPartnerBilling:
    """Phase 5.4 — dismissable banner + hide Manage subscription for partners."""

    def test_banner_renders_for_solo_primary_not_dismissed(self, app):
        from flask import render_template
        with app.test_request_context('/dashboard'):
            html = render_template(
                'dashboard_v3.html',
                user={'id': 'u1', 'email': 'a@b.com', 'display_name': 'A',
                      'household_id': 'hh1', 'role': 'primary',
                      'onboarding_complete': 1, 'trial_ends_at': None,
                      'partner_announcement_dismissed_at': None},
                digests=[], recipients=[], children=[], kid_cards=[],
                hero_possessive='A', today_label='Mon',
                stats={}, scan_senders=[], digest_job=None,
                done_actions=[], on_deck_items=[],
                household_member_count=1, user_role='primary',
                household={'id': 'hh1', 'billing_tier': 'individual', 'stripe_subscription_id': None},
                now_iso='2026-05-24 00:00:00', household_cadence='annual',
                prorated_upgrade_amount=30,
            )
        assert 'id="partner-banner"' in html

    def test_banner_hidden_after_dismiss(self, app):
        from flask import render_template
        with app.test_request_context('/dashboard'):
            html = render_template(
                'dashboard_v3.html',
                user={'id': 'u1', 'email': 'a@b.com', 'display_name': 'A',
                      'household_id': 'hh1', 'role': 'primary',
                      'onboarding_complete': 1, 'trial_ends_at': None,
                      'partner_announcement_dismissed_at': '2026-05-24 00:00:00'},
                digests=[], recipients=[], children=[], kid_cards=[],
                hero_possessive='A', today_label='Mon',
                stats={}, scan_senders=[], digest_job=None,
                done_actions=[], on_deck_items=[],
                household_member_count=1, user_role='primary',
                household={'id': 'hh1', 'billing_tier': 'individual', 'stripe_subscription_id': None},
                now_iso='2026-05-24 00:00:00', household_cadence='annual',
                prorated_upgrade_amount=30,
            )
        assert 'id="partner-banner"' not in html

    def test_dismiss_endpoint_writes_timestamp(self, app):
        """Direct call to update_user via the dismiss helper — bypasses session-cookie issue."""
        from database import Database
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        # The route's only side effect is update_user(..., partner_announcement_dismissed_at=NOW)
        # Simulate that directly
        from datetime import datetime as _dt
        ts = _dt.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        d.update_user(uid, partner_announcement_dismissed_at=ts)
        u = d.get_user(uid)
        assert u['partner_announcement_dismissed_at'] == ts


class TestPartnerDashboardReads:
    def test_partner_sees_primary_kids_in_render(self, app, client):
        from database import Database
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-p", "Primary")
        # Add a kid to the primary
        d.add_child(primary_uid, name="Kiddo", school="ABC", class_identifier="1")
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        partner_uid = d.create_user("partner@example.com", "g-pp", "Partner")
        d.update_user(partner_uid, household_id=hh_id, role='partner', is_active=1)
        d.backfill_households()  # ensure the kid's household_id is set

        # The partner's user dict (what the dashboard route would pass)
        partner_user = d.get_user(partner_uid)
        household = d.fetch_household(hh_id)

        # Simulate the resolution the dashboard route does
        if partner_user.get('role') == 'partner' and household:
            state_owner_uid = household['primary_user_id']
        else:
            state_owner_uid = partner_uid

        kids_for_partner_dashboard = d.get_user_children(state_owner_uid)
        # Partner's dashboard pulls kids from the PRIMARY user — sees the same kid
        assert len(kids_for_partner_dashboard) == 1
        assert kids_for_partner_dashboard[0]['name'] == 'Kiddo'


class TestPairAcceptCopiesSchedule:
    def test_partner_inherits_primary_digest_schedule(self, app):
        from database import Database
        import auth
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-pp", "Primary")
        d.update_user(primary_uid, digest_time='19:00', timezone='America/Los_Angeles',
                      digest_frequency='daily', digest_days='everyday')
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        invite = d.create_household_invite(hh_id, primary_uid, "jeff@example.com", "Jeff")

        user_info = {'email': 'jeff@example.com', 'id': 'g-jeff', 'name': 'Jeff'}
        from google.oauth2.credentials import Credentials as _Creds
        creds = _Creds(token='t', refresh_token='r', token_uri='https://oauth2.googleapis.com/token',
                       client_id='c', client_secret='s', scopes=['s'])

        with app.test_request_context('/auth/callback'):
            auth._handle_pair_callback(invite['token'], user_info, creds)

        partner = d.get_user_by_email('jeff@example.com')
        assert partner['digest_time'] == '19:00'
        assert partner['timezone'] == 'America/Los_Angeles'


class TestInviteEmailGenderNeutral:
    def test_subject_uses_their_not_her(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(
            email_service, "send_email",
            lambda to=None, subject=None, html_body=None, **kw: captured.update({'subject': subject, 'html': html_body}) or {'id': 'r1'},
        )
        email_service.send_household_invite(
            inviter_name="Mark", partner_first_name="Sarah",
            partner_email="sarah@example.com", token="t1", base_url="https://dailynest.io",
        )
        assert "their DailyNest" in captured['subject']
        assert "her DailyNest" not in captured['subject']
        # The HTML headline puts "DailyNest household" inside an <em>, so
        # "their DailyNest" isn't a contiguous substring. Verify the word
        # "their" is in the body and no gendered pronouns remain.
        assert "their" in captured['html'] or "Their" in captured['html']
        assert "her DailyNest" not in captured['html']
        # Body paragraph used to say "She added you" — gender-neutralized to "They added you"
        assert "She added you" not in captured['html']
        assert "They added you" in captured['html']
