"""CROSS-KID FOLD GUARD (2026-07-10, karyn.marciniak spot-check).

Two rows attributed to DIFFERENT single registered kids must not fold into one
card unless their titles are near-identical (the genuinely-shared-event case the
kid-UNION fix 807f1df handles). Anchor: Hazel's 'Private swim lesson with
Brandon, big pool' got folded as a sub-line UNDER Etta's 'Private swim lesson
with Emily K., little pool' — same day+time+activity, but a DISTINCT event.

The guard reads the caller's roster. With no roster it is disabled, so the
pre-guard behavior is byte-identical (covered by the every-other consolidation
test suite plus the explicit no-roster test here).
"""
from event_consolidation import (
    _same_event, group_events, consolidate_event_lists,
    _registered_first_lowers,
)

KARYN_KIDS = [{'name': 'Etta'}, {'name': 'Hazel'}]
KARYN_LOWERS = _registered_first_lowers(KARYN_KIDS)


def _ev(title, child, date='2026-07-15', sender='schedule@swimschool.com',
        src='msg-swim'):
    return {
        'title': title, 'child': child, 'child_name': child,
        'date': date, 'start_time': date,
        'source_sender': sender, 'sender': sender,
        'source_email_id': src, 'gmail_id': src,
    }


def test_distinct_kid_distinct_swim_rows_do_not_fold():
    # The anchor: Etta + little pool vs Hazel + big pool. Same day, same activity
    # ('Private swim lesson'), but a DISTINCT event (different pool, different
    # kid). Title overlap here (0.67) is ABOVE the 0.6 fold threshold, so WITHOUT
    # the guard these two would fold and one would render as a sub-line under the
    # other. The guard blocks that.
    a = _ev('Private swim lesson little pool', 'Etta')
    b = _ev('Private swim lesson big pool', 'Hazel')
    assert _same_event(a, b, KARYN_LOWERS) is False
    groups = group_events([a, b], KARYN_LOWERS)
    assert len(groups) == 2  # each stands alone


def test_distinct_kid_distinct_swim_via_consolidate():
    pd = {'events': [
        _ev('Private swim lesson little pool', 'Etta'),
        _ev('Private swim lesson big pool', 'Hazel'),
    ]}
    removed = consolidate_event_lists(pd, known_children=KARYN_KIDS)
    assert removed == 0
    assert len(pd['events']) == 2
    kids = sorted((e.get('child') or '') for e in pd['events'])
    assert kids == ['Etta', 'Hazel']


def test_genuinely_shared_event_still_folds_with_union_pill():
    # Same title on both kids ('Color War') = the genuinely-shared event. The
    # kids' names aren't in the title, so after kid-strip the distinctive tokens
    # are identical -> near-identical -> the guard does NOT block; kids union.
    a = _ev('Color War', 'Etta', sender='office@campnest.com', src='msg-cw')
    b = _ev('Color War', 'Hazel', sender='office@campnest.com', src='msg-cw')
    assert _same_event(a, b, KARYN_LOWERS) is True
    pd = {'events': [a, b]}
    removed = consolidate_event_lists(pd, known_children=KARYN_KIDS)
    assert removed == 1
    assert len(pd['events']) == 1
    # kid-set unions (two distinct kids -> Family per _merge_kids)
    assert (pd['events'][0].get('child') or '').lower() == 'family'


def test_per_kid_first_day_titles_still_fold():
    # 'Jack's first day of camp' vs 'Lucie's first day of camp' — the kids' names
    # ARE in the titles, but the kid-strip removes them and the remaining tokens
    # match, so this near-identical per-kid split still folds (807f1df case).
    kids = [{'name': 'Jack'}, {'name': 'Lucie'}]
    lowers = _registered_first_lowers(kids)
    a = _ev("Jack's first day of camp", 'Jack', sender='office@campnest.com',
            src='msg-fd')
    b = _ev("Lucie's first day of camp", 'Lucie', sender='office@campnest.com',
            src='msg-fd')
    assert _same_event(a, b, lowers) is True


def test_same_kid_folds_unchanged():
    # Two rows for the SAME kid (a scheduling drift) are not two DISTINCT kids ->
    # the guard never applies; ordinary same-event folding is unaffected.
    a = _ev('Private swim lesson with Emily K., little pool', 'Etta')
    b = _ev('Private swim lesson with Emily K., little pool', 'Etta')
    assert _same_event(a, b, KARYN_LOWERS) is True


def test_no_roster_is_byte_identical_no_block():
    # No roster -> guard disabled -> the distinct-kid swim rows fold exactly as
    # they did before the guard shipped (title overlap 0.67 >= 0.6, same sender).
    a = _ev('Private swim lesson little pool', 'Etta')
    b = _ev('Private swim lesson big pool', 'Hazel')
    assert _same_event(a, b) is True  # default reg_lowers=frozenset() -> no guard


def test_unregistered_label_not_treated_as_distinct_kid():
    # A label that isn't on the roster ('Family') is out of scope -> guard does
    # not fire; ordinary folding rules decide (same sender, overlap 0.67 -> fold).
    a = _ev('Private swim lesson little pool', 'Family')
    b = _ev('Private swim lesson big pool', 'Hazel')
    assert _same_event(a, b, KARYN_LOWERS) is True
