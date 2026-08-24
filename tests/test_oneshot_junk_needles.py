"""ONESHOT_JUNK_NEEDLES_FLOOR (unset = ON) — code hides frozen junk.

Comedy tickets, city-hall paperwork, and camp FAQ paste leave the
visible letter. A headline that names a registered kid is left alone.
Grok still cannot hide.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CHILDREN


def _parsed():
    return {
        'events': [
            {'title': 'Gabriel Iglesias extra dates',
             'description': 'Adult ticket holders only.', 'date': '2026-09-12'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
            {'title': 'Take Jack to Gabriel Iglesias',
             'description': '', 'date': '2026-09-12'},
            {'title': 'City Council candidate paperwork',
             'description': 'Submit candidate nomination forms.',
             'date': '2026-08-28', '_from_store': True},
        ],
        'action_items': [
            {'task': 'Ensure each add-on is selected once',
             'deadline': None,
             'description': 'Swimming and archery are not electives. '
                            'camps@berkeley.edu'},
            {'task': 'RSVP to Lucie picnic', 'deadline': None},
        ],
    }


def test_junk_needles_match_the_eval_list():
    import oneshot_xai_compare as cmp
    assert oneshot_digest.JUNK_NEEDLES == cmp.JUNK_NEEDLES
    assert cmp.JUNK_NEEDLES is oneshot_digest.JUNK_NEEDLES


def test_default_on_hides_comedy_civic_and_faq(monkeypatch):
    monkeypatch.delenv('ONESHOT_JUNK_NEEDLES_FLOOR', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Gabriel Iglesias extra dates' in titles
    assert 'Ensure each add-on is selected once' in titles
    assert 'Picture day' not in titles
    assert 'RSVP to Lucie picnic' not in titles
    # Store-floor civic stays. Kid-named comedy stays.
    assert 'City Council candidate paperwork' not in titles
    assert 'Take Jack to Gabriel Iglesias' not in titles
    assert all(f['action'] == 'hide' for f in findings)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 2
    assert oneshot_digest._row_is_hidden(
        parsed['events'][0], 'event', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['events'][1], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][2], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['events'][3], 'event', findings) is False
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][0], 'action', findings) is True
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][1], 'action', findings) is False


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = _parsed()
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_cap_keeps_undated_rsvp_ahead_of_watch_rows():
    parsed = {
        'action_items': (
            [{'task': f'Watch item {i}', 'deadline': None} for i in range(8)]
            + [{'task': "RSVP to Lucie's picnic", 'deadline': None}]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed, cap=5)
    tasks = [a['task'] for a in out['action_items']]
    assert "RSVP to Lucie's picnic" in tasks
    undated = [a for a in out['action_items'] if not a.get('deadline')]
    assert len(undated) == 5
    assert tasks[0] == "RSVP to Lucie's picnic" or tasks[0].startswith('Watch')
    # RSVP is in the kept five, not dropped as the 9th undated row.
    assert any('RSVP' in t for t in tasks)


def test_hidden_junk_does_not_eat_todo_cap():
    """Live recap after junk hide must not count Hidden rows.

    Persist still needs the hidden row so it can land in the footer.
    Five real undated to-dos plus one hidden junk → five visible.
    """
    parsed = {
        'action_items': (
            [{'task': 'Ensure each add-on is selected once',
              'deadline': None,
              '_check_hidden': 'frozen junk needle: ensure each add-on'}]
            + [{'task': f'Watch item {i}', 'deadline': None}
               for i in range(4)]
            + [{'task': "RSVP to Lucie's picnic", 'deadline': None}]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed, cap=5)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Ensure each add-on is selected once' in tasks
    visible = [a for a in out['action_items'] if not a.get('_check_hidden')]
    assert len(visible) == 5
    assert "RSVP to Lucie's picnic" in [a['task'] for a in visible]
    hidden = [a for a in out['action_items'] if a.get('_check_hidden')]
    assert len(hidden) == 1


def test_if_interested_register_is_hidden():
    """Jess / Mary / Julie 2026-08-24: leftover camp signup as a to-do."""
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp before Aug 29, 2026 '
                     'if interested...',
             'deadline': '2026-08-29'},
            {'task': 'Register for Beach Soccer Galveston Labor Weekend '
                     'Tournament (September 5–6) if interested',
             'deadline': '2026-09-05'},
            {'task': 'Review NY Rens Basketball program information and '
                     'register if interested for Allen-Stevenson fall program',
             'deadline': None},
            {'task': 'Sign the field-trip form', 'deadline': '2026-08-25'},
        ],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('Shine Saturday Camp' in t for t in titles)
    assert any('Beach Soccer' in t for t in titles)
    assert any('NY Rens' in t for t in titles)
    assert 'Sign the field-trip form' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 3
    assert oneshot_digest._row_is_hidden(
        parsed['action_items'][3], 'action', findings) is False


def test_if_interested_that_names_a_kid_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register Jack for Shine Saturday Camp if interested',
             'deadline': '2026-08-29'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_if_interested_only_in_the_body_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Reply to the soccer coach about fall placement',
             'deadline': '2026-08-28',
             'description': 'Email back if interested in the extra slot.'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_store_floor_if_interested_stays():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp if interested',
             'deadline': '2026-08-29',
             '_from_store': True},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []


def test_littlest_campers_summer_ad_is_hidden():
    """Samantha 2026-08-24: leftover summer-camp marketing as a headline."""
    parsed = {
        'events': [
            {'title': 'Our Littlest Campers Can Shine With Us All Summer '
                      'Long in The...',
             'date': '2026-08-31'},
            {'title': 'Picture day', 'child': 'Jack', 'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.junk_needle_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert any('Littlest Campers' in t for t in titles)
    assert 'Picture day' not in titles
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('hide') == 1


def test_leftover_optional_respects_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Shine Saturday Camp if interested',
             'deadline': '2026-08-29'},
        ],
    }
    assert oneshot_digest.junk_needle_findings(parsed, CHILDREN) == []
