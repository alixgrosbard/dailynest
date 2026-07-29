"""The FAQ's Gmail-permissions answer must match what the code actually asks for.

Founder-directed audit, 2026-07-29. The FAQ said: "We need send access to
deliver your daily digest to your inbox." The sign-in page says the exact
opposite, and the sign-in page was the one telling the truth: only
gmail.readonly is ever requested (auth.py's SCOPES list), and the digest is
sent from DailyNest's own address (digest@dailynest.io), never from the
parent's Gmail.

For a product asking to read a family's inbox, a false claim about what it
can do with that access is the kind of thing a skeptical parent screenshots
and doesn't sign up over. Both the JSON-LD FAQPage schema and the visible
HTML answer carried the same wrong sentence and both needed the fix -- search
engines and screen readers surface the JSON-LD copy independently of the
visible page.
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


class TestNoFalseSendAccessClaim:
    def test_faq_html_does_not_claim_send_access_is_needed(self):
        text = _read('templates/faq.html')
        assert 'we need send access' not in text.lower()
        assert 'send access to deliver' not in text.lower()

    def test_both_the_jsonld_and_visible_answer_were_fixed(self):
        # The wrong sentence appeared twice (JSON-LD schema + visible <p>).
        # Assert the corrected text appears at least twice, not just once --
        # a single-site fix would leave the other copy stale and wrong.
        text = _read('templates/faq.html')
        assert text.count('digest@dailynest.io') >= 2
        assert text.count('We never send email on your behalf') >= 2

    def test_faq_now_states_read_only_access(self):
        text = _read('templates/faq.html').lower()
        assert 'read-only access to your gmail' in text


class TestConsistentWithActualOAuthScopes:
    """The corrected FAQ copy must match what auth.py actually requests --
    the whole point is closing the gap between claim and code."""

    def test_only_readonly_gmail_scope_is_ever_requested(self):
        auth_src = _read('auth.py')
        assert 'gmail.readonly' in auth_src
        assert 'gmail.send' not in auth_src
        assert 'gmail.modify' not in auth_src

    def test_login_page_and_faq_now_agree(self):
        login_src = _read('templates/login.html').lower()
        faq_src = _read('templates/faq.html').lower()
        assert 'never send email from your gmail' in login_src
        assert 'we never send email on your behalf' in faq_src
        # Both name the same real sending address -- not two different
        # unverifiable claims that happen to both sound reassuring.
        assert 'digest@dailynest.io' in login_src
        assert 'digest@dailynest.io' in faq_src
