"""ONESHOT_FIRST_LETTER_MAY1 (default OFF) — the first 2.0 letter builds on
the May 1 gather.

Founder 2026-08-23: "Change the first 2.0 letter so it uses the May 1
gather, then send." With the flag ON, a family's first live 2.0 morning
runs the May 1 / 120-day sweep SYNCHRONOUSLY (persisting registrations into
the store) BEFORE the brief, so conserve/seed put the spring registrations
into that first letter. Every later morning is an instant no-op via the
sweep's exactly-once claim. OFF keeps today's background spawn.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
import oneshot_digest


PARSED = {'summary': 'ok', 'events': [], 'action_items': [],
          '_email_count': 3}


@pytest.fixture
def live_path(monkeypatch):
    """Stub everything around the may1 decision so only ordering is real."""
    calls = []
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: object())
    monkeypatch.setattr(
        main, '_build_gmail_client_from_creds', lambda creds: MagicMock())
    monkeypatch.setattr(main, '_finalize_digest_job', lambda *a, **k: None)

    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_deep_scan',
        lambda db, uid, persist=True, **k: calls.append('sync_sweep')
        or {'events': []})
    monkeypatch.setattr(
        oneshot_digest, 'maybe_spawn_cutover_deep_scan',
        lambda uid, em: calls.append('spawn') or True)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *a, **k: calls.append('brief') or dict(PARSED))

    class _Sender:
        def __init__(self, *a, **k):
            pass

        def generate_and_send(self, recipients, parsed, n):
            calls.append('send')
            return True

    monkeypatch.setattr(main, 'DigestSender', _Sender)
    import oneshot_format
    monkeypatch.setattr(oneshot_format, 'stamp_live_format', lambda s: None)
    import lifecycle
    monkeypatch.setattr(
        lifecycle, 'note_founder_checkin_digest', lambda *a, **k: None)
    return calls


def _run(graded=None):
    db = MagicMock()
    user = {'id': 'u1', 'email': 'x@y.com'}
    return main._run_oneshot_live_digest(
        db, user, 'u1', 'x@y.com', 'job1', ['x@y.com'],
        {'web_server': {}}, graded=graded)


def test_flag_on_runs_sweep_synchronously_before_brief(live_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    out = _run()
    assert out is not None
    assert 'sync_sweep' in live_path
    assert 'spawn' not in live_path
    assert live_path.index('sync_sweep') < live_path.index('brief')
    assert 'send' in live_path


def test_flag_off_keeps_background_spawn(live_path, monkeypatch):
    monkeypatch.delenv('ONESHOT_FIRST_LETTER_MAY1', raising=False)
    out = _run()
    assert out is not None
    assert 'spawn' in live_path
    assert 'sync_sweep' not in live_path


def test_graded_new_user_letter_never_waits(live_path, monkeypatch):
    """The new-user first letter is already built and scored — blocking it
    for a store sweep buys nothing. Background spawn even with the flag on."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    graded = dict(PARSED)
    out = _run(graded=graded)
    assert out is not None
    assert 'spawn' in live_path
    assert 'sync_sweep' not in live_path


def test_sweep_crash_never_blocks_the_letter(live_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')

    def _boom(*a, **k):
        raise RuntimeError('sweep exploded')

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_deep_scan', _boom)
    out = _run()
    assert out is not None
    assert 'send' in live_path


def test_flag_default_off():
    os.environ.pop('ONESHOT_FIRST_LETTER_MAY1', None)
    assert oneshot_digest.first_letter_may1_enabled() is False
