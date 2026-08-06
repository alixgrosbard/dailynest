"""Tests for the MARKETING_LEAK_FIX retail/promo pre-AI leak drop.

Anchor: 2026-06-28 founder leak report. Three real production specimens leaked
into customer digests as events + the AI narrative + "General School":
  - Dick's Sporting Goods golf-ball promo ("Buy 2 for $100 ... expires tonight
    11:59PM PT") led the AI narrative on Becky AND Frances + rendered as a
    General School item on Becky.
  - An Instacart "$10 off" coupon led anne.s.bruder's digest as a family item.
  - A "Tordre" apparel email rendered as a fabricated "Family" event at "4 pm".

None were caught by the existing marketing suppression: their domains aren't in
_MARKETING_DOMAINS, and the extracted titles carried no promo token. These tests
lock the new high-precision detector (attribution_rules.marketing_leak_drop) and
the default-OFF env gate (smart_scanner._marketing_leak_fix_enabled).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from attribution_rules import marketing_leak_drop


# ----- the three founder specimens (must DROP) ---------------------

def test_dicks_brand_domain_drops():
    # Dick's sends from ESP subdomains; root match is subdomain-tolerant.
    assert marketing_leak_drop('DICK\'S <promos@e.dickssportinggoods.com>',
                               'Buy 2 for $100 TaylorMade TP5 / Callaway Golf Balls') is True
    assert marketing_leak_drop('news@em.dcsg.com', 'Last day for these deals') is True


def test_instacart_brand_domain_drops():
    assert marketing_leak_drop('Instacart <offers@instacart.com>',
                               '$10 off your next order') is True
    assert marketing_leak_drop('hello@e.instacart.com', 'Your coupon is waiting') is True


def test_tordre_brand_domain_drops():
    # Bare brand name title carried no promo token — domain is what saves it.
    assert marketing_leak_drop('Tordre <hi@tordre.com>', 'New for you') is True


def test_state_bags_brand_domain_drops():
    """Pilot finding 2026-08-06 (tyrrellandmichael@gmail.com, real SMS
    preview capture): STATE Bags' "Our biggest Back to School yet" blast
    minted 3 action items straight from ad copy -- prices ($145, $138,
    $48), a waitlist, "act soon if interested". Sent from
    send.statebags.com, an ESP subdomain the root match must tolerate."""
    assert marketing_leak_drop(
        '"Jacq @ STATE Bags" <info@send.statebags.com>',
        'Our biggest Back to School yet') is True
    assert marketing_leak_drop('info@statebags.com', 'New arrivals') is True


# ----- promo SUBJECT alone no longer drops (Signal 2 REMOVED 2026-06-28) -----
# The subject-tell path was removed after an adversarial review: those phrasings
# ("last day to order", "early bird discount ends", "$50 off ends tonight")
# overlap real kid mail (troop fundraisers, first-contact camps) far more than
# they catch real retail leaks (which the domain signal already gets). A promo
# subject from a NON-retail-domain sender is now KEPT for the AI to judge.

def test_promo_subject_without_retail_domain_is_kept():
    for sender, subj in (
        ('sales@randomboutique.com', 'Final hours: everything expires tonight 11:59PM PT'),
        ('promo@someshop.com', 'Buy 2 for $100 this weekend'),
        ('deals@unknownstore.com', '$10 off sitewide today'),
        ('mail@coolbrand.com', '25% off everything, coupon inside'),
        ('shop@boutique.com', 'BOGO deal ends midnight'),
        # the real-mail cases the red-team flagged — must be KEPT:
        ('troopmom@gmail.com', 'Last day to order popcorn!'),
        ('info@joyofdancenyc.com', 'Early bird discount ends Friday'),
        ('hello@galileo-learning.com', 'Early bird: $50 off ends tonight'),
    ):
        assert marketing_leak_drop(sender, subj) is False, (sender, subj)


def test_retail_domain_still_drops_regardless_of_subject():
    # Signal 1 (the only signal) — the three founder specimens, any subject.
    assert marketing_leak_drop('promo@e.dickssportinggoods.com', 'anything') is True
    assert marketing_leak_drop('news@instacart.com', '') is True
    assert marketing_leak_drop('hello@tordre.com', 'New arrivals') is True


# ----- FALSE-POSITIVE GUARDS (must KEEP) ---------------------------

def test_school_edu_with_promo_subject_kept():
    # A school .edu must NEVER drop, even with a sale-looking subject.
    assert marketing_leak_drop('store@fieldston.edu', 'Spirit Wear sale ends Friday') is False


def test_school_org_with_promo_subject_kept():
    assert marketing_leak_drop('news@ps6.org', 'Book Fair: 20% off, last day to shop') is False


def test_camp_platform_kept_even_with_promo_subject():
    # Real camp logistics ride mail./email. of booking platforms.
    assert marketing_leak_drop('noreply@mail.campminder.com',
                               'Last chance to save on early registration') is False
    assert marketing_leak_drop('camp@ultracamp.com', '$50 off if you enroll today') is False


def test_unknown_sender_no_promo_tell_kept():
    # A non-retail, non-school sender with an ordinary subject is left for the AI.
    assert marketing_leak_drop('coach@littleleague.com', 'Practice moved to Thursday') is False


def test_plain_school_event_subject_kept():
    assert marketing_leak_drop('office@montessori.com', 'Picture Day reminder for next week') is False


def test_empty_and_garbage_sender_kept():
    assert marketing_leak_drop('', '50% off everything') is False
    assert marketing_leak_drop(None, 'BOGO sale') is False
    assert marketing_leak_drop('not-an-email', 'clearance') is False


def test_retail_brand_root_not_matched_by_substring():
    # Guard: a school domain that merely CONTAINS a brand word must not match.
    # (e.g. a hypothetical 'targetschool.org' is a school, never the retailer.)
    assert marketing_leak_drop('news@targetschool.org', 'Spring fundraiser') is False


# ----- env gate: default OFF, read at call time --------------------

def test_flag_default_off():
    from smart_scanner import _marketing_leak_fix_enabled
    saved = os.environ.pop('MARKETING_LEAK_FIX_ENABLED', None)
    try:
        assert _marketing_leak_fix_enabled() is False
    finally:
        if saved is not None:
            os.environ['MARKETING_LEAK_FIX_ENABLED'] = saved


def test_flag_on_when_set():
    from smart_scanner import _marketing_leak_fix_enabled
    saved = os.environ.get('MARKETING_LEAK_FIX_ENABLED')
    try:
        os.environ['MARKETING_LEAK_FIX_ENABLED'] = '1'
        assert _marketing_leak_fix_enabled() is True
        os.environ['MARKETING_LEAK_FIX_ENABLED'] = 'off'
        assert _marketing_leak_fix_enabled() is False
    finally:
        if saved is None:
            os.environ.pop('MARKETING_LEAK_FIX_ENABLED', None)
        else:
            os.environ['MARKETING_LEAK_FIX_ENABLED'] = saved
