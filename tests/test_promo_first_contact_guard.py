"""September audit Wave-2 scanner fixes:

FIX 1 (finding #3) — Tier 6 CATEGORY_PROMOTIONS drop first-contact + personal-
domain guard: never drop a domain with ZERO prior capture_log history for this
user (route to AI once), and never drop a personal-domain sender (gmail/yahoo/
etc.) whose bulk send is a class-parent list, not retail.

FIX 2 (finding #4) — Tier 6.5 subject-promo regex: the urgency alternations
(last-day/last-chance/final-day, free-trial, hurry/don't-miss-out) only fire when
a retail co-signal appears in the same subject; pure-retail tells still fire.

Negative cases pinned: a retail promo with prior history still drops at 6/6.5.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner
import smart_scanner as ss_mod
from smart_scanner import _subject_looks_promo


_MIN_CTX = {'school_compressed_forms': [], 'safe_kid_name_pattern': None,
            'common_kid_name_pattern': None, 'school_strings_raw': [],
            'activities': []}


def _scanner(seen_domains=None):
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail, user_id='u1', db=MagicMock())
        s.client = MagicMock()
    # Pin the "seen before" set so no DB round-trip is needed.
    s._seen_domains_cache = set(seen_domains or [])
    return s


def _run(s, email):
    with patch.object(SmartScanner, '_load_user_context', return_value=_MIN_CTX), \
         patch('smart_scanner._promotions_hard_suppress_enabled', return_value=True), \
         patch.object(SmartScanner, '_user_in_promotions_allowlist', return_value=True):
        auto, needs = s._keyword_pre_filter([email])
    return auto, needs


def _promo(eid, sender, subject, labels=None):
    return {'id': eid, 'sender': sender, 'subject': subject,
            'snippet': '', 'labelIds': labels or []}


# --------------------------------------------------------------------------
# FIX 1 — Tier 6 first-contact + personal-domain guard
# --------------------------------------------------------------------------

def test_first_contact_promo_domain_routes_to_ai_not_dropped():
    """A never-seen new-school Constant-Contact blast labeled CATEGORY_PROMOTIONS
    must reach the AI, not be dropped pre-AI."""
    s = _scanner(seen_domains=set())  # zero history
    e = _promo('e1', 'news@newschoolps334.org',
               'Welcome to the 2026-27 School Year',
               labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e in needs
    assert 'e1' not in auto


def test_promo_domain_with_history_still_drops():
    """The negative case: once the user has prior capture_log history for the
    domain, a residual promo email still drops at Tier 6 (steady-state)."""
    s = _scanner(seen_domains={'amazon.com'})
    e = _promo('e2', 'deals@amazon.com', 'Your weekly deals',
               labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e not in needs
    assert 'e2' not in auto


def test_personal_domain_promo_routes_to_ai():
    """A room-parent Mailchimp blast From a gmail.com list address is a class-
    parent list, not retail — exempt from Tier 6 even with prior history."""
    s = _scanner(seen_domains={'gmail.com'})
    e = _promo('e3', 'Room 204 Parents <room204list@gmail.com>',
               'Room 204 Weekly Update', labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e in needs


def test_first_contact_guard_fails_open_on_db_error():
    """If the seen-domains lookup raises, EVERY domain looks first-contact and
    is exempt (keep = route to AI). Never a silent drop."""
    s = _scanner()
    # Force the cache miss + a raising DB method.
    del s._seen_domains_cache
    s.db.get_capture_log_sender_domains = MagicMock(side_effect=RuntimeError('boom'))
    e = _promo('e4', 'deals@boutique.com', 'Hello there',
               labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e in needs


# --------------------------------------------------------------------------
# FIX 2 — Tier 6.5 urgency alternations require a retail co-signal
# --------------------------------------------------------------------------

class TestSubjectPromoRegex:
    """_subject_looks_promo is a pure function — test it directly."""

    def test_pure_retail_still_fires(self):
        assert _subject_looks_promo('40% off sitewide today')
        assert _subject_looks_promo('BOGO on all cleats')
        assert _subject_looks_promo('Save $50 on your next order')
        assert _subject_looks_promo('Shop now — new collection')
        assert _subject_looks_promo('Flash sale this weekend')
        assert _subject_looks_promo('Clearance event')

    def test_urgency_alone_does_not_fire(self):
        # These are real September school deadlines, not retail.
        assert not _subject_looks_promo(
            'Final day to turn in emergency contact forms')
        assert not _subject_looks_promo(
            'Last chance: fall soccer sign-ups close tonight')
        assert not _subject_looks_promo('Free trial week - fall classes now open')
        assert not _subject_looks_promo("Hurry, class placement forms are due")

    def test_urgency_with_retail_cosignal_fires(self):
        assert _subject_looks_promo('Last chance: 40% off sitewide')
        assert _subject_looks_promo('Final hours — save $50 on shoes')
        assert _subject_looks_promo("Hurry! Clearance ends tonight")


def test_first_contact_promo_subject_routes_to_ai():
    """A first-contact sender with a pure-retail subject (no PROMOTIONS label)
    is still exempt via the first-contact guard on Tier 6.5."""
    s = _scanner(seen_domains=set())
    e = _promo('e5', 'hello@newboutique.com', '40% off sitewide today', labels=[])
    auto, needs = _run(s, e)
    assert e in needs


def test_retail_subject_with_history_drops_at_6_5():
    """Negative case: retail subject, seen domain, no PROMOTIONS label -> Tier
    6.5 drop."""
    s = _scanner(seen_domains={'boutique.com'})
    e = _promo('e6', 'deals@boutique.com', '40% off sitewide today', labels=[])
    auto, needs = _run(s, e)
    assert e not in needs
    assert 'e6' not in auto
