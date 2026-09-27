import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_outage_pager as pager
import oneshot_digest


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.delenv('CURSOR_API_KEY', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_URL', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_KEY', raising=False)


def test_failed_founder_enqueue_leaves_action_retryable(monkeypatch):
    attempts = []

    def flaky(*args, **kwargs):
        attempts.append((args, kwargs))
        if len(attempts) == 1:
            raise RuntimeError('outbox unavailable')
        return {'status': 'submitted', 'durable': True,
                'provider_message_id': 'founder-1'}

    monkeypatch.setattr('notifications.send_alert_email', flaky)
    subject = 'DailyNest: 2.0 digest failed closed for retry@example.com'
    body = 'Source bind uniqueness raised'

    assert oneshot_digest.maybe_alert_failclosed(subject, body) is False
    day = pager._today_et(datetime.now(timezone.utc))
    state = pager._load_state(pager.state_path(), day)
    row = state['sigs']['source_bind']
    assert row['alerted'] == 0
    assert row['pending_alert'] is True

    assert oneshot_digest.maybe_alert_failclosed(subject, body) is True
    state = pager._load_state(pager.state_path(), day)
    row = state['sigs']['source_bind']
    assert row['alerted'] == 1
    assert row['pending_alert'] is False
    assert len(attempts) == 2


def test_failed_agent_alert_does_not_launch_again(monkeypatch):
    starts = []
    attempts = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *args, **kwargs: starts.append(1) or {
            'url': 'https://cursor.com/agents/bc-retry',
            'agent_id': 'bc-retry', 'run_id': 'run-1'})
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *args, **kwargs: {
            'missing': False, 'agent_id': 'bc-retry',
            'url': 'https://cursor.com/agents/bc-retry',
            'run_id': 'run-1', 'run_status': 'RUNNING'})

    def flaky(*args, **kwargs):
        attempts.append((args, kwargs))
        if len(attempts) == 1:
            raise RuntimeError('outbox unavailable')
        return {'status': 'submitted', 'durable': True,
                'provider_message_id': 'founder-2'}

    monkeypatch.setattr('notifications.send_alert_email', flaky)
    first = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for a@example.com',
        'Source bind uniqueness raised')
    second = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for b@example.com',
        'Source bind uniqueness raised')
    assert first is False
    assert second is True
    assert len(starts) == 1
    assert len(attempts) == 2


def test_watchdog_retries_unclaimed_first_alert(monkeypatch):
    attempts = []

    def flaky(*args, **kwargs):
        attempts.append((args, kwargs))
        if len(attempts) == 1:
            raise RuntimeError('outbox unavailable')
        return {'status': 'submitted', 'durable': True,
                'provider_message_id': 'founder-watchdog'}

    monkeypatch.setattr('notifications.send_alert_email', flaky)
    subject = 'DailyNest: 2.0 digest failed closed for watchdog@example.com'
    assert oneshot_digest.maybe_alert_failclosed(
        subject, 'Writer returned empty JSON') is False
    out = pager.sweep_active_incidents()
    assert out['emails'] == 1
    day = pager._today_et(datetime.now(timezone.utc))
    row = pager._load_state(pager.state_path(), day)['sigs']['schema']
    assert row['pending_alert'] is False
    assert row['alerted'] == 1
    assert len(attempts) == 2


def test_stuck_alert_uses_one_outbox_row_across_note_and_sweep(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: None)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {'missing': True, 'agent_id': a[0] if a else ''})
    sent = []

    def founder_send(*args, **kwargs):
        sent.append((args, kwargs))
        return {'status': 'submitted', 'durable': True,
                'provider_message_id': 'stuck-receipt'}

    monkeypatch.setattr('notifications.send_alert_email', founder_send)
    from datetime import datetime, timedelta, timezone
    base = datetime(2026, 9, 18, 14, 0, tzinfo=timezone.utc)
    first = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for a@example.com',
        'Source bind uniqueness raised', now=base)
    assert pager.acknowledge_alert(first)
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for b@example.com',
        'Source bind uniqueness raised', now=base + timedelta(minutes=1))
    assert pager.acknowledge_alert(second)
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for c@example.com',
        'Source bind uniqueness raised', now=base + timedelta(minutes=10))
    assert third['copy'] == 'stuck'
    first_sweep = pager.sweep_active_incidents(
        now=base + timedelta(minutes=10))
    second_sweep = pager.sweep_active_incidents(
        now=base + timedelta(minutes=11))
    assert first_sweep['emails'] == 1
    assert second_sweep['emails'] == 0
    assert len(sent) == 1
    assert sent[0][1]['kind'] == 'outage'
