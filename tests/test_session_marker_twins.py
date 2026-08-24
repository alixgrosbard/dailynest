"""ONESHOT_SESSION_TWIN_FOLD (unset = ON) — one camp day, one row.

Heather's live letter (2026-08-24) showed the same Friday twice:
"Future Stars Southampton: Session 13 ends" and "Session 13 / Basketball
Camp (Charles) & Multi Sports Camp (Luca) ends", both Aug 28. The
wording-twin fold missed them: one row was labeled Family, the other
with kids, and the titles share only "Session 13 ends". The identity is
the marker itself — same session/week number, same start-or-end
polarity, same day. The most informative row survives; the twin routes
to the Hidden footer, one tap back.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

ORG_ROW = 'Future Stars Southampton: Session 13 ends'
RICH_ROW = ('Session 13 / Basketball Camp (Charles) & Multi Sports Camp '
            '(Luca) ends')


def _parsed():
    return {
        'events': [
            {'title': ORG_ROW, 'child': 'Family', 'date': '2026-08-28',
             'description': ''},
            {'title': RICH_ROW, 'child': 'Charles', 'date': '2026-08-28',
             'description': 'Last day of Basketball Camp (Charles) and '
                            'Multi Sports Camp (Luca)'},
        ],
        'action_items': [],
    }


def test_heathers_pair_folds_to_the_richer_row(monkeypatch):
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.session_marker_twin_findings(parsed)
    assert len(findings) == 1
    f = findings[0]
    assert f['title'] == ORG_ROW
    assert f['action'] == 'fold'
    assert f['keep'] == RICH_ROW
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('fold') == 1
    assert oneshot_digest._row_marked_hidden(parsed['events'][0])
    assert not oneshot_digest._row_marked_hidden(parsed['events'][1])


def test_different_days_or_numbers_do_not_fold(monkeypatch):
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = {
        'events': [
            {'title': 'Session 13 ends', 'child': '', 'date': '2026-08-28'},
            {'title': 'Session 14 ends', 'child': '', 'date': '2026-08-28'},
            {'title': 'Week 13 camp ends', 'child': '', 'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.session_marker_twin_findings(parsed) == []


def test_start_and_end_of_the_same_session_both_stay(monkeypatch):
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = {
        'events': [
            {'title': 'Session 13 starts', 'child': '', 'date': '2026-08-24'},
            {'title': 'Session 13 ends', 'child': '', 'date': '2026-08-24'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.session_marker_twin_findings(parsed) == []


def test_disjoint_named_kids_both_stay(monkeypatch):
    """Two kids in two different programs that share session numbering
    are two real rows (Carter-vs-Quinn rule)."""
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = {
        'events': [
            {'title': 'Session 5 ends, Basketball', 'child': 'Carter',
             'date': '2026-08-28', 'description': 'x'},
            {'title': 'Session 5 ends, Art Camp', 'child': 'Quinn',
             'date': '2026-08-28'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.session_marker_twin_findings(parsed) == []


def test_no_confident_polarity_means_no_fold(monkeypatch):
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = {
        'events': [
            {'title': 'Session 13 photos posted', 'child': '',
             'date': '2026-08-28'},
            {'title': 'Session 13 highlights', 'child': '',
             'date': '2026-08-28'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.session_marker_twin_findings(parsed) == []


def test_store_floor_row_is_never_the_folded_twin(monkeypatch):
    monkeypatch.delenv('ONESHOT_SESSION_TWIN_FOLD', raising=False)
    parsed = _parsed()
    parsed['events'][0]['_from_store'] = True
    findings = oneshot_digest.session_marker_twin_findings(parsed)
    # The store row becomes the survivor; the model twin folds.
    assert len(findings) == 1
    assert findings[0]['title'] == RICH_ROW
    assert findings[0]['keep'] == ORG_ROW


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_SESSION_TWIN_FOLD', '0')
    assert oneshot_digest.session_marker_twin_findings(_parsed()) == []
