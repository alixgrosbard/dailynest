"""The signup and admin initial scan use the 2.0 writer without sending."""

from unittest.mock import MagicMock

import pytest

import job_liveness
import main
import oneshot_digest


def _db():
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'parent@example.com',
        'timezone': 'America/New_York',
    }
    db.create_digest_job.return_value = 'job-1'
    return db


def test_default_initial_scan_persists_may1_with_2_0(monkeypatch):
    db = _db()
    calls = []
    running = []
    done = []

    def run_2_0(*args, **kwargs):
        calls.append((args, kwargs))
        return {
            '_email_count': 17,
            'events': [{'title': 'Picture day'}],
            'action_items': [{'task': 'Return form'}, {'task': 'Pack lunch'}],
        }

    monkeypatch.setattr(main, 'Database', lambda: db)
    monkeypatch.setattr(main, 'load_config', lambda: {
        'web_server': {'base_url': 'https://example.test'}})
    monkeypatch.setattr(oneshot_digest, 'lookback_days_to_may1', lambda: 138)
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', run_2_0)
    monkeypatch.setattr(job_liveness, 'mark_running',
                        lambda job, user: running.append((job, user)))
    monkeypatch.setattr(job_liveness, 'mark_done', lambda job: done.append(job))

    counts = main.run_initial_scan_for_user('u1')

    assert counts == {
        'emails_scanned': 17,
        'events_persisted': 1,
        'action_items_persisted': 2,
        'days_back': 138,
    }
    assert calls[0][0] == (db, 'u1')
    assert calls[0][1] == {
        'days': 138,
        'persist': True,
        'base_url': 'https://example.test',
        'caller_prefix': 'oneshot_initial_scan',
        'first_double_check': False,
        'may1_first': True,
    }
    db.complete_digest_job.assert_called_once_with('job-1', status='success')
    assert running == [('job-1', 'u1')]
    assert done == ['job-1']


def test_requested_window_rounds_up_and_does_not_claim_may1(monkeypatch):
    db = _db()
    kwargs = {}

    def run_2_0(*_args, **given):
        kwargs.update(given)
        return {'_email_count': 0, 'events': [], 'action_items': []}

    monkeypatch.setattr(main, 'Database', lambda: db)
    monkeypatch.setattr(main, 'load_config', lambda: {})
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', run_2_0)

    counts = main.run_initial_scan_for_user('u1', hours_back=25,
                                            job_id='existing-job')

    assert kwargs['days'] == 2
    assert kwargs['may1_first'] is False
    assert counts['days_back'] == 2
    db.create_digest_job.assert_not_called()


def test_2_0_error_fails_job_and_unregisters_liveness(monkeypatch):
    db = _db()
    done = []
    monkeypatch.setattr(main, 'Database', lambda: db)
    monkeypatch.setattr(main, 'load_config', lambda: {})
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *_args, **_kwargs: {'error': 'writer failed'})
    monkeypatch.setattr(job_liveness, 'mark_done', lambda job: done.append(job))

    with pytest.raises(RuntimeError, match='writer failed'):
        main.run_initial_scan_for_user('u1')

    db.complete_digest_job.assert_called_once_with(
        'job-1', status='failed', error='RuntimeError: writer failed')
    assert done == ['job-1']
