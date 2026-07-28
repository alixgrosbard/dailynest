"""DEFECT 1 (2026-07-28): drip 7 (day 11, "Forward a PDF") told customers to
forward to upload@dailynest.io, which is NOT an inbound address. The only
inbound receiver is save@dailynest.io (email_service resolves it from
FORWARD_IN_ADDRESS). upload@ exists only as an internal source_sender label for
dashboard PDF uploads — nothing listens on it. So a parent who followed the
instruction forwarded her camp form into a void.

Fix: both the text and HTML bodies resolve the address from the SAME source of
truth the receiver uses (_forward_in_address() -> FORWARD_IN_ADDRESS), never a
second hardcoded literal.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('SECRET_KEY', 'test')

from drip_emails import get_drip_email, _forward_in_address


class TestDrip7ForwardAddress:
    def test_drip7_uses_resolved_forward_in_address_in_both_bodies(self):
        drip = get_drip_email(7)
        addr = _forward_in_address()
        assert addr in drip['text_body']
        assert addr in drip['html_body']

    def test_drip7_defaults_to_save_at_dailynest(self, monkeypatch):
        # No env override -> the default the receiver uses.
        monkeypatch.delenv('FORWARD_IN_ADDRESS', raising=False)
        drip = get_drip_email(7)
        assert 'save@dailynest.io' in drip['text_body']
        assert 'save@dailynest.io' in drip['html_body']

    def test_drip7_honors_env_override(self, monkeypatch):
        # If ops moves the inbound mailbox, the copy follows it — no second
        # hardcoded literal to fall out of sync.
        monkeypatch.setenv('FORWARD_IN_ADDRESS', 'inbox@dailynest.io')
        drip = get_drip_email(7)
        assert 'inbox@dailynest.io' in drip['text_body']
        assert 'inbox@dailynest.io' in drip['html_body']

    def test_no_drip_body_mentions_the_dead_upload_mailbox(self):
        # The dead-mailbox literal must appear in NO drip body, any drip number.
        for n in (1, 4, 7, 8, 9, 10):
            drip = get_drip_email(n)
            if not drip:
                continue
            assert 'upload@dailynest.io' not in drip['text_body'], f"drip {n} text"
            assert 'upload@dailynest.io' not in drip['html_body'], f"drip {n} html"
