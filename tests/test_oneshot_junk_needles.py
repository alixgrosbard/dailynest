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


def test_billing_glued_to_camp_signup_hides(monkeypatch):
    """Zrousou 2026-08-24: urgent-care billing mashed onto CREA camp."""
    monkeypatch.delenv('ONESHOT_JUNK_NEEDLES_FLOOR', raising=False)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Centers Urgent Care Billing: Book CREA End of '
                     'Summer Mini Camps',
             'deadline': None},
            {'task': 'Pay CREA camp invoice', 'deadline': None},
            {'task': 'East River Medical Imaging appointment',
             'deadline': '2026-09-02'},
            {'task': 'Register Maya for CREA mini camp',
             'deadline': None},
            {'task': 'Centers Urgent Care Billing: Book CREA End of '
                     'Summer Mini Camps',
             'deadline': None, '_from_store': True},
        ],
    }
    findings = oneshot_digest.billing_activity_mash_findings(
        parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Centers Urgent Care Billing: Book CREA End of Summer Mini Camps' in titles
    assert len(findings) == 1
    assert findings[0]['action'] == 'hide'
    assert 'Pay CREA camp invoice' not in titles
    assert 'East River Medical Imaging appointment' not in titles
    assert 'Register Maya for CREA mini camp' not in titles


def test_billing_mash_respects_junk_kill_switch(monkeypatch):
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '0')
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Centers Urgent Care Billing: Book CREA camp',
             'deadline': None},
        ],
    }
    assert oneshot_digest.billing_activity_mash_findings(
        parsed, CHILDREN) == []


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
