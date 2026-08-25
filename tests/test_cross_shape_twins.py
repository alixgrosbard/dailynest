"""ONESHOT_CROSS_SHAPE_TWINS (unset = ON) — one thing, one row, whatever
the shape.

Four live letters on 2026-08-24 each showed the same item twice in a way
the shape-blind folds cannot see:

- Erica: 'Confirm or reschedule Dr. Kalnicki appointment' rendered twice
  back to back — one copy an event, one an action — and leaked into her
  subject line twice. exact_duplicate_findings groups per kind, so a
  cross-kind exact twin is invisible to it.
- Samantha: action 'Register before summer semester registration closes'
  next to event 'Summer Semester Registration Closes' (same day, same
  kid). Every word of the event already sits inside the action row.
- Samantha again: fragment row 'Summer Camp Weeks Run Through' under
  'Quaker Ridge Golf Club: Week 11 camp end', whose own description says
  'Summer camp weeks run through this Friday.' The near-dup fold needs
  0.8 title overlap; these share one word.
- Jordan: 'Central Synagogue: Family Camp, Michigan: last day' and
  'Family Camp, Michigan ends (YMCA Storer Camps, Jackson, MI)' — same
  kid, same day, byte-identical description.

The fold keeps the most informative copy; the twin routes to the Hidden
footer, one tap back. A named kid never folds into a different named kid.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


def _find(parsed):
    return oneshot_digest.cross_shape_twin_findings(parsed)


# ---------------------------------------------------------------- anchors

def test_erica_cross_kind_exact_title_folds_once(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or reschedule Dr. Kalnicki appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Davey', 'date': '2026-08-24',
                    'description': ''}],
        'action_items': [{'task': title, 'child': 'Davey',
                          'deadline': '2026-08-24',
                          'description': 'She will wait for a new time '
                                         'after the 9:45 visit was moved.'}],
    }
    findings = _find(parsed)
    assert len(findings) == 1
    f = findings[0]
    assert f['action'] == 'fold'
    assert f['cls'] == 'exact_duplicate'
    # The bare event folds; the described action survives.
    assert f['kind'] == 'event'
    assert f['keep'] == title


def test_samantha_deadline_event_echoes_the_register_action(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [{'title': 'Summer Semester Registration Closes',
                    'child': 'Benny', 'date': '2026-09-01',
                    'description': ''}],
        'action_items': [{'task': 'Register before summer semester '
                                  'registration closes',
                          'child': 'Benny', 'deadline': '2026-09-01',
                          'description': 'Summer semester signup window '
                                         'ends Tuesday.'}],
    }
    findings = _find(parsed)
    assert len(findings) == 1
    assert findings[0]['kind'] == 'event'
    assert findings[0]['title'] == 'Summer Semester Registration Closes'


def test_samantha_fragment_title_contained_in_hosts_description(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [
            {'title': 'Quaker Ridge Golf Club: Week 11 camp end',
             'child': 'Benny', 'date': '2026-08-28',
             'description': 'Summer camp weeks run through this Friday.'},
            {'title': 'Summer Camp Weeks Run Through',
             'child': 'Benny', 'date': '2026-08-28', 'description': ''},
        ],
        'action_items': [],
    }
    findings = _find(parsed)
    assert len(findings) == 1
    assert findings[0]['title'] == 'Summer Camp Weeks Run Through'
    assert findings[0]['keep'] == 'Quaker Ridge Golf Club: Week 11 camp end'


def test_rachel_orientation_clock_fragment_folds(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [
            {'title': 'Annual Program Orientation', 'child': 'Myla',
             'date': '2026-09-10',
             'description': 'Orientation at 5:30pm for the 2026-2027 '
                            'Annual Program season at Broadway Dance '
                            'Center, 37 W 65th St, NYC.'},
            {'title': 'Orientation @ 5:30pm', 'child': 'Myla',
             'date': '2026-09-10', 'description': ''},
        ],
        'action_items': [],
    }
    findings = _find(parsed)
    assert len(findings) == 1
    assert findings[0]['title'] == 'Orientation @ 5:30pm'


def test_jordan_identical_description_twin_folds(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [
            {'title': 'Central Synagogue: Family Camp, Michigan: last day',
             'child': 'Mason', 'date': '2026-09-13',
             'description': 'Enrolled Family Camp session ends.'},
            {'title': 'Family Camp, Michigan ends (YMCA Storer Camps, '
                      'Jackson, MI)',
             'child': 'Mason', 'date': '2026-09-13',
             'description': 'Enrolled Family Camp session ends.'},
        ],
        'action_items': [],
    }
    findings = _find(parsed)
    assert len(findings) == 1
    assert 'same description' in findings[0]['reason']


# ----------------------------------------------------------------- guards

def test_different_named_kids_never_fold(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or request a change for dental appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Myla', 'date': '2026-08-24',
                    'description': ''}],
        'action_items': [{'task': title, 'child': 'Emmie',
                          'deadline': '2026-08-24', 'description': ''}],
    }
    assert _find(parsed) == []


def test_different_days_never_fold(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or reschedule Dr. Kalnicki appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Davey', 'date': '2026-08-24',
                    'description': ''}],
        'action_items': [{'task': title, 'child': 'Davey',
                          'deadline': '2026-08-31', 'description': ''}],
    }
    assert _find(parsed) == []


def test_two_different_title_clocks_are_two_real_slots(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [
            {'title': 'Swim heats at 9:00 AM for the relay team',
             'child': 'Etta', 'date': '2026-08-24',
             'description': 'Relay team heats and finals swim meet.'},
            {'title': 'Swim finals at 2:00 PM', 'child': 'Etta',
             'date': '2026-08-24', 'description': ''},
        ],
        'action_items': [],
    }
    assert _find(parsed) == []


def test_event_with_its_own_information_stays(monkeypatch):
    """A title with a token the other row does not carry is not an echo."""
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [{'title': 'Field trip to the Bronx Zoo',
                    'child': 'Liam', 'date': '2026-09-05',
                    'description': ''}],
        'action_items': [{'task': 'Sign the field trip permission slip',
                          'child': 'Liam', 'deadline': '2026-09-05',
                          'description': ''}],
    }
    assert _find(parsed) == []


def test_a_todo_never_folds_into_a_calendar_row(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [{'title': 'Fall Gala registration night with dinner '
                             'and silent auction',
                    'child': 'Riley', 'date': '2026-09-20',
                    'description': 'Registration and gala dinner details '
                                   'for families.'}],
        'action_items': [{'task': 'Fall gala registration',
                          'child': 'Riley', 'deadline': '2026-09-20',
                          'description': ''}],
    }
    assert _find(parsed) == []


def test_store_floor_twin_is_never_folded(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or reschedule Dr. Kalnicki appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Davey', 'date': '2026-08-24',
                    'description': '', '_from_store': True}],
        'action_items': [{'task': title, 'child': 'Davey',
                          'deadline': '2026-08-24', 'description': ''}],
    }
    findings = _find(parsed)
    # The store-floor copy survives; only the other copy may fold.
    assert all(not (f['kind'] == 'event' and f['idx'] == 0)
               for f in findings)


def test_short_boilerplate_description_is_not_an_identity(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    parsed = {
        'events': [
            {'title': 'First Day of School at Fieldston campus',
             'child': 'Hannah', 'date': '2026-09-10',
             'description': 'Published school calendar'},
            {'title': 'Fieldston Lower opening assembly for families',
             'child': 'Hannah', 'date': '2026-09-10',
             'description': 'Published school calendar'},
        ],
        'action_items': [],
    }
    assert _find(parsed) == []


def test_kill_switch_restores_the_previous_letter(monkeypatch):
    monkeypatch.setenv('ONESHOT_CROSS_SHAPE_TWINS', '0')
    title = 'Confirm or reschedule Dr. Kalnicki appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Davey', 'date': '2026-08-24',
                    'description': ''}],
        'action_items': [{'task': title, 'child': 'Davey',
                          'deadline': '2026-08-24', 'description': ''}],
    }
    assert _find(parsed) == []


# ------------------------------------------------------------ application

def test_apply_hides_the_twin_and_keeps_the_survivor(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or reschedule Dr. Kalnicki appointment'
    parsed = {
        'events': [{'title': title, 'child': 'Davey', 'date': '2026-08-24',
                    'description': ''}],
        'action_items': [{'task': title, 'child': 'Davey',
                          'deadline': '2026-08-24',
                          'description': 'She will wait for a new time.'}],
    }
    findings = _find(parsed)
    applied = oneshot_digest.apply_check_actions(parsed, findings)
    assert applied.get('fold') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['action_items'][0])


def test_three_copies_fold_down_to_one(monkeypatch):
    monkeypatch.delenv('ONESHOT_CROSS_SHAPE_TWINS', raising=False)
    title = 'Confirm or request a change for dental appointment'
    parsed = {
        'events': [
            {'title': title, 'child': 'Emmie', 'date': '2026-08-24',
             'description': 'Her slot is Monday at 9:30 AM.'},
        ],
        'action_items': [
            {'task': title, 'child': 'Emmie', 'deadline': '2026-08-24',
             'description': ''},
            {'task': title, 'child': 'Emmie', 'deadline': '2026-08-24',
             'description': ''},
        ],
    }
    all_findings = (oneshot_digest.exact_duplicate_findings(parsed)
                    + _find(parsed))
    oneshot_digest.apply_check_actions(parsed, all_findings)
    visible = [r for r in (parsed['events'] + parsed['action_items'])
               if not oneshot_digest._row_marked_hidden(r)]
    assert len(visible) == 1
