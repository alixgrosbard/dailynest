"""Tests for the post-onboarding first-digest fire + zero-kids nudge.

Covers:
  - the atomic single-fire claim (claim_first_digest / release_first_digest)
  - the funnel wiring (onboarding fires once, OAuth fires nothing, billing
    no-ops when already claimed)
  - the zero-kids digest callout + dismiss/snooze
  - the reworded incomplete-onboarding rescue copy
"""

import pytest


class TestFirstDigestClaim:
    def test_claim_succeeds_once_then_blocks(self, temp_db):
        uid = temp_db.create_user("claim@example.com", "g-claim", "Claim")
        assert temp_db.claim_first_digest(uid) is True
        # Second caller loses the race — claim already taken.
        assert temp_db.claim_first_digest(uid) is False
        assert temp_db.claim_first_digest(uid) is False

    def test_release_allows_reclaim(self, temp_db):
        uid = temp_db.create_user("rel@example.com", "g-rel", "Rel")
        assert temp_db.claim_first_digest(uid) is True
        assert temp_db.claim_first_digest(uid) is False
        # Permanent failure releases the claim so a retry can re-run.
        assert temp_db.release_first_digest(uid) is True
        assert temp_db.claim_first_digest(uid) is True

    def test_claim_false_for_unknown_user(self, temp_db):
        assert temp_db.claim_first_digest("no-such-user") is False

    def test_claim_independent_per_user(self, temp_db):
        a = temp_db.create_user("a@example.com", "g-a", "A")
        b = temp_db.create_user("b@example.com", "g-b", "B")
        assert temp_db.claim_first_digest(a) is True
        # b is unaffected by a's claim.
        assert temp_db.claim_first_digest(b) is True


class TestFirstDigestHelperSingleFire:
    """_fire_first_digest_async must fire exactly one digest job per user,
    even across overlapping triggers (onboarding + billing)."""

    def _patch_digest_internals(self, monkeypatch):
        # Neuter the real scan/send so the daemon thread does no I/O.
        import main
        monkeypatch.setattr(main, "run_initial_scan_for_user", lambda *a, **k: None)
        monkeypatch.setattr(main, "run_digest_for_user", lambda *a, **k: None)

    def test_second_call_no_ops_via_claim(self, app, temp_db, monkeypatch):
        self._patch_digest_internals(monkeypatch)
        import web_server
        uid = temp_db.create_user("dup@example.com", "g-dup", "Dup")
        # A user who has reached the first-digest fire HAS a connected
        # mailbox: before email-first signup that was guaranteed by OAuth
        # being step one, and _fire_first_digest_async now checks it rather
        # than assuming it. Minting the tokens keeps this test about the
        # single-fire claim, which is what it is for.
        with temp_db._connection() as conn:
            conn.execute(
                "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
                "VALUES (?, ?, ?)", (uid, 'a', 'r'))
        # Same reasoning one layer on (2026-08-09): a user who reaches the
        # fire has also COMPLETED onboarding, because the scan matches
        # against her registered children. Setting the flag keeps this test
        # about the single-fire claim.
        temp_db.update_user(uid, onboarding_complete=1)

        web_server._fire_first_digest_async(uid)
        web_server._fire_first_digest_async(uid, source='billing_success')

        # Exactly one digest job exists despite two fire attempts.
        with temp_db._connection() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM digest_jobs WHERE user_id=?", (uid,)
            ).fetchone()[0]
        assert n == 1

    def test_no_user_is_noop(self, app, temp_db, monkeypatch):
        self._patch_digest_internals(monkeypatch)
        import web_server
        web_server._fire_first_digest_async("")  # must not raise


class TestOnboardingFiresFirstDigest:
    """The first digest now fires at the END of onboarding, for all users.

    Two-screen split (2026-08-03): the digest fields save on /onboard/schedule,
    but onboarding_complete, the grandfathered/Stripe branch, and the first
    digest fire all happen on /onboard/plan, the actual last screen. So these
    drive schedule THEN plan, same as a real signup would.
    """

    def _post_schedule(self, app, uid, form):
        from flask import session
        from web_server import onboard_schedule
        with app.test_request_context('/onboard/schedule', method='POST', data=form):
            session['user_id'] = uid
            return onboard_schedule()

    def _post_plan(self, app, uid, form=None):
        from flask import session
        from web_server import onboard_plan
        with app.test_request_context('/onboard/plan', method='POST', data=form or {}):
            session['user_id'] = uid
            return onboard_plan()

    def test_grandfathered_fires_once_then_dashboard(self, app, temp_db, monkeypatch):
        import web_server
        calls = []
        monkeypatch.setattr(web_server, "_fire_first_digest_async",
                            lambda uid, *a, **k: calls.append(uid))
        uid = temp_db.create_user("gf@example.com", "g-gf", "GF")
        temp_db.update_user(uid, grandfathered=1)
        sched_resp = self._post_schedule(app, uid, {
            'timezone': 'America/New_York', 'digest_frequency': 'daily',
            'digest_time': '07:00',
        })
        assert sched_resp.status_code == 302
        assert '/onboard/plan' in sched_resp.location
        resp = self._post_plan(app, uid)
        assert resp.status_code == 302
        assert '/dashboard' in resp.location
        assert calls == [uid]

    def test_paid_fires_once_then_stripe(self, app, temp_db, monkeypatch):
        import web_server, billing
        calls = []
        monkeypatch.setattr(web_server, "_fire_first_digest_async",
                            lambda uid, *a, **k: calls.append(uid))
        monkeypatch.setattr(billing, "create_checkout_session",
                            lambda *a, **k: "https://stripe.test/checkout")
        uid = temp_db.create_user("pay@example.com", "g-pay", "Pay")
        sched_resp = self._post_schedule(app, uid, {
            'timezone': 'America/Chicago', 'digest_frequency': 'daily',
            'digest_time': '07:00',
        })
        assert sched_resp.status_code == 302
        assert '/onboard/plan' in sched_resp.location
        resp = self._post_plan(app, uid)
        assert resp.status_code == 302
        assert 'stripe.test' in resp.location
        assert calls == [uid]


class TestOAuthCallbackNoLongerFiresDigest:
    def test_callback_does_not_fire_first_digest(self, client, app, temp_db, monkeypatch):
        import web_server
        fired = []
        monkeypatch.setattr(web_server, "_fire_first_digest_async",
                            lambda *a, **k: fired.append(a))
        uid = temp_db.create_user("cb@example.com", "g-cb", "CB")
        monkeypatch.setattr(web_server, "handle_oauth_callback",
                            lambda args: {'user_id': uid})
        client.get("/auth/callback?code=x&state=y")
        assert fired == []


def _sender(db, uid):
    from unittest.mock import MagicMock
    from digest_sender import DigestSender
    return DigestSender(
        gmail_client=MagicMock(), base_url="http://localhost:5000",
        database=db, user_id=uid,
    )


class TestZeroKidsDiagnosticLine:
    """The zero-kids "add your kids" CALLOUT CARD was DELETED 2026-07-28 (zero
    growth cards in the digest). The signal survives only as a single plain
    diagnostic sentence — no card, no CTA button, no eyebrow, no dismiss link —
    and only when the digest is otherwise empty AND no kids are registered.
    """
    _EMPTY = {'events': [], 'action_items': [], 'items_to_bring': [],
              'schedule_changes': [], 'coming_up': []}

    def test_diagnostic_line_when_no_kids_and_empty(self, temp_db):
        uid = temp_db.create_user("nokids@example.com", "g-nk", "NoKids")
        html = _sender(temp_db, uid)._generate_html_v2(dict(self._EMPTY), 0)
        assert 'no kids are set up yet' in html
        # The old CARD is gone: no CTA button, no settings link, no dismiss link.
        assert '/settings/children' not in html
        assert '/digest/nudge/kids/dismiss' not in html
        assert 'Add your kids' not in html

    def test_no_diagnostic_line_when_kids_exist(self, temp_db):
        uid = temp_db.create_user("haskids@example.com", "g-hk", "HasKids")
        temp_db.add_child(uid, "Nolan")
        html = _sender(temp_db, uid)._generate_html_v2(dict(self._EMPTY), 0)
        assert 'no kids are set up yet' not in html
        assert 'Add your kids' not in html

    def test_no_growth_card_even_when_no_kids(self, temp_db):
        # The card and all its affordances are gone regardless of digest state.
        uid = temp_db.create_user("nc@example.com", "g-nc", "NC")
        html = _sender(temp_db, uid)._generate_html_v2(dict(self._EMPTY), 0)
        assert 'Share the load' not in html
        assert '/settings/recipients' not in html
        assert 'Add a recipient' not in html


class TestNudgeDismissTokenAndRoute:
    def test_signed_url_roundtrips_and_rejects_tampering(self):
        from digest_sender import signed_nudge_dismiss_url, verify_nudge_dismiss_token
        url = signed_nudge_dismiss_url("http://x", "user-1", "kids")
        import urllib.parse as up
        q = up.parse_qs(up.urlparse(url).query)
        assert verify_nudge_dismiss_token("user-1", "kids", q['t'][0]) is True
        assert verify_nudge_dismiss_token("user-2", "kids", q['t'][0]) is False
        assert verify_nudge_dismiss_token("user-1", "kids", "deadbeef") is False

    def test_route_bad_token_404(self, client, app, temp_db):
        resp = client.get("/digest/nudge/kids/dismiss?u=user-1&t=bad")
        assert resp.status_code == 404

    def test_route_good_token_sets_snooze(self, client, app, temp_db):
        from digest_sender import signed_nudge_dismiss_url
        import urllib.parse as up
        uid = temp_db.create_user("dm@example.com", "g-dm", "DM")
        url = signed_nudge_dismiss_url("http://localhost", uid, "kids")
        token = up.parse_qs(up.urlparse(url).query)['t'][0]
        resp = client.get(f"/digest/nudge/kids/dismiss?u={uid}&t={token}")
        assert resp.status_code == 200
        assert temp_db.get_user(uid).get('kids_nudge_dismissed_at')


class TestRescueCopyReword:
    def test_incomplete_onboarding_drops_false_waiting_promise(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda **kw: captured.update(kw))
        email_service.send_incomplete_onboarding_email("x@example.com", "Heather")
        html = captured['html_body']
        text = captured['text_body']
        assert "Finish setup and your first digest goes out within minutes." in html
        assert "Your first digest is waiting." not in html
        assert "Your first digest is waiting." not in text

    def test_abandoned_billing_keeps_default_headline(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda **kw: captured.update(kw))
        email_service.send_abandoned_billing_email("y@example.com", "Dani")
        # This user DID finish onboarding, so their digest really is waiting.
        assert "Your first digest is waiting." in captured['html_body']
