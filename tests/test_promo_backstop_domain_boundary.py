"""Audit #23: the promo backstop dropped any item whose source_sender CONTAINED
a denylisted domain as a raw substring. A real-estate entry like 'compass.com'
or 'homes.com' would then silently kill a venue/camp at 'events.thecompass.com'
or 'treehomes.com' (and 'amazon.com' would kill 'notamazon.com'). The drop must
match on a real domain BOUNDARY: the sender's domain equals the denylist entry
or is a proper subdomain of it. Genuine matches (compass.com itself, and its
real ESP subdomain em.compass.com) must still drop.
"""
from claude_parser import ClaudeParser


def _p():
    return ClaudeParser.__new__(ClaudeParser)


def _item(sender):
    return {'title': 'Birthday party', 'date': '2026-06-13',
            'source_sender': sender, 'child': 'Family'}


def _kept_senders(senders):
    p = _p()
    out = p._enforce_promo_backstop([_item(s) for s in senders])
    return {it['source_sender'] for it in out}


def test_lookalike_domains_are_not_dropped():
    # None of these are the denylisted domain — the denylist entry only appears
    # as a non-boundary substring. All must survive.
    survivors = _kept_senders([
        'invites@events.thecompass.com',   # contains 'compass.com'
        'rsvp@treehomes.com',              # contains 'homes.com'
        'hello@notamazon.com',             # contains 'amazon.com'
        'Camp <info@greathomes-camp.com>',  # contains 'homes' but not '.homes.com'
    ])
    assert survivors == {
        'invites@events.thecompass.com', 'rsvp@treehomes.com',
        'hello@notamazon.com', 'Camp <info@greathomes-camp.com>',
    }


def test_real_denylisted_domain_still_drops():
    # The actual denylisted domain, and a real subdomain of it, must still drop.
    survivors = _kept_senders([
        'noreply@compass.com',             # exact denylist domain
        'marketing@em.compass.com',        # real subdomain of a denylist domain
        'deals@amazon.com',                # exact denylist domain
    ])
    assert survivors == set()


def test_mixed_batch_keeps_only_the_legit_invite():
    survivors = _kept_senders([
        'invites@events.thecompass.com',   # keep (lookalike)
        'noreply@compass.com',             # drop (real estate)
    ])
    assert survivors == {'invites@events.thecompass.com'}
