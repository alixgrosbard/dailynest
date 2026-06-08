"""Camp-recall guarantee in the scanner (2026-06-07 overnight goal: "pick up
ALL camp emails for all users").

The scanner's prior camp protection (`_appears_camp`, Tier 2.15) was FAIL-SOFT:
it only bypassed the learned-skip tier, and did NOT override the vendor denylist
(Tier 2), the marketing-subdomain drop (Tier 2.1), or the promo hard-suppress
(Tier 6/6.5). So a camp's real "first day / schedule / forms" message arriving
from a marketing subdomain or labeled CATEGORY_PROMOTIONS could be silently
dropped — even for a registered camp.

This adds a HIGH-PRIORITY camp force-include tier (runs right after the
user-driven blocklist/dismiss tiers, before every drop tier). It fires when an
email is camp-related (`_looks_like_camp`) AND either: the SENDER is a camp
domain/platform, it matches a child's REGISTERED camp, or it carries a
camp-logistics signal (first day / schedule / drop-off / forms / packing /
transportation). The parser stays the precision layer (it emits nothing for pure
marketing), so biasing the SCANNER toward recall is safe.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner


# ---- pure helper: is the SENDER itself a camp identity? -------------------

def test_is_camp_sender_platform_and_camp_domains():
    assert SmartScanner._is_camp_sender('office@ramapocamp.com')
    assert SmartScanner._is_camp_sender('Future Stars <southampton@fscamps.com>')
    assert SmartScanner._is_camp_sender('donotreply@thecampspot.com')      # platform root
    assert SmartScanner._is_camp_sender('hi@campminder.com')               # platform root


def test_is_camp_sender_rejects_non_camp_and_lookalikes():
    assert not SmartScanner._is_camp_sender('brooke@sldc.com')             # real camp, but no 'camp' in domain
    assert not SmartScanner._is_camp_sender('mom@gmail.com')
    assert not SmartScanner._is_camp_sender('news@campaignmonitor.com')    # 'campaign' excluded
    assert not SmartScanner._is_camp_sender('alerts@campus-safety.edu')    # 'campus' excluded


# ---- pure helper: the force-include decision ------------------------------

def _inc(sender, subject, snippet='', camp_forms=None):
    return SmartScanner._camp_recall_include(sender, subject, snippet, camp_forms or set())


def test_camp_sender_any_subject_is_included():
    # The sender IS a camp -> include all its mail (even a marketing-y subject);
    # the parser drops non-actionable content downstream.
    inc, why = _inc('Future Stars <southampton@fscamps.com>', 'Lunch at camp just got better')
    assert inc and why == 'sender'


def test_registered_camp_match_included_even_from_plain_domain():
    # sldc.com is not a camp domain, but the family is registered for "Spring
    # Lake Day Camp" and the subject names it -> must be picked up.
    forms = {'springlakedaycamp'}
    inc, why = _inc('Brooke <brooke@sldc.com>',
                    'Welcome to Spring Lake Day Camp 2026!', camp_forms=forms)
    assert inc and why == 'registered'


def test_logistics_signal_included_from_plain_domain():
    # No registered token in the subject, plain domain — but it's clearly a camp
    # logistics email (first day + schedule). This is the "important dates"
    # email the founder must never miss.
    inc, why = _inc('Brooke <brooke@sldc.com>',
                    'First Day of Camp & Summer Schedule Inside')
    assert inc and why == 'logistics'


def test_camper_forms_email_included_via_logistics():
    # Heather's real case: "Camper Forms ... MUST BE COMPLETED BY 5/1/2026!"
    inc, why = _inc('Brooke <brooke@sldc.com>',
                    'Camper Forms Available! MUST BE COMPLETED BY 5/1/2026!')
    assert inc and why == 'logistics'


def test_is_camp_sender_handles_hyphenated_and_suffixed_camp_domains():
    # Real fleet case: campwalden-ny.com was missed because the old regex needed
    # a dot immediately after the camp-word; a hyphen broke it.
    assert SmartScanner._is_camp_sender('info@campwalden-ny.com')
    assert SmartScanner._is_camp_sender('hello@camp-riverbend.org')
    assert SmartScanner._is_camp_sender('team@ramapocamp.com')
    # still excludes the lookalikes
    assert not SmartScanner._is_camp_sender('news@campaignmonitor.com')
    assert not SmartScanner._is_camp_sender('safety@campus-police.edu')


def test_logistics_catches_real_fleet_actionable_phrasings():
    # These appeared in the live residual as NON-marketing actionable camp
    # emails the tier was missing.
    for subj in [
        'AGDT Summer Camp 2026 begins 6/10!',
        'New Camp Dates Added: June 8-12',
        'You have an upcoming camp at Fastbreak Sports',
        'Reminder: June Baseball Camps',
        'Adventure Day Camp Moraga: 2026 Welcome Packet',
        '2026 Preliminary Travel To Camp Confirmation for Charlie',
        'Southampton Summer Soccer Camp 2026 - We Start in 2 Weeks!!!',
        'Action Required: Camper Medical Form for Lily',
        'Camp Tomorrow & Friday! Manhattan Cup 6/14!',
        "Central Park's Children's Summer Tennis Camp Information",
        '2026 Mini Camp Welcome Information!',
    ]:
        inc, why = _inc('info@someactivity.com', subj)
        assert inc, f"should force-include actionable camp email: {subj!r}"


def test_logistics_still_excludes_camp_marketing_hype():
    # Pure marketing/hype must NOT be force-included via the logistics branch
    # (a non-camp-domain sender). It still falls through to normal tiers.
    for subj in [
        'Summer Camp Spots Are Filling Fast!',
        "Don't Miss Out On Camp!",
        'We Love Camp!',
        '50-65% Off ALL Swim, ALL Camp + So Much More',
        '1 Spot Left in Select Camps',
    ]:
        inc, why = _inc('promo@someshop.com', subj)
        assert not inc, f"marketing hype should not force-include: {subj!r}"


def test_non_camp_email_not_included():
    inc, why = _inc('office@myschool.org', 'Picture Day order forms')
    assert not inc          # not a camp email at all


def test_camp_word_without_signal_not_force_included():
    # Camp-flavored newsletter language but NO camp sender / registered match /
    # logistics signal -> NOT force-included (falls through to normal tiers).
    inc, why = _inc('news@gmail.com', 'Our counselors love color war season')
    assert not inc


# ---- loop-level: force-include actually pre-empts the drop path -----------

def _scanner():
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    return s


_MIN_CTX = {'school_compressed_forms': [], 'safe_kid_name_pattern': None,
            'common_kid_name_pattern': None, 'school_strings_raw': [],
            'activities': []}


def test_loop_force_includes_camp_logistics_email_not_sent_to_ai():
    """A camp-domain logistics email must land in auto_include_ids (force
    include), NOT be deferred to the AI classifier or dropped."""
    s = _scanner()
    email = {'id': 'm1', 'sender': 'Future Stars <southampton@fscamps.com>',
             'subject': 'Summer Schedule & First Day Details',
             'snippet': 'Your camper starts Monday...', 'labelIds': ['CATEGORY_PROMOTIONS']}
    with patch.object(SmartScanner, '_load_user_context', return_value=_MIN_CTX):
        auto_include_ids, needs_classification = s._keyword_pre_filter([email])
    assert 'm1' in auto_include_ids
    assert email not in needs_classification


def test_loop_promo_labeled_camp_email_survives_even_with_suppress_on():
    """Gap-isolating: a camp-domain email with a MARKETING subject (no
    logistics/auto-include keyword) labeled CATEGORY_PROMOTIONS, with promo
    hard-suppress ON. PRE-FIX this is dropped by Tier 6. POST-FIX the camp-recall
    tier force-includes it via the 'sender' branch before the suppress tier runs.
    This is the core gap the fix closes."""
    s = _scanner()
    email = {'id': 'm2', 'sender': 'Future Stars <southampton@fscamps.com>',
             'subject': 'A cheerful hello from all of us',
             'snippet': 'Our camp family is so excited', 'labelIds': ['CATEGORY_PROMOTIONS']}
    with patch.object(SmartScanner, '_load_user_context', return_value=_MIN_CTX), \
         patch('smart_scanner._promotions_hard_suppress_enabled', return_value=True), \
         patch.object(SmartScanner, '_user_in_promotions_allowlist', return_value=True):
        auto_include_ids, needs_classification = s._keyword_pre_filter([email])
    assert 'm2' in auto_include_ids
