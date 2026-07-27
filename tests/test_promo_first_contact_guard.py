"""Regression coverage for the RETIREMENT of the Tier 6 / Tier 6.5 promotions
hard-suppress (removed 2026-07-27).

The old Tier 6 dropped Gmail CATEGORY_PROMOTIONS mail, and Tier 6.5 dropped
promo-subject mail, BEFORE the AI classifier ever read them — but only for the
14 users in LUP_DIGEST_ALLOWLIST_INTENDED. That allowlist-scoped pre-AI drop is
gone. These tests pin the behavior we bought by deleting it: residual
CATEGORY_PROMOTIONS mail and promo-subject mail now REACH the AI classifier
(needs_classification) instead of being silently dropped. The fleet-wide,
domain-based MARKETING_LEAK_FIX (Tier 6.7, default OFF) is the successor and is
NOT exercised here.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner


_MIN_CTX = {'school_compressed_forms': [], 'safe_kid_name_pattern': None,
            'common_kid_name_pattern': None, 'school_strings_raw': [],
            'activities': []}


def _scanner():
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail, user_id='u1', db=MagicMock())
        s.client = MagicMock()
    return s


def _run(s, email):
    with patch.object(SmartScanner, '_load_user_context', return_value=_MIN_CTX):
        auto, needs = s._keyword_pre_filter([email])
    return auto, needs


def _promo(eid, sender, subject, labels=None):
    return {'id': eid, 'sender': sender, 'subject': subject,
            'snippet': '', 'labelIds': labels or []}


# --------------------------------------------------------------------------
# The behavior we bought by retiring Tier 6 / Tier 6.5.
# --------------------------------------------------------------------------

def test_category_promotions_from_school_sender_reaches_ai():
    """A school-shaped sender whose Mailchimp/Constant-Contact blast carries
    Gmail's CATEGORY_PROMOTIONS label is no longer dropped pre-AI. It reaches
    the AI classifier so a real closure/notice can never vanish without trace."""
    s = _scanner()
    e = _promo('e1', 'news@newschoolps334.org',
               'Welcome to the 2026-27 School Year',
               labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e in needs
    assert 'e1' not in auto


def test_category_promotions_generic_sender_reaches_ai():
    """A generic bulk-marketing sender (not in any hardcoded vendor denylist)
    whose blast carries CATEGORY_PROMOTIONS now reaches the AI classifier rather
    than being dropped pre-AI. This is the accepted trade for eliminating the
    unmeasurable silent-drop class: the AI and the fleet-wide Tier 6.7 (default
    OFF) are the layers that reject residual retail now, not this allowlist-
    scoped pre-AI drop. (Amazon-style order senders are still caught earlier by
    the Tier 2 vendor denylist — that path is unchanged and intentional.)"""
    s = _scanner()
    e = _promo('e2', 'hello@littlekicksboutiqueco.com', 'Our weekly picks',
               labels=['CATEGORY_PROMOTIONS'])
    auto, needs = _run(s, e)
    assert e in needs
    assert 'e2' not in auto


def test_promo_subject_reaches_ai():
    """A pure-retail promo SUBJECT (no CATEGORY_PROMOTIONS label) is no longer
    dropped by the retired Tier 6.5 subject regex — it reaches the AI."""
    s = _scanner()
    e = _promo('e3', 'deals@boutique.com', '40% off sitewide today', labels=[])
    auto, needs = _run(s, e)
    assert e in needs
    assert 'e3' not in auto
