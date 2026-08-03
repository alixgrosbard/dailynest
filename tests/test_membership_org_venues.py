"""MEMBERSHIP-ORG FILTER: the venue cluster (2026-08-03).

THE DEFECT, found auditing francesmfontaine's REAL 2026-08-03 01:06 digest.

Her digest was delivered carrying:

    Colony Club - Cocktails and Calypso (Young Members), $85
    Colony Club - Gimlets and Gammon Backgammon Evening, $75
    Hallmark Channel 25th Anniversary - Talk at 92NY
    Talent is Timeless Regional Competition   <- NYC AGING. A SENIORS' event.
    ...plus her own Weill Cornell physician bill.

The founder's standing instruction has long been "block marketing and adult
items", and the mechanism for it (membership_org_filter) was built, ramped
fleet-wide on 2026-06-07, and IS enforcing. It did nothing here for one reason:
_MEMBERSHIP_ORG_SENDERS listed five domains, all from the founder's own
JCC/synagogue/scouting cluster. Frances's venues were never in scope.

WHY THE SENDER CANNOT SIMPLY BE BLOCKED, which is the whole point of this
filter: 92Y runs children's classes, Manny Cantor is a community center, and
these orgs send ONE weekly roundup containing both the adult social calendar
and the real kid programming. A sender-level block loses the kid rows; the
decision has to be per item.

WHAT THIS PINS:
  1. The four delivered adult specimens lose their hook (would_drop).
  2. Real kid content from the SAME senders keeps its hook (never dropped).
  3. Non-membership senders are untouched (the filter judges only its own).
  4. Sag Harbor Cinema stays OUT, and the two reasons why are pinned as
     xfail-style assertions so nobody "completes" the list without also
     fixing the hook vocabulary.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import membership_org_filter as mof  # noqa: E402

KIDS = ('Anthony', 'Carlin', 'Florie')


def _item(title, sender, activity_type=None):
    return {'title': title, 'source_sender': sender,
            'activity_type': activity_type}


# --------------------------------------------------------------------------- #
# 1 — THE DELIVERED SPECIMENS. Each of these reached a real customer's inbox.
# --------------------------------------------------------------------------- #

DELIVERED_ADULT = [
    ('Colony Club — Cocktails and Calypso (Young Members)',
     'Colony Club <secretary@colonyclub.org>'),
    ('Colony Club — Gimlets and Gammon Backgammon Evening',
     'Colony Club <secretary@colonyclub.org>'),
    ('Colony Club — Late Night Cocktails (following the dinner dance)',
     'Colony Club <secretary@colonyclub.org>'),
    ('Hallmark Channel 25th Anniversary – Talk at 92NY',
     'The 92nd Street Y New York <92yenresup@92ny.org>'),
    ('Talent is Timeless Regional Competition',
     'Manny Cantor Center <info@mannycantor.org>'),
]


@pytest.mark.parametrize('title,sender', DELIVERED_ADULT)
def test_delivered_adult_rows_are_now_caught(title, sender):
    kept, would_drop = mof.evaluate([_item(title, sender)], KIDS)
    assert would_drop, (
        f'{title!r} was DELIVERED to a customer in a kids digest and is still '
        'not caught. This is the exact class the founder has asked to block.')


# --------------------------------------------------------------------------- #
# 2 — THE HALF THAT MUST NOT REGRESS. Real kid rows from the SAME senders.
#     If these ever drop, the filter has eaten the reason the sender exists.
# --------------------------------------------------------------------------- #

REAL_KID_ROWS = [
    # activity_type is an unambiguous kid signal (hook 3).
    ('First day of theater', 'Manny Cantor Center <info@mannycantor.org>', 'arts'),
    # age/grade band (hook 2).
    ('Swim Lessons for ages 4-6 begin Monday',
     'The 92nd Street Y New York <92yenresup@92ny.org>', None),
    ('Kindergarten Readiness Program information session',
     'Manny Cantor Center <info@mannycantor.org>', None),
    # enrolled-program vocabulary (hook 5).
    ('Fall dance class registration for your child',
     'The 92nd Street Y New York <92yenresup@92ny.org>', None),
    # a roster kid named in the content (hook 1).
    ('Carlin — pickup time changed for Tuesday session',
     'Manny Cantor Center <info@mannycantor.org>', None),
]


@pytest.mark.parametrize('title,sender,atype', REAL_KID_ROWS)
def test_real_kid_rows_from_the_same_senders_survive(title, sender, atype):
    kept, would_drop = mof.evaluate([_item(title, sender, atype)], KIDS)
    assert kept and not would_drop, (
        f'{title!r} is real kid content from a membership org and was '
        'dropped. Losing an obligation is strictly worse than showing an ad.')


# --------------------------------------------------------------------------- #
# 3 — scope. The filter judges ONLY its own senders.
# --------------------------------------------------------------------------- #

def test_non_membership_senders_are_untouched():
    items = [_item('Cocktails and Canapes fundraiser', 'events@randomvenue.com'),
             _item('Register for fall soccer', 'communications@unitedfa.org')]
    kept, would_drop = mof.evaluate(items, KIDS)
    assert not would_drop and len(kept) == 2


# --------------------------------------------------------------------------- #
# 4 — WHY SAG HARBOR CINEMA IS NOT ON THE LIST. Both directions fail, so
#     listing it would trade one leak for two. These assertions document the
#     blockers; when someone fixes the hook vocabulary they will start
#     failing, which is the signal that the cinema can finally be added.
# --------------------------------------------------------------------------- #

def test_cinema_is_not_yet_a_membership_org_sender():
    assert not mof.is_membership_org_sender('info@sagharborcinema.org')


def test_blocker_a_film_title_containing_pickup_reads_as_carpool():
    """'Summer Noir: PICKUP On South Street' — an adult film — currently keeps
    its hook because the carpool pattern (pick[\\s-]?up) matches the TITLE."""
    assert mof.has_child_specific_hook(
        _item('Summer Noir: Pickup On South Street screening',
              'info@sagharborcinema.org'), KIDS), (
        'the pickup false-positive appears fixed — re-evaluate adding '
        'sagharborcinema.org to _MEMBERSHIP_ORG_SENDERS.')


def test_blocker_b_a_kids_matinee_has_no_hook():
    """The one genuinely-kid cinema row has no hook, so enabling the sender
    would drop it."""
    assert not mof.has_child_specific_hook(
        _item('Bend It Like Beckham (35mm) – Kids & Families Matinee (Sun)',
              'info@sagharborcinema.org'), KIDS), (
        'a "Kids & Families" hook appears to exist now — re-evaluate adding '
        'sagharborcinema.org to _MEMBERSHIP_ORG_SENDERS.')
