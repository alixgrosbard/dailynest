"""May-1 sweep failure alert (2026-08-23, unflagged).

A failed May-1 sweep used to look exactly like success: the background
thread printed into the gunicorn log and died, and the family's daily
letters quietly went out without their spring registrations. Now every
failure is loud — one founder email (with a working retry link) plus one
digest_quality_events row of kind 'deep_scan_failed'.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    import notifications
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda subject, body, recipient=None: sent.append(
            {'subject': subject, 'body': body}))
    return sent


def _db_that_blows_up():
    db = MagicMock()
    db.get_user.side_effect = RuntimeError('gmail auth exploded')
    db.log_quality_event = MagicMock()
    return db


def test_deep_scan_failure_alerts_and_logs_event(alerts):
    db = _db_that_blows_up()
    out = oneshot_digest.run_oneshot_deep_scan(db, 'u1', force=True)
    assert 'error' in out
    assert len(alerts) == 1
    assert 'May-1 mail sweep failed' in alerts[0]['subject']
    assert 'u1' in alerts[0]['subject']  # falls back to user_id, never blank
    assert 'registered for in the spring' in alerts[0]['body']
    assert 'Review the work record for the next safe action' in alerts[0]['body']
    assert 'https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4' in alerts[0]['body']
    db.log_quality_event.assert_called_once()
    kw = db.log_quality_event.call_args.kwargs
    assert kw['kind'] == 'deep_scan_failed'
    assert kw['severity'] == 'error'
    assert 'gmail auth exploded' in kw['detail']


def test_alert_failure_never_raises(monkeypatch):
    import notifications

    def _boom(*a, **k):
        raise RuntimeError('resend down')

    monkeypatch.setattr(notifications, 'send_alert_email', _boom)
    db = _db_that_blows_up()
    out = oneshot_digest.run_oneshot_deep_scan(db, 'u1', force=True)
    assert 'error' in out  # still returns, never raises


def test_missing_user_is_not_an_alert(alerts):
    db = MagicMock()
    db.get_user.return_value = None
    db.log_quality_event = MagicMock()
    out = oneshot_digest.run_oneshot_deep_scan(db, 'u1', force=True)
    assert 'error' in out
    assert alerts == []  # a deleted account is not an ops failure
    db.log_quality_event.assert_not_called()


def test_already_claimed_is_not_an_alert(alerts):
    db = MagicMock()
    db.get_user.return_value = {'id': 'u1', 'email': 'x@y.com'}
    db.claim_code_test_send.return_value = False  # someone already ran it
    db.log_quality_event = MagicMock()
    out = oneshot_digest.run_oneshot_deep_scan(db, 'u1')
    assert out.get('skipped')
    assert alerts == []
    db.log_quality_event.assert_not_called()
