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
