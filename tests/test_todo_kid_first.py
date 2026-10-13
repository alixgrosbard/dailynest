"""The To do list puts the family's own kid ahead of school-wide asks.

Founder 2026-10-13: "weight items that aren't school-wide." The list still
shows five, and anything due today or tomorrow still always shows.
"""
from datetime import date, datetime

import pytest

import todo_cap
from digest_sender import DigestSender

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


# Astra's review of PR 637: library books, conferences and enrollment are
# often a child's own task, so they keep their place in the five.
PERSONAL = [
    'Return library books',
    'Sign up for Laura Delay ARC parent-teacher conference',
    'Book a parent-teacher conference slot',
    'Complete kindergarten enrollment',
    'Register for fall soccer',
    'Turn in the school registration packet',
]


@pytest.mark.parametrize('task', PERSONAL)
def test_personal_tasks_are_never_school_wide(task):
    assert todo_cap.kid_rank({'task': task, 'child': ''}) == 0


def test_naming_the_kid_is_never_school_wide():
    assert todo_cap.kid_rank({'task': "Pay Lucie's PTA fee", 'child': 'Lucie'}) == 0


def _render_todo(actions, monkeypatch):
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_CAP_COUNT', raising=False)
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 13, 7, 0)
    sender._evening_letter_active_cache = False
    parsed = {'_one_brain_two_layer': True, 'events': [],
              'action_items': [dict(a) for a in actions]}
    sections = sender._one_brain_chronological_sections(parsed)
    assert sections[-1][0] == 'To do'
    return [i['task'] for _k, i in sections[-1][1]]


@pytest.mark.parametrize('task', PERSONAL)
def test_rendered_letter_keeps_an_earlier_personal_task(task, monkeypatch):
    # The personal task is due first; five later asks compete for the
    # slots. Before the fix a wrong "school-wide" read pushed it out.
    later = [{'task': f'Pay fee {n}', 'deadline': f'2026-10-{20 + n}'}
             for n in range(5)]
    shown = _render_todo([{'task': task, 'deadline': '2026-10-17'}] + later,
                         monkeypatch)
    assert shown[0] == task


def test_rendered_letter_puts_a_true_school_wide_ask_after_the_kids(monkeypatch):
    kid = [{'task': f"Sign Jack's form {n}", 'child': 'Jack',
            'deadline': f'2026-10-{20 + n}'} for n in range(5)]
    shown = _render_todo(
        [{'task': 'RSVP for the All School Town Hall', 'deadline': '2026-10-16'}]
        + kid, monkeypatch)
    assert 'RSVP for the All School Town Hall' not in shown
    assert len(shown) == 5


# Astra's second review of PR 637: the registered kids are checked on their
# own, so a to-do naming Maya stays the family's even when its tag is
# blank, Family or Unknown.
class _Roster:
    def get_user_children(self, user_id):
        return [{'name': 'Maya'}]


def _render_with_roster(actions, monkeypatch):
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_CAP_COUNT', raising=False)
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=_Roster(), user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 13, 7, 0)
    sender._evening_letter_active_cache = False
    parsed = {'_one_brain_two_layer': True, 'events': [],
              'action_items': [dict(a) for a in actions]}
    sections = sender._one_brain_chronological_sections(parsed)
    assert sections[-1][0] == 'To do'
    return [i['task'] for _k, i in sections[-1][1]]


@pytest.mark.parametrize('label', ['', 'Family', 'Unknown', 'Maya'])
def test_rendered_letter_keeps_a_named_kids_pta_task_whatever_its_tag(
        label, monkeypatch):
    later = [{'task': f'Pay fee {n}', 'deadline': f'2026-10-{20 + n}'}
             for n in range(5)]
    shown = _render_with_roster(
        [{'task': "Pay Maya's PTA fee", 'child': label,
          'deadline': '2026-10-17'}] + later, monkeypatch)
    assert shown[0] == "Pay Maya's PTA fee"


def test_rendered_letter_still_lowers_a_pta_task_naming_no_kid(monkeypatch):
    kid = [{'task': f"Sign Maya's form {n}", 'child': 'Maya',
            'deadline': f'2026-10-{20 + n}'} for n in range(5)]
    shown = _render_with_roster(
        [{'task': 'Pay PTA dues', 'child': 'Family',
          'deadline': '2026-10-17'}] + kid, monkeypatch)
    assert 'Pay PTA dues' not in shown


def test_kid_rank_reads_the_roster_on_its_own():
    item = {'task': "Pay Maya's PTA fee", 'child': ''}
    assert todo_cap.kid_rank(item) == 1
    assert todo_cap.kid_rank(item, ['Maya']) == 0
    assert todo_cap.kid_rank({'task': "Pay Maya's PTA fee", 'child': 'Family'},
                             ['Jack', 'Maya']) == 0
