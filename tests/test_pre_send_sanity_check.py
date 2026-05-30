"""A3 regression tests — pre-send distribution sanity check.

Heather Soffer's 2026-05-27 case: 21 events all attributed to Charles
(her older kid), 0 to Luca (her PreK sibling at the same school). The
SHARED-SCHOOL OVERRIDE prompt rule should have caught the school-wide
ones, but the parser's keyword-richness tiebreaker won. A3 catches
this at the last step before the digest sends, by flipping
school-wide-titled items to Family when the distribution is extreme.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from unittest.mock import MagicMock


def _fake_db(children):
    db = MagicMock()
    db.get_user_children.return_value = children
    return db


def test_single_kid_household_unaffected():
    """Single-kid households can't have a distribution problem.
    Sanity check returns parsed_data unchanged."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charlie'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Charlie'},
            {'title': 'School closed for Memorial Day', 'child': 'Charlie'},
            {'title': 'Closing assembly', 'child': 'Charlie'},
            {'title': 'Memorial Day Soccer Game', 'child': 'Charlie'},
            {'title': 'PTA Meeting', 'child': 'Charlie'},
            {'title': 'Spring Break starts', 'child': 'Charlie'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    for e in out['events']:
        assert e['child'] == 'Charlie', (
            'single-kid household must not be touched'
        )


def test_two_kid_household_lopsided_flips_school_wide_to_family():
    """Heather's case: 2+ kids, all events to one kid, school-wide
    titles. A3 flips them to Family."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Charles'},
            {'title': 'School closed for Memorial Day', 'child': 'Charles'},
            {'title': 'Closing assembly', 'child': 'Charles'},
            {'title': 'Tech Working Group meeting', 'child': 'Charles'},
            {'title': 'Family Friday', 'child': 'Charles'},
            {'title': 'Early dismissal at 12:00pm', 'child': 'Charles'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    flipped_titles = [e['title'] for e in out['events'] if e['child'] == 'Family']
    assert 'All School Shabbat Dinner' in flipped_titles
    assert 'School closed for Memorial Day' in flipped_titles
    assert 'Closing assembly' in flipped_titles
    assert 'Family Friday' in flipped_titles


def test_two_kid_household_kid_specific_items_kept():
    """Items that DON'T match a school-wide phrase must keep their
    original attribution — we only flip the unambiguous school-wide
    rows, not kid-specific ones."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Charles'},
            {'title': 'mighty champs OT session', 'child': 'Charles'},
            {'title': 'Charles -- Areefs Birthday Celebration', 'child': 'Charles'},
            {'title': 'Tech Working Group meeting', 'child': 'Charles'},
            {'title': 'Closing assembly', 'child': 'Charles'},
            {'title': 'Early dismissal at 12:00pm', 'child': 'Charles'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    # OT session + Areefs Birthday (kid-specific) must stay Charles
    kid_specific = [e for e in out['events']
                    if 'OT session' in e['title']
                    or 'Areefs' in e['title']]
    for e in kid_specific:
        assert e['child'] == 'Charles', (
            f'kid-specific row must stay Charles: {e}'
        )


def test_kid_prefixed_family_friday_not_overflipped():
    """V10 (audit 2026-05-29): a kid-specific 'Family Friday' SERIES titled
    'Lyla -- Family Friday: 1C ...' must NOT be flipped to Family. A3's old
    substring match on 'family friday' over-flipped it, contradicting
    attribution_rules' ^family anchor (and tests/test_attribution_rules.py:99
    asserts is_all_school_title is False on that exact title). Genuinely
    school-wide rows must still flip — including ones only is_all_school_title
    catches (e.g. Field Day), proving the convergence broadened, not narrowed,
    coverage."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Lyla'}, {'name': 'Bodie'}])
    parsed = {
        'events': [
            {'title': 'Lyla -- Family Friday: 1C Inclusive Playground', 'child': 'Lyla'},
            {'title': 'All School Shabbat Dinner', 'child': 'Lyla'},
            {'title': 'Closing assembly', 'child': 'Lyla'},
            {'title': 'Early dismissal at 12:00pm', 'child': 'Lyla'},
            {'title': 'Field Day', 'child': 'Lyla'},
            {'title': 'PTA Meeting', 'child': 'Lyla'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    by_title = {e['title']: e['child'] for e in out['events']}
    # The kid-specific Family Friday series stays on Lyla (the V10 fix).
    assert by_title['Lyla -- Family Friday: 1C Inclusive Playground'] == 'Lyla'
    # ... while genuinely school-wide rows still flip to Family.
    assert by_title['All School Shabbat Dinner'] == 'Family'
    assert by_title['Early dismissal at 12:00pm'] == 'Family'  # SANITY substring
    assert by_title['Field Day'] == 'Family'  # only is_all_school_title catches this


def test_leading_family_friday_still_flips():
    """A genuinely school-wide 'Family Friday' (leading the title, no kid
    prefix) must STILL flip to Family — handled by is_all_school_title's
    ^family anchor after the substring phrase was removed."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'Family Friday Potluck', 'child': 'Charles'},
            {'title': 'All School Shabbat Dinner', 'child': 'Charles'},
            {'title': 'Closing assembly', 'child': 'Charles'},
            {'title': 'PTA Meeting', 'child': 'Charles'},
            {'title': 'Memorial Day', 'child': 'Charles'},
            {'title': 'Spring break', 'child': 'Charles'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    by_title = {e['title']: e['child'] for e in out['events']}
    assert by_title['Family Friday Potluck'] == 'Family'


def test_low_volume_household_unaffected():
    """If total items < SANITY_MIN_ITEMS, random fluctuation could
    make distribution look lopsided. Don't trigger on small batches."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Charles'},
            {'title': 'School closed', 'child': 'Charles'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    for e in out['events']:
        assert e['child'] == 'Charles', (
            'low-volume distribution must not trigger flip'
        )


def test_balanced_distribution_unaffected():
    """If two kids have balanced attribution (50/50 or 70/30), the
    sanity check doesn't fire — only extreme >= 95% triggers."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Charles'},
            {'title': 'School closed', 'child': 'Charles'},
            {'title': 'Closing assembly', 'child': 'Luca'},
            {'title': 'Pre-K trip', 'child': 'Luca'},
            {'title': '1st grade picnic', 'child': 'Charles'},
            {'title': 'Spring break', 'child': 'Luca'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    # 'School closed' would normally be a Family candidate — but
    # distribution is balanced (3 Charles, 3 Luca), so don't fire
    assert out['events'][1]['child'] == 'Charles', (
        'balanced distribution must not trigger'
    )


def test_action_items_also_scanned():
    """The check spans events + action_items + items_to_bring."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'practice 1', 'child': 'Charles'},
            {'title': 'practice 2', 'child': 'Charles'},
        ],
        'action_items': [
            {'task': 'sign permission slip for school closed day',
             'child': 'Charles'},
            {'task': 'closing assembly attire',
             'child': 'Charles'},
            {'task': 'Memorial Day weekend plan', 'child': 'Charles'},
        ],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    # action_items with school-wide phrases must flip to Family
    flipped_tasks = [a['task'] for a in out['action_items']
                     if a['child'] == 'Family']
    assert any('closing assembly' in t for t in flipped_tasks), (
        f'expected closing assembly to flip, got {flipped_tasks}'
    )


def test_no_kid_attribution_unaffected():
    """If no items have a kid attributed, sanity check is a no-op."""
    from main import _pre_send_sanity_check
    db = _fake_db([{'name': 'Charles'}, {'name': 'Luca'}])
    parsed = {
        'events': [
            {'title': 'All School Shabbat Dinner', 'child': 'Family'},
            {'title': 'School closed', 'child': 'Family'},
            {'title': 'Closing assembly', 'child': 'Family'},
            {'title': 'Memorial Day', 'child': 'Family'},
            {'title': 'PTA Meeting', 'child': 'Family'},
            {'title': 'Spring Break', 'child': 'Family'},
        ],
        'action_items': [],
        'items_to_bring': [],
    }
    out = _pre_send_sanity_check(parsed, db, 'u1')
    for e in out['events']:
        assert e['child'] == 'Family', (
            'all-Family already, must not change'
        )


def test_fail_open_on_exception():
    """If db.get_user_children raises, return parsed_data unchanged.
    The sanity check must NEVER block a digest from sending."""
    from main import _pre_send_sanity_check
    db = MagicMock()
    db.get_user_children.side_effect = RuntimeError('db broken')
    parsed = {'events': [{'title': 'test', 'child': 'Family'}],
              'action_items': [], 'items_to_bring': []}
    out = _pre_send_sanity_check(parsed, db, 'u1')
    assert out == parsed, 'fail-open: parsed_data returned unchanged'
