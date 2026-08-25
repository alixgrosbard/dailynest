"""ONESHOT_CAMP_WEEK_STALE (unset = ON) — undate a dragged-forward camp week.

Julie's live letter (2026-08-24, a Monday) put "Week 11 Session Start"
in Today while the same letter put "Week 12 End" that Thursday. One
calendar week cannot be two camp weeks; week 11 ended the prior
Friday. The stale row keeps its text and loses its invented date
(renders Ongoing) — never hidden, never dropped.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

WEEK_11 = ('Week 11 Session Start, Super Robotics Carnival & Park '
           '(Inventors/Masters) / Water Park Carnival (Explorers)')
WEEK_12 = ('Week 12 End, Playground Builders (Explorers); Future of '
           'Transportation (Inventors); Hack the System (Masters)')


def _parsed():
    return {
        'events': [
            {'title': WEEK_11, 'date': '2026-08-24'},
            {'title': WEEK_12, 'date': '2026-08-27'},
        ],
        'action_items': [],
    }


def test_dragged_forward_week_is_undated_not_hidden(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_WEEK_STALE', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.camp_week_stale_findings(parsed)
    assert len(findings) == 1
    f = findings[0]
    assert f['title'] == WEEK_11
    assert f['action'] == 'undate'
    assert f['cls'] == 'camp_week_stale'
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('undate') == 1
    # The stale row survives with no date; the real week-12 row keeps its.
    assert parsed['events'][0].get('date') is None
    assert parsed['events'][0].get('_check_undated')
    assert parsed['events'][1].get('date') == '2026-08-27'
    assert not oneshot_digest._row_marked_hidden(parsed['events'][0])


def test_a_consistent_week_sequence_is_left_alone(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_WEEK_STALE', raising=False)
    parsed = {
        'events': [
            {'title': WEEK_11, 'date': '2026-08-17'},
            {'title': WEEK_12, 'date': '2026-08-27'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.camp_week_stale_findings(parsed) == []


def test_registration_asks_do_not_participate(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_WEEK_STALE', raising=False)
    parsed = {
        'events': [
            {'title': 'Week 1 Session Start, Fall Soccer Clinic',
             'date': '2026-09-07'},
        ],
        'action_items': [
            {'task': 'Register for Week 2 of the Fall Soccer Clinic',
             'deadline': '2026-09-09'},
        ],
    }
    assert oneshot_digest.camp_week_stale_findings(parsed) == []


def test_two_different_programs_cannot_cross_trigger(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_WEEK_STALE', raising=False)
    parsed = {
        'events': [
            {'title': 'Week 1 Session Start, Chess Club',
             'date': '2026-09-07'},
            {'title': 'Week 5 End, Swim Team Relay Finale',
             'date': '2026-09-10'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.camp_week_stale_findings(parsed) == []


def test_store_floor_rows_are_skipped(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_WEEK_STALE', raising=False)
    parsed = _parsed()
    parsed['events'][0]['_from_store'] = True
    assert oneshot_digest.camp_week_stale_findings(parsed) == []


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_CAMP_WEEK_STALE', '0')
    assert oneshot_digest.camp_week_stale_findings(_parsed()) == []
