"""ONESHOT_CHECK_SAFE_ACT (unset = ON) — Grok's checker may FIX, never HIDE.

While Grok writes the letter, run the checker anyway. Allowed changes:
  - wrong_kid  → blank the pill (row stays)
  - date_suspect → drop the date (row stays)
  - duplicate  → extra copy to Hidden (survivor stays)
Never allowed: hide a row as junk. That is how Grok grading Grok deleted
real kid items. Hide/hold findings are recorded only.

Offline — mocked model client, injected emails, no Gmail.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CANNED_JSON, EMAILS, _mock_client, _mock_db


PICTURE = 'Picture day — wear uniform'


def _db(email='alixgrosbard@gmail.com'):
    db = _mock_db(user={'id': 'u1', 'email': email, 'display_name': 'Alix'})
    db.add_action_item.side_effect = lambda **kw: 'a-' + kw['task'][:8]
    db.add_pending_event.side_effect = lambda **kw: 'e-' + kw['title'][:8]
    db.is_action_done.return_value = False
    db.is_action_dismissed.return_value = False
    db.is_event_dismissed.return_value = False
    db.log_quality_event = MagicMock()
    return db


@pytest.fixture
def grok_mode(monkeypatch):
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    # These tests pin the SAFE-ACT path. The referee (a second-vendor
    # checker that may hide) is switched off so a dev box with a spare
    # API key cannot flip the assertions.
    monkeypatch.setenv('ONESHOT_REFEREE_CHECK', '0')


def test_flag_default_on(monkeypatch):
    monkeypatch.delenv('ONESHOT_CHECK_SAFE_ACT', raising=False)
    assert oneshot_digest.check_safe_act_enabled() is True
    monkeypatch.setenv('ONESHOT_CHECK_SAFE_ACT', '0')
    assert oneshot_digest.check_safe_act_enabled() is False


def test_grok_safe_flags_keeps_fixes_drops_hides():
    flags = [
        {'title': PICTURE, 'cls': 'wrong_kid', 'reason': 'wrong kid'},
        {'title': 'Book fair', 'cls': 'marketing', 'reason': 'ad'},
        {'title': 'Game', 'cls': 'date_suspect', 'reason': 'made-up date'},
        {'title': 'Twin', 'cls': 'duplicate', 'reason': 'dup',
         'keep': 'Survivor'},
        {'title': 'Vibe', 'cls': 'systemic', 'reason': 'off'},
        {'title': 'Legacy hide', 'reason': 'parent would object'},
    ]
    out = oneshot_digest.grok_safe_flags(flags)
    actions = {f['title']: f['action'] for f in out}
    assert actions[PICTURE] == 'relabel'
    assert actions['Game'] == 'undate'
    assert actions['Twin'] == 'fold'
    assert 'Book fair' not in actions
    assert 'Vibe' not in actions
    assert 'Legacy hide' not in actions


def _run(db, monkeypatch, findings, persist=True):
    monkeypatch.setenv('ONESHOT_CHECK_SAFE_ACT', '1')
    monkeypatch.setattr(
        oneshot_digest, 'run_check', lambda *a, **k: list(findings))
    client = _mock_client(CANNED_JSON)
    return oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=persist,
        check=True, as_of='2026-08-14')


def test_wrong_kid_blanks_pill_keeps_row(grok_mode, monkeypatch):
    findings = [{
        'title': PICTURE, 'reason': 'Lily is 7th grade',
        'cls': 'wrong_kid', 'action': 'relabel', 'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    assert 'error' not in out
    picture = next(e for e in out['events'] if e['title'] == PICTURE)
    assert picture['child'] == ''
    assert picture.get('_check_relabelled')
    db.mark_event_hidden.assert_not_called()
    db.log_quality_event.assert_called()
    assert 'check_safe_act' in str(db.log_quality_event.call_args_list)


def test_marketing_does_not_hide_the_row(grok_mode, monkeypatch):
    findings = [{
        'title': PICTURE, 'reason': 'looks like an ad',
        'cls': 'marketing', 'action': 'hide', 'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    assert 'error' not in out
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    db.mark_event_hidden.assert_not_called()
    # Still recorded so we can see the worry.
    assert out.get('_check_report_only') == findings


def test_suspect_date_drops_date_keeps_row(grok_mode, monkeypatch):
    findings = [{
        'title': PICTURE, 'reason': 'date not in the email',
        'cls': 'date_suspect', 'action': 'undate', 'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    picture = next(e for e in out['events'] if e['title'] == PICTURE)
    assert picture.get('date') in (None, '')
    assert picture.get('_check_undated')
    db.mark_event_hidden.assert_not_called()


def test_duplicate_hides_twin_keeps_survivor(grok_mode, monkeypatch):
    findings = [{
        'title': 'Soccer practice (moved)', 'reason': 'same event twice',
        'cls': 'duplicate', 'action': 'fold', 'kind': 'event', 'idx': 1,
        'keep': PICTURE,
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    # Twin routed to Hidden (mark_event_hidden), not deleted from the world.
    assert db.mark_event_hidden.called
    hidden_titles = [t for (_k, _id, t) in out.get('_hidden_by_check') or []]
    assert 'Soccer practice (moved)' in hidden_titles


def test_safe_act_off_does_not_call_check(grok_mode, monkeypatch):
    monkeypatch.setenv('ONESHOT_CHECK_SAFE_ACT', '0')
    monkeypatch.delenv('ONESHOT_CHECK_REPORT_ONLY', raising=False)
    called = {'n': 0}

    def _boom(*a, **k):
        called['n'] += 1
        return []

    monkeypatch.setattr(oneshot_digest, 'run_check', _boom)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert called['n'] == 0


def test_report_only_wins_over_safe_act(grok_mode, monkeypatch):
    """An explicitly set ONESHOT_CHECK_REPORT_ONLY=1 is the founder's brake:
    look, record, touch nothing. Safe-act is merely the default (unset =
    ON), so when both are on the brake wins — otherwise the report-only
    flag's own contract ('can never hide, hold, relabel, or park anything')
    is a lie exactly when someone reaches for it to stop a misbehaving
    fixer."""
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    findings = [{
        'title': PICTURE, 'reason': 'wrong',
        'cls': 'wrong_kid', 'action': 'relabel', 'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out = _run(db, monkeypatch, findings)
    picture = next(e for e in out['events'] if e['title'] == PICTURE)
    assert picture['child'] == 'Jack'   # recorded, not acted
    assert out.get('_check_flags') == []
    assert out.get('_check_report_only') == findings
    assert 'check_report_only' in str(db.log_quality_event.call_args_list)
