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


# ----- promo SUBJECT from an unknown non-school sender (must DROP) --

def test_expires_tonight_subject_drops():
    assert marketing_leak_drop('sales@randomboutique.com',
                               'Final hours: everything expires tonight 11:59PM PT') is True


def test_buy_n_for_subject_drops():
    assert marketing_leak_drop('promo@someshop.com', 'Buy 2 for $100 this weekend') is True


def test_dollar_off_subject_drops():
    assert marketing_leak_drop('deals@unknownstore.com', '$10 off sitewide today') is True


def test_percent_off_subject_drops():
    assert marketing_leak_drop('mail@coolbrand.com', '25% off everything, coupon inside') is True


def test_bogo_subject_drops():
    assert marketing_leak_drop('shop@boutique.com', 'BOGO deal ends midnight') is True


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
