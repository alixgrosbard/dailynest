"""September hardening for the judge detectors (2026-07-18).

Two deterministic fixes verified here against the audit archetypes:

  FIX 1 — solicitation co-signal requirement. The weak tokens "join us",
    "sign-up", and a bare "order" only count as marketing in
    ``jc._is_marketing_solicitation`` when a retail/price co-signal ($ amount,
    % off, per-period rate, promo/sale vocabulary) appears in the same text.
    Otherwise legit September school events (Room Parent Sign-Up, PTA Welcome
    Coffee, Picture Day order forms) were mis-read as marketing and could be
    hidden for a roster kid by the sweep's registered-kid protection.

  FIX 2 — September vocabulary for the fulfill floor. ``_has_fulfill_signal``
    now rescues back-to-school FULFILL archetypes (back to school night, meet
    the teacher, curriculum night, orientation, open house in school context,
    first day of school, supply list, picture day, spirit week/day,
    arrival/dismissal procedures, bus route) when the floor flag is on — while
    still dropping priced cold-acquisition ads and retail promos.

Pure + offline; imports only judge_consumer. The floor flag default state is
unchanged (default OFF) — these tests call the detector directly, which is flag-
independent (the flag only gates whether a firing floor turns a drop into a
keep in apply_judge).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import judge_consumer as jc

SCHOOL_SENDER = 'Oakwood School <office@oakwood-school.org>'
KIDS = ['Sam']


# ---------------------------------------------------------------------------
# FIX 1 — solicitation co-signal requirement
# ---------------------------------------------------------------------------

# Legit September school items: the weak token is present but NO retail/price
# co-signal -> NOT marketing.
FIX1_NOT_MARKETING = [
    ('Room Parent Sign-Up', ''),
    ('PTA Welcome Coffee', 'Join us for coffee and meet the board.'),
    ('Picture Day — order forms went home', 'Order forms went home today.'),
    ('After-school clubs sign-up', 'Sign up through the parent portal by Friday.'),
    ('Join us for Back to School Night', 'Visit each classroom.'),
]


@pytest.mark.parametrize('title,body', FIX1_NOT_MARKETING)
def test_fix1_weak_token_without_cosignal_is_not_marketing(title, body):
    assert jc._is_marketing_solicitation(title, body) is False


# Real solicitations: the weak token co-occurs with a retail/price signal, OR a
# strong cold-join token stands alone -> marketing.
FIX1_IS_MARKETING = [
    ('Join Little Kickers — fall soccer $189/season', ''),
    ('Order your yearbook — 15% off this week', ''),
    ('Sign up for fall soccer', 'Register now — $200/season, promo code FALL15'),
    ('Register your child for Soccer Stars', 'Use promo code SUPERDADS26'),
    ('Now enrolling for fall session', 'Spots filling fast.'),
    ('Summer sale', '20% off sitewide'),
]


@pytest.mark.parametrize('title,body', FIX1_IS_MARKETING)
def test_fix1_solicitation_with_cosignal_or_strong_token_is_marketing(title, body):
    assert jc._is_marketing_solicitation(title, body) is True


def test_fix1_bare_order_alone_is_not_marketing():
    # A bare "order" with no price/promo is a school logistics word, not retail.
    assert jc._is_marketing_solicitation('Order forms went home', '') is False


# ---------------------------------------------------------------------------
# FIX 2 — September vocabulary for the fulfill floor
# ---------------------------------------------------------------------------

# The 11 back-to-school FULFILL archetypes the floor must rescue (all in a
# school context, no price/strong-join veto) -> fulfill_signal True.
SEPTEMBER_RESCUE = [
    ('Back to School Night — Thursday Sept 12',
     'Join us for Back to School Night in your child classroom.'),
    ('Meet the Teacher', 'Come meet Sam teacher before the first day.'),
    ('Curriculum Night for 2nd grade', 'Curriculum night covers the year ahead.'),
    ('Open House at Oakwood School', 'Our school open house is Sept 5.'),
    ('Kindergarten Orientation', 'Orientation for new kindergarten families.'),
    ('First Day of School is September 4',
     'The first day of school for all grades is Sept 4.'),
    ('School supply list for 2nd grade', 'Here is the supply list for the fall.'),
    ('Picture Day is September 20', 'Picture day for all classes; forms sent home.'),
    ('Spirit Week schedule', 'Spirit week themes for each day next week.'),
    ('Arrival and dismissal procedures',
     'New drop-off and dismissal procedures for the school year.'),
    ('Bus route assignments for fall', 'Your child bus route and stop time.'),
]


@pytest.mark.parametrize('title,body', SEPTEMBER_RESCUE)
def test_fix2_september_archetypes_are_floored(title, body):
    assert jc._has_fulfill_signal(
        title, description=body, sender=SCHOOL_SENDER, kid_names=KIDS) is True


# September vocabulary must NOT rescue priced cold-acquisition ads / retail
# promos / adult galas even when they carry a September token like "open house".
SEPTEMBER_STAY_DROP = [
    ('30% off everything this weekend', 'Shop new summer styles for kids.',
     SCHOOL_SENDER),
    ('Adults-only PTA gala', 'Cocktails and auction for parents.', SCHOOL_SENDER),
    ('Register your child for Soccer Stars — open house Sat, $189/season',
     'Spots filling fast', 'hello@mail.soccerstars.com'),
    ('Now enrolling: fall soccer open house', 'Register now, $200/session',
     'promo@soccerstars.com'),
    ('Open house — join our fall enrichment program', 'Enroll today, $300/session',
     'ads@enrich.com'),
]


@pytest.mark.parametrize('title,body,sender', SEPTEMBER_STAY_DROP)
def test_fix2_priced_or_adult_september_shaped_not_floored(title, body, sender):
    assert jc._has_fulfill_signal(
        title, description=body, sender=sender, kid_names=KIDS) is False


def test_fix2_september_needs_context():
    # A September token with NO kid/camp/school context does not floor (a generic
    # "open house" from a realtor is not a school event).
    assert jc._has_fulfill_signal(
        'Open house Sunday 1-3pm', description='Come tour the property.',
        sender='agent@realty.com', kid_names=[]) is False


def test_fix2_floor_flag_default_off_unchanged(monkeypatch):
    # FIX 2 did NOT change the floor's default flag state — still OFF by default.
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    assert jc._judge_fulfill_floor_enabled() is False
