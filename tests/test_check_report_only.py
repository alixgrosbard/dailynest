"""ONESHOT_CHECK_REPORT_ONLY (default OFF) — look but don't touch.

The acting model check is off while 2.0 talks to Grok (Grok grading Grok hid
real kid rows). The harm was the ACTION; the signal was fine. With this flag
on, the same check call runs and its findings are RECORDED — a log line,
`_check_report_only` on parsed, one digest_quality_events row — and can never
hide, hold, relabel, or park anything, because they never enter
`_check_flags`.

Offline — mocked model client, injected emails, no Gmail.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import CANNED_JSON, EMAILS, _mock_client, _mock_db


def _db(email='alixgrosbard@gmail.com'):
    db = _mock_db(user={'id': 'u1', 'email': email, 'display_name': 'Alix'})
    for name in ('get_dismissed_titles', 'get_dismissed_titles',
                 'get_open_action_items', 'get_open_action_items',
                 'get_week_ahead_events', 'get_week_ahead_events',
                 'get_user_digest_history', 'get_user_digest_history'):
        getattr(db, name).return_value = []
    _eid = lambda **kw: 'e-' + (kw.get('title') or '')[:8]
    _aid = lambda **kw: 'a-' + (kw.get('task') or '')[:8]
    db.add_pending_event.side_effect = _eid
    db.add_pending_event.side_effect = _eid
    db.add_action_item.side_effect = _aid
    db.add_action_item.side_effect = _aid
    for name in ('is_action_done', 'is_action_done',
                 'is_action_dismissed', 'is_action_dismissed',
                 'is_event_dismissed', 'is_event_dismissed'):
        getattr(db, name).return_value = False
    db.log_quality_event = MagicMock()
    db.log_quality_event = MagicMock()
    return db


FINDINGS = [
    {'title': 'Picture day', 'reason': 'wrong kid', 'cls': 'wrong_kid'},
    {'title': 'Book fair volunteers', 'reason': 'marketing',
     'cls': 'marketing'},
]


@pytest.fixture
def grok_mode(monkeypatch):
    """Acting check off, the Grok situation. Pin the kid-week editor
    off so these tests stay about report-only, not the default editor."""
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)
    monkeypatch.setenv('ONESHOT_KID_WEEK_EDITOR', '0')


def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_CHECK_REPORT_ONLY', raising=False)
    assert oneshot_digest.check_report_only_enabled() is False
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    assert oneshot_digest.check_report_only_enabled() is True


def test_report_only_records_but_never_hides(grok_mode, monkeypatch):
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    monkeypatch.setattr(
        oneshot_digest, 'run_check', lambda *a, **k: list(FINDINGS))
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=True,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    # Findings recorded, not acted on.
    assert out.get('_check_report_only') == FINDINGS
    assert out.get('_check_flags') == []
    db.mark_event_hidden.assert_not_called()
    db.mark_action_hidden.assert_not_called()
    db.log_quality_event.assert_called_once()
    kw = db.log_quality_event.call_args.kwargs
    assert kw['kind'] == 'check_report_only'
    assert 'wrong_kid' in kw['detail']
    titles = [e.get('title') for e in out.get('events') or []]
    assert any('Picture day' in (t or '') for t in titles)


def test_report_only_off_skips_the_call(grok_mode, monkeypatch):
    monkeypatch.delenv('ONESHOT_CHECK_REPORT_ONLY', raising=False)
    called = {'n': 0}

    def _boom(*a, **k):
        called['n'] += 1
        return list(FINDINGS)

    monkeypatch.setattr(oneshot_digest, 'run_check', _boom)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert called['n'] == 0
    assert '_check_report_only' not in out
    db.log_quality_event.assert_not_called()


def test_report_only_check_failure_is_nonfatal(grok_mode, monkeypatch):
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')

    def _raise(*a, **k):
        raise RuntimeError('checker down')

    monkeypatch.setattr(oneshot_digest, 'run_check', _raise)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert (out.get('events') or []) != []


def test_acting_check_still_wins_when_enabled(monkeypatch):
    """With a real (non-Grok) checker the acting path is unchanged —
    report-only never runs alongside it."""
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: True)
    monkeypatch.setattr(
        oneshot_digest, 'run_check', lambda *a, **k: list(FINDINGS))
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert out.get('_check_flags') == FINDINGS
    assert '_check_report_only' not in out
    db.log_quality_event.assert_not_called()


def test_no_findings_logs_nothing(grok_mode, monkeypatch):
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    monkeypatch.setattr(oneshot_digest, 'run_check', lambda *a, **k: [])
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert out.get('_check_report_only') == []
    db.log_quality_event.assert_not_called()
