"""Unit tests for the /admin/cleanse-marketing retroactive cleanup matcher.

The route hides ALREADY-STORED retail/marketing items that the new forward
marketing-leak filter would now catch. Its match decision is delegated entirely
to attribution_rules.marketing_leak_drop applied to the stored item's SENDER.

These tests lock the per-item (sender -> should_hide) decision the route makes
for EVENTS (the primary path: events carry source_sender). They prove a
retail-brand event is selected, while a .edu/school event and a camp-platform
event are NOT — i.e. the cleanup can never touch a real school/camp item.

Admin-route wiring (key gate, dry-run/execute, processed_emails join for
actions) mirrors the verified /admin/cleanse-transactional endpoint
character-for-character; the load-bearing new logic is the matcher, tested here.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from attribution_rules import marketing_leak_drop


def _would_hide(sender, subject=''):
    """Mirror the route's _drop(): fail-open, sender-domain match."""
    try:
        return bool(marketing_leak_drop(sender, subject or ''))
    except Exception:
        return False


# ----- retail-brand EVENTS must be SELECTED for hide -----------------

def test_retail_brand_event_selected():
    # The golf-ball / Tordre specimens were stored EVENTS with a retail sender.
    assert _would_hide('DICK\'S <promos@e.dickssportinggoods.com>',
                       'Buy 2 for $100 Callaway Golf Balls') is True
    assert _would_hide('Tordre <hi@tordre.com>', 'New for you') is True
    assert _would_hide('Instacart <offers@instacart.com>',
                       '$10 off your next order') is True
    assert _would_hide('news@em.nike.com', 'Member exclusive') is True


# ----- school (.edu/.org) EVENTS must NOT be selected ----------------

def test_school_event_not_selected():
    assert _would_hide('PTA <office@lincoln.edu>',
                       'Field day next Friday') is False
    assert _would_hide('Greenwood Elementary <news@greenwood.org>',
                       'Spring sale fundraiser 20% off') is False
    assert _would_hide('Ms. Rivera <rivera@district12.k12.ny.us>',
                       'Permission slip due') is False


# ----- camp/activity-platform EVENTS must NOT be selected ------------

def test_camp_platform_event_not_selected():
    # Real camp logistics ride these booking-platform subdomains.
    assert _would_hide('Camp Walden <noreply@mail.campminder.com>',
                       'Bus pickup 8am Monday') is False
    assert _would_hide('Sawyer <hello@hi.sawyer.com>',
                       'Your class schedule') is False
    assert _would_hide('UltraCamp <notify@ultracamp.com>',
                       'Packing list') is False


# ----- defensive: missing / junk sender = KEEP (no false hide) -------

def test_missing_sender_kept():
    assert _would_hide(None, 'anything') is False
    assert _would_hide('', '$10 off sitewide') is False
    # A promo SUBJECT from a non-retail-domain sender is KEPT (Signal-2 removed).
    assert _would_hide('troopmom@gmail.com', 'Last day to order popcorn!') is False
