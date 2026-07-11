"""Tests for Resend 409 idempotency-block handling in generate_and_send.

A Resend 409 (invalid_idempotent_request) means the email for this
idempotency key was already sent (or is in-flight). The job must NOT
raise or trigger a 'Digest failed' alert — it is an [FYI] blocked
duplicate, not a failure.

Background: the 2026-07-10 morning-wave outage left zombie 'running'
rows that the watchdog manually re-fired. Some re-fires tried to send
a slightly different body under the same idempotency key, producing a
409. These were incorrectly surfaced as 'Digest failed' tracebacks to
the founder. Fix: catch 409 per-recipient and count as sent.
"""

import sys
import types
import pytest


# ---------------------------------------------------------------------------
# Module-level mock for email_service (not installed in test env: no 'requests')
# ---------------------------------------------------------------------------

def _make_email_service_mock(send_fn):
    """Return a minimal email_service module stub with a configurable send."""
    mod = types.ModuleType('email_service')
    mod.send_email = send_fn
    mod.signed_recipient_unsubscribe_url = lambda *a, **k: None
    return mod


_PARSED_EMPTY = {
    'events': [], 'action_items': [], 'schedule_changes': [],
    'items_to_bring': [], 'hero_coral': '', 'hero_blue': '',
}


@pytest.fixture()
def sender_factory(monkeypatch, tmp_path):
    """Returns a callable that creates a DigestSender wired to a tmp DB.

    Call it with a `send_fn` to control what email_service.send_email does.
    The email_service module is injected into sys.modules so the
    `from email_service import send_email` inside generate_and_send picks it up.
    """
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'test.db'))
    monkeypatch.setenv('RESEND_API_KEY', 'test-key')

    def _factory(send_fn):
        mock_mod = _make_email_service_mock(send_fn)
        monkeypatch.setitem(sys.modules, 'email_service', mock_mod)

        from database import Database
        db = Database()
        user_id = db.create_user('u1@example.com', 'gid-u1', 'Test User')

        from digest_sender import DigestSender
        s = DigestSender(
            gmail_client=None,
            base_url='https://dailynest.io',
            database=db,
            user_id=user_id,
        )
        s._use_v2_layout = False
        return s

    return _factory


class TestResend409BlockedDuplicate:
    """generate_and_send must treat Resend 409 as a non-failure."""

    def _409_raiser(self, to, subject, html_body, **kwargs):
        raise RuntimeError(
            "Resend API error 409: "
            '{"statusCode":409,"name":"invalid_idempotent_request",'
            '"message":"This idempotency key has been used..."}'
        )

    def test_409_for_single_recipient_does_not_raise(self, sender_factory):
        s = sender_factory(self._409_raiser)
        # Should not raise — 409 is a blocked duplicate, not a real failure.
        result = s.generate_and_send(['u1@example.com'], _PARSED_EMPTY,
                                     email_count=0)
        assert result is True

    def test_409_recipient_appears_in_sent_not_failed(self, sender_factory):
        s = sender_factory(self._409_raiser)
        s.generate_and_send(['u1@example.com'], _PARSED_EMPTY, email_count=0)
        assert 'u1@example.com' in s._recipient_send_ok
        assert 'u1@example.com' not in s._recipient_send_failures

    def test_real_4xx_still_fails(self, sender_factory):
        def _422_raiser(to, subject, html_body, **kwargs):
            raise RuntimeError(
                "Resend API error 422: "
                '{"statusCode":422,"message":"Invalid email address."}'
            )

        s = sender_factory(_422_raiser)
        with pytest.raises(RuntimeError, match='Failed to send'):
            s.generate_and_send(['u1@example.com'], _PARSED_EMPTY,
                                 email_count=0)

    def test_409_for_first_of_two_recipients_both_succeed(self,
                                                           sender_factory):
        """First recipient gets a 409 (already delivered); second sends fresh.
        Job must succeed and BOTH recipients appear in sent_ok."""
        sent = []

        def _first_409_second_ok(to, subject, html_body, **kwargs):
            if to == 'u1@example.com':
                raise RuntimeError(
                    "Resend API error 409: invalid_idempotent_request"
                )
            sent.append(to)
            return {'id': 'abc123'}

        s = sender_factory(_first_409_second_ok)
        result = s.generate_and_send(
            ['u1@example.com', 'other@example.com'],
            _PARSED_EMPTY, email_count=0,
        )
        assert result is True
        assert 'u1@example.com' in s._recipient_send_ok
        assert 'other@example.com' in sent
