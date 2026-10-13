"""The To do list puts the family's own kid ahead of school-wide asks.

Founder 2026-10-13: "weight items that aren't school-wide." The list still
shows five, and anything due today or tomorrow still always shows.
"""
from datetime import date

import todo_cap

TODAY = date(2026, 10, 13)


def _row(task, child='', deadline=''):
    return ('action', {'task': task, 'child': child, 'deadline': deadline})


def _tasks(rows):
    return [r[1]['task'] for r in rows]


def test_kid_rank():
    assert todo_cap.kid_rank({'task': "Sign Lucie's field trip form", 'child': 'Lucie'}) == 0
    assert todo_cap.kid_rank({'task': 'Pay the tuition installment', 'child': ''}) == 0
    assert todo_cap.kid_rank({'task': 'RSVP for ECFS All School Town Hall'}) == 1
    assert todo_cap.kid_rank({'task': 'Pay PTA dues', 'child': 'Lucie'}) == 1


def test_a_blank_kid_tag_is_not_school_wide():
    # The kid-tag rule blanks a tag whenever it is unsure; tuition and
    # homework with no tag are still the family's own.
    rows = [_row('RSVP for ECFS All School Town Hall', '', '2026-10-14'),
            _row('Pay the tuition installment', '', '2026-10-20')]
    rows = [_row(f'Kid ask {n}', 'Jack', f'2026-10-{21 + n}') for n in range(4)] + rows
    out = _tasks(todo_cap.most_urgent_v2(rows, TODAY))
    assert 'Pay the tuition installment' in out


def test_kid_todo_beats_an_earlier_school_wide_one():
    rows = [_row('RSVP for the All School picnic', '', '2026-10-16'),
            _row("Sign Lucie's field trip form", 'Lucie', '2026-10-20')]
    out = todo_cap.most_urgent_v2(rows, TODAY)
    assert _tasks(out)[0] == "Sign Lucie's field trip form"


def test_kid_todos_win_the_five_slots():
    school = [_row(f'PTA ask {n}', '', f'2026-10-{15 + n}') for n in range(5)]
    kid = [_row(f'Jack ask {n}', 'Jack', f'2026-10-{25 + n}') for n in range(2)]
    out = _tasks(todo_cap.most_urgent_v2(school + kid, TODAY))
    assert len(out) == 5
    assert out[:2] == ['Jack ask 0', 'Jack ask 1']


def test_due_tomorrow_school_wide_still_shows():
    kid = [_row(f'Jack ask {n}', 'Jack', f'2026-10-{20 + n}') for n in range(5)]
    soon = _row('Return the PTA survey', '', '2026-10-14')
    out = _tasks(todo_cap.most_urgent_v2(kid + [soon], TODAY))
    assert 'Return the PTA survey' in out


def test_within_one_kind_soonest_first():
    rows = [_row('Jack later', 'Jack', '2026-10-25'),
            _row('Jack sooner', 'Jack', '2026-10-18')]
    assert _tasks(todo_cap.most_urgent_v2(rows, TODAY)) == ['Jack sooner', 'Jack later']
