"""Roundup / venue marketing newsletters that leak into the digest (founder
spot-check 2026-06-07). Class (1) from the leak report: pure third-party
"what's-on" roundups, a far-away museum blast, a municipal newsletter, and a
promo-blast tennis center. None has a school division for this audience, so they
join the existing conditional cultural-venue block (newyorkfamily.com / cmom.org
/ licm.ccsend.com): dropped at the scanner PRE-extraction, UNLESS the email
carries one of this household's enrolled-program tokens (so the system un-blinds
the moment a kid actually enrolls).

Standing bars these tests lock:
- exact-domain match only — must NOT drag in the shared ESP roots (bare
  ccsend.com = Constant Contact; a soccer club on *.ccsend.com must survive).
- real school/club/studio senders are never marketing.
- the conditional 'about my kid' guard still keeps an enrolled-token email.
"""
from attribution_rules import (
    is_marketing_domain_strict,
    is_marketing_sender,
    marketing_drop_decision,
    _VENUE_DOMAINS,
)


# ----- each leaking sender is now strict-marketing ------------------

def test_mommypoppins_is_marketing():
    assert is_marketing_domain_strict('Mommy Poppins Daily <mommy@mommypoppins.com>')


def test_macaronikid_is_marketing_all_locales():
    # Same registrable domain covers every Macaroni KID locale (NYC UES + Hamptons).
    assert is_marketing_domain_strict('NYC UES Macaroni KID <anukapur@macaronikid.com>')
    assert is_marketing_domain_strict('Hamptons Macaroni KID <mackidhamptons@macaronikid.com>')


def test_pjlibrary_is_marketing():
    assert is_marketing_domain_strict('PJ Library in New York <newyork@pjlibrary.org>')


def test_cape_cod_museum_exact_subdomain_is_marketing():
    assert is_marketing_domain_strict('Cape Cod Museum <programs@ccmnh.ccsend.com>')


def test_central_park_tennis_is_marketing():
    assert is_marketing_domain_strict('Central Park Tennis Center <offers@centralparktenniscenter.com>')


def test_scarsdale_civicplus_is_marketing():
    assert is_marketing_domain_strict('Village of Scarsdale <noreply@civicplus.com>')


def test_meatpacking_district_is_marketing():
    # Neighborhood "what's-on" newsletter (hyphenated domain). Pure roundup.
    assert is_marketing_domain_strict('Meatpacking District <hello@meatpacking-district.com>')


def test_fashion_class_is_marketing():
    # Founder-directed block (2026-06-07): a real kids' studio that mass-blasts
    # promo. Conditional, so an ENROLLED family still gets it (see below).
    assert is_marketing_domain_strict('The Fashion Class <midtown@thefashionclass.com>')


# ----- exact-match safety: never drag in shared ESP roots ----------

def test_bare_ccsend_is_not_marketing():
    """ccsend.com is Constant Contact's SHARED platform — blocking the bare root
    would nuke every camp/school/club that mails through it. One typo away from
    a base-wide outage; lock it."""
    assert is_marketing_domain_strict('x@ccsend.com') is False


def test_other_ccsend_subdomain_survives():
    """A soccer club on its own *.ccsend.com subdomain must NOT be caught by the
    Cape Cod Museum entry (regression guard, mirrors test_registration_promo_drop)."""
    assert is_marketing_domain_strict('"Soccer Club" <info@oronowestonkasoccerclub.ccsend.com>') is False


# ----- real org senders are never marketing ------------------------

def test_real_school_and_studio_senders_unaffected():
    assert not is_marketing_domain_strict('PS 267 NEWS <notify@membershiptoolkit.com>')
    assert not is_marketing_domain_strict('Erik at ECFS <elandgren@ecfs.org>')
    assert not is_marketing_domain_strict('Mom <somemom@gmail.com>')


# ----- conditional: 'about my kid' guard keeps an enrolled email ---

def test_all_blocked_roundups_are_conditional_venue_domains():
    for d in ('mommypoppins.com', 'macaronikid.com', 'pjlibrary.org',
              'ccmnh.ccsend.com', 'centralparktenniscenter.com', 'civicplus.com',
              'meatpacking-district.com', 'thefashionclass.com'):
        assert d in _VENUE_DOMAINS, d


def test_fashion_class_conditional_keep_for_enrolled_family():
    # Founder blocked it, but it IS a real kids' studio — an ENROLLED family must
    # still get it. The promo names "The Fashion Class", so an enrolled token matches.
    sender = 'The Fashion Class <midtown@thefashionclass.com>'
    text = 'Join us for fashion-filled day camps at The Fashion Class this June! Campers ages 6-12.'
    assert marketing_drop_decision(sender, text, household_tokens=('the fashion class',)) is False


def test_conditional_keep_when_enrolled_token_present():
    # Central Park Tennis IS this household's enrolled program -> the email about
    # it must come through, not be dropped.
    sender = 'offers@centralparktenniscenter.com'
    text = 'Your camper is enrolled in Central Park Tennis Summer Camp; week 1 starts Monday.'
    assert marketing_drop_decision(sender, text, household_tokens=('central park tennis',)) is False


def test_conditional_drop_when_no_enrolled_token():
    sender = 'offers@centralparktenniscenter.com'
    text = 'Summer Classes & Camp starts Monday! Sign up now.'
    assert marketing_drop_decision(sender, text, household_tokens=('soccer shots',)) is True


def test_empty_tokens_conditional_roundup_falls_through_to_ai():
    # CHANGED by September audit finding #6 (empty-roster fall-through). A
    # CONDITIONAL venue/roundup domain is no longer dropped PRE-AI when the
    # household has NO enrolled tokens — we can't prove it's not about the kid,
    # and dropping unconditionally blinded exactly the no-info families the
    # founder directive protects (their town's Parks & Rec registration mail was
    # the anchor case). It now falls through to the AI, which stays the precision
    # layer and still rejects a pure "what's-on" roundup. The 'about my kid'
    # drop still applies the moment the household HAS tokens (tests above).
    assert marketing_drop_decision('mommy@mommypoppins.com',
                                   'What to do this weekend', ()) is False
