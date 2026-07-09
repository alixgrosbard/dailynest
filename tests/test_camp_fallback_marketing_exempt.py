"""FIX 3 (2026-07-08) — camp fallback self-defeat guard.

A CAMP_EXTRACTION_FALLBACK event (_routing_source='camp_date_recovery') carries
the camp mailer's sender and would be re-hidden as marketing by the post-
extraction validator — so the fallback couldn't rescue the class it exists for.
apply_attribution_rules now exempts camp_date_recovery events from the marketing
hide. With FIX 1 this is belt-and-suspenders for campsite-mail; the real value is
protecting the fallback on ANY camp mailer not yet in _CAMP_PLATFORM_ROOTS.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as ar


def _sender(it):
    return it.get('source_sender')


def test_recovered_event_from_marketing_domain_survives():
    """A camp-tier-minted event from a domain that DOES look like marketing must
    NOT be flagged marketing_sender. Uses an unlisted marketing-looking camp
    mailer so FIX 3 (not FIX 1) does the work."""
    items = [{
        'title': 'First Day of Camp',
        'source_sender': 'Some Camp <camp@mail.someunlistedcamp.com>',
        'child': 'Ari',
        '_routing_source': 'camp_date_recovery',
    }]
    # sanity: this sender WOULD be marketing without the exemption
    assert ar.is_marketing_sender('camp@mail.someunlistedcamp.com') is True
    _, marketing = ar.apply_attribution_rules(
        items, 'event', sender_lookup=_sender, children_list=[])
    assert marketing == 0
    assert items[0].get('_filter_reason') != 'marketing_sender'


def test_non_recovery_event_from_marketing_domain_still_hidden():
    """A normal (non-fallback) event from the same marketing-looking domain is
    still hidden — the exemption is scoped to camp_date_recovery only."""
    items = [{
        'title': 'Sale ends soon',
        'source_sender': 'Some Camp <camp@mail.someunlistedcamp.com>',
        'child': 'Ari',
    }]
    _, marketing = ar.apply_attribution_rules(
        items, 'event', sender_lookup=_sender, children_list=[])
    assert marketing == 1
    assert items[0].get('_filter_reason') == 'marketing_sender'
