"""Tests for is_marketing_domain_strict — the high-confidence marketing drop
the scanner uses PRE-AI, so it stops silently deleting real camp/school/studio
mail that merely sends from a .com bulk-mail subdomain (Finding P0 #1).

The broad prefix heuristic (is_marketing_sender) is intentionally left intact
for the other callers (family_filters/attribution); only the scanner's pre-AI
hard-drop switches to the strict check.
"""
from attribution_rules import is_marketing_domain_strict, is_marketing_sender


def test_strict_does_not_drop_camp_or_studio_on_bulk_subdomain():
    # These are exactly the senders the over-broad prefix rule was deleting.
    assert is_marketing_domain_strict('Steve & Kate <hi@email.steveandkate.com>') is False
    assert is_marketing_domain_strict('news@mail.soccershots.com') is False
    assert is_marketing_domain_strict('Studio <hello@email.mydancestudio.com>') is False


def test_strict_still_drops_explicit_known_marketing():
    assert is_marketing_domain_strict('promo@e.lego.com') is True
    assert is_marketing_domain_strict('x@plans.eventbrite.com') is True
    assert is_marketing_domain_strict('deals@ticketmaster.com') is True


def test_strict_exempts_camp_booking_platforms_and_schools():
    assert is_marketing_domain_strict('confirm@mail.campminder.com') is False
    assert is_marketing_domain_strict('news@news.ecfs.org') is False


def test_strict_handles_empty():
    assert is_marketing_domain_strict('') is False
    assert is_marketing_domain_strict(None) is False


def test_broad_heuristic_still_flags_prefix_shape_for_other_callers():
    # Documents the deliberate scope: is_marketing_sender is unchanged; only
    # the scanner stops using it as a pre-AI drop.
    assert is_marketing_sender('hi@email.steveandkate.com') is True
