"""Regression: customer-support platform wrappers (Intercom Fin) must be
dropped pre-AI by the Tier-2 EXCLUDE_SENDER_DOMAINS denylist.

Jun 29 2026: a Wave/Intercom "Fin assigned a conversation" notification
(notifications@wave-...intercom-mail.com) carried work out-of-office text in
its body, which the parser minted into "Follow up with <work contact> who is
out of office" Family to-dos. The fix excludes the support-platform domain so
it never reaches the classifier or the parser.
"""
from smart_scanner import SmartScanner


# The exact prod sender that leaked, plus a generic Intercom-routed sender.
LEAKING_SENDER = "Fin via Intercom <notifications@wave-18b2c5f9306e.intercom-mail.com>"
GENERIC_INTERCOM = "support@acme.intercom-mail.com"
# A legitimate kid auto-reply that must NOT be swept (different domain).
LEGIT_AUTOREPLY = "Junior Division <JuniorDivision@alvinailey.org>"


def _excluded(sender):
    s = sender.lower()
    return any(d in s for d in SmartScanner.EXCLUDE_SENDER_DOMAINS)


def test_intercom_domain_is_on_the_denylist():
    assert 'intercom-mail.com' in SmartScanner.EXCLUDE_SENDER_DOMAINS


def test_leaking_wave_intercom_sender_is_excluded():
    assert _excluded(LEAKING_SENDER)
    assert _excluded(GENERIC_INTERCOM)


def test_legit_kid_autoreply_domain_is_not_excluded():
    # The Alvin Ailey "Automatic reply: missed audition" case stays in —
    # excluding by support-platform domain must not touch a real kid sender.
    assert not _excluded(LEGIT_AUTOREPLY)
