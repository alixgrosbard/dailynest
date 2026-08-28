"""ONESHOT_KID_WEEK_EDITOR — AI edits the letter; Alix does not tap.

While Grok writes, a second pass:
  - blanks a wrong kid pill, drops a made-up date, folds a duplicate
  - hides parent-life junk that does NOT name a registered kid and does
    NOT look like school/camp/class/team/form/childcare
Never hides a row that names a registered kid (that's how Grok-grades-Grok
deleted real items). Unset + Grok writing = ON. Set 0 to kill.

Offline — mocked model client, injected emails, no Gmail.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import EMAILS, _mock_client, _mock_db


KIDS = [
    {'name': 'Jack', 'grade': '1st', 'school': 'PS 87'},
    {'name': 'Lucie', 'grade': 'Pre-K', 'school': 'PS 87'},
]

PICTURE = 'Picture day — wear uniform'
AMEX = 'Amex: unusual charge on your card'
NANNY = 'Nanny coverage Thursday'


def _db():
    db = _mock_db(user={'id': 'u1', 'email': 'alixgrosbard@gmail.com',
                        'display_name': 'Alix'},
                  children=KIDS)
    for name in ('get_dismissed_titles', 'get_open_action_items',
                 'get_week_ahead_events', 'get_user_digest_history'):
        getattr(db, name).return_value = []
    db.add_pending_event.side_effect = (
        lambda **kw: 'e-' + (kw.get('title') or '')[:8])
    db.add_action_item.side_effect = (
        lambda **kw: 'a-' + (kw.get('task') or '')[:8])
    for name in ('is_action_done', 'is_action_dismissed',
                 'is_event_dismissed'):
        getattr(db, name).return_value = False
    db.log_quality_event = MagicMock()
    return db


EDITOR_CANNED = json.dumps({
    'summary': 'Picture day Friday. A card alert also arrived.',
    'events': [
        {'title': PICTURE, 'date': '2026-08-21', 'time': '',
         'child': 'Jack', 'location': 'PS 87',
         'source_subject': 'Picture Day'},
        {'title': AMEX, 'date': None, 'time': '',
         'child': '', 'location': '',
         'source_subject': 'Amex fraud alert'},
        {'title': NANNY, 'date': '2026-08-27', 'time': '',
         'child': '', 'location': '',
         'source_subject': 'Nanny'},
    ],
    'action_items': [],
})


@pytest.fixture
def grok_writing(monkeypatch):
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '1')
    monkeypatch.delenv('ONESHOT_CHECK_SAFE_ACT', raising=False)
    monkeypatch.delenv('ONESHOT_CHECK_REPORT_ONLY', raising=False)
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK', raising=False)


def test_scope_three_states(monkeypatch):
    monkeypatch.delenv('ONESHOT_KID_WEEK_EDITOR', raising=False)
    assert oneshot_digest.kid_week_editor_scope() == 'auto'
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '0')
    assert oneshot_digest.kid_week_editor_scope() == 'off'
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '1')
    assert oneshot_digest.kid_week_editor_scope() == 'on'


def test_default_on_when_grok_writes(monkeypatch):
    monkeypatch.delenv('ONESHOT_KID_WEEK_EDITOR', raising=False)
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    assert oneshot_digest.kid_week_editor_enabled() is True
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '0')
    assert oneshot_digest.kid_week_editor_enabled() is False


def test_auto_off_when_claude_writes(monkeypatch):
    monkeypatch.delenv('ONESHOT_KID_WEEK_EDITOR', raising=False)
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: True)
    assert oneshot_digest.kid_week_editor_enabled() is False


def test_kill_switch_off_even_when_grok_writes(monkeypatch):
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '0')
    assert oneshot_digest.kid_week_editor_enabled() is False


def test_hides_card_alert_keeps_named_kid_camp():
    parsed = {
        'events': [
            {'title': 'Jack camp off Thursday', 'child': 'Jack',
             'date': '2026-08-27'},
            {'title': AMEX, 'child': '', 'date': None},
            {'title': NANNY, 'child': '', 'date': '2026-08-27'},
        ],
        'action_items': [],
    }
    flags = [
        {'title': 'Jack camp off Thursday', 'cls': 'marketing',
         'action': 'hide', 'kind': 'event', 'idx': 0},
        {'title': AMEX, 'cls': 'parent_admin',
         'action': 'hide', 'kind': 'event', 'idx': 1},
        {'title': NANNY, 'cls': 'adult',
         'action': 'hide', 'kind': 'event', 'idx': 2},
        {'title': 'Jack camp off Thursday', 'cls': 'wrong_kid',
         'action': 'relabel', 'kind': 'event', 'idx': 0},
    ]
    out = oneshot_digest.editor_act_flags(flags, parsed, KIDS)
    actions = {(f.get('title'), f.get('action')) for f in out}
    assert (AMEX, 'hide') in actions
    assert ('Jack camp off Thursday', 'hide') not in actions
    assert (NANNY, 'hide') not in actions
    assert ('Jack camp off Thursday', 'relabel') in actions


def test_refuses_hide_when_row_only_has_kid_in_child_field():
    parsed = {
        'events': [
            {'title': 'Picture day — wear uniform', 'child': 'Jack',
             'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    flags = [{
        'title': 'Picture day — wear uniform', 'cls': 'marketing',
        'action': 'hide', 'kind': 'event', 'idx': 0,
    }]
    out = oneshot_digest.editor_act_flags(flags, parsed, KIDS)
    assert all(f.get('action') != 'hide' for f in out)


def _run(db, monkeypatch, findings, canned=EDITOR_CANNED):
    monkeypatch.setattr(
        oneshot_digest, 'run_check', lambda *a, **k: list(findings))
    client = _mock_client(canned)
    return oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=True,
        check=True, as_of='2026-08-14')


def test_editor_hides_amex_sends_letter(grok_writing, monkeypatch):
    # Match by title, not idx — the brief may reorder undated rows.
    findings = [{
        'title': AMEX,
        'reason': 'parent card alert',
        'cls': 'parent_admin', 'action': 'hide', 'kind': 'event',
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    assert 'error' not in out
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    assert AMEX not in titles
    db.mark_event_hidden.assert_called()
    assert 'check_kid_week_editor' in str(db.log_quality_event.call_args_list)


def test_editor_does_not_hide_named_kid_row(grok_writing, monkeypatch):
    findings = [{
        'title': PICTURE,
        'reason': 'looks like an ad',
        'cls': 'marketing', 'action': 'hide', 'kind': 'event',
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    assert 'error' not in out
    titles = [e.get('title') for e in out['events']]
    assert PICTURE in titles
    db.mark_event_hidden.assert_not_called()


def test_editor_does_not_hide_nanny_coverage(grok_writing, monkeypatch):
    findings = [{
        'title': NANNY,
        'reason': 'adult staffing',
        'cls': 'adult', 'action': 'hide', 'kind': 'event',
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    assert 'error' not in out
    titles = [e.get('title') for e in out['events']]
    assert NANNY in titles
    db.mark_event_hidden.assert_not_called()


def test_report_only_wins_over_editor(grok_writing, monkeypatch):
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    findings = [{
        'title': AMEX,
        'reason': 'parent card alert',
        'cls': 'parent_admin', 'action': 'hide', 'kind': 'event',
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    titles = [e.get('title') for e in out['events']]
    assert AMEX in titles
    db.mark_event_hidden.assert_not_called()
    assert 'check_report_only' in str(db.log_quality_event.call_args_list)
