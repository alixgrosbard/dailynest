"""ONBOARDING_BACKFILL_ONESHOT — codebase-cleanup plan item 2.5.

run_initial_scan_for_user (the signup-time / camp-season backfill that
populates pending_events/action_items so a new customer's first digest and
dashboard aren't empty) builds a 1.0 SmartScanner + ClaudeParser directly.
This flag (default OFF) swaps that for the 2.0 engine
(oneshot_digest.run_oneshot_deep_scan) instead, fails open to the 1.0 path
on any error, and is shared by every caller of run_initial_scan_for_user —
including camp_lookback._default_scan_runner, which delegates to the exact
same function — with no separate flag of its own.

Pins:
  1. OFF: byte-identical to before this change — oneshot_digest.
     run_oneshot_deep_scan is never called, the 1.0 SmartScanner path runs.
  2. ON + a successful 2.0 deep-scan result: the 1.0 SmartScanner is never
     built, and the returned counts are adapted from the 2.0 result.
  3. ON + a failing 2.0 deep-scan result ({'error': ...}): falls back to
     the 1.0 path, so a signup still gets scanned.
  4. ON + the 2.0 call raising: same fallback (defensive; the real
     function promises never to raise, but the wrapper does not trust
     that blindly).
  5. The 2.0 call is made with force=True and never touches
     oneshot_digest.user_on_live_path / oneshot_cutover.cutover_live_for —
     the daily-digest fleet A/B cutover gate must never be perturbed by
     an onboarding-time backfill.
  6. camp_lookback._default_scan_runner inherits ON/OFF through the same
     shared function, with no flag of its own.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import main as main_mod
import oneshot_digest
import camp_lookback


def _fake_db(job_status_capture=None):
    fake_db = MagicMock()
    fake_db.get_user.return_value = {
        'id': 'u1', 'email': 'parent@example.com',
        'timezone': 'America/New_York',
    }
    fake_db.create_digest_job.return_value = 'job1'
    if job_status_capture is not None:
        def _complete(job_id, status=None, error=None):
            job_status_capture.append({'job_id': job_id, 'status': status,
                                       'error': error})
        fake_db.complete_digest_job.side_effect = _complete
    return fake_db


class _BareGmailClient:  # main uses GmailClient.__new__ + attr assignment
    pass


class _RaisingScanner:
    """Stands in for SmartScanner when the test asserts 1.0 must never
    run — raising on construction proves the 1.0 branch was skipped."""
    def __init__(self, **kwargs):
        raise AssertionError(
            "1.0 SmartScanner must not be built on the ON+success path")


class _FakeScanner1_0:
    """A working 1.0 stand-in, for the fallback tests — returns no
    emails so the existing early-return path ends the run cleanly."""
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def scan(self, hours_back=24, prefer_newest=False):
        return []


def _common_patches(fake_db, scanner_cls):
    return [
        patch.object(main_mod, 'Database', return_value=fake_db),
        patch.object(main_mod, 'load_config', return_value={}),
        patch.object(main_mod, 'SmartScanner', scanner_cls),
        patch.object(main_mod, 'GmailClient', _BareGmailClient),
        patch('auth.get_user_credentials', return_value=MagicMock()),
        patch('googleapiclient.discovery.build', return_value=MagicMock()),
        # The 1.0 fallback path builds a real google_auth_httplib2.
        # AuthorizedHttp with the mocked creds above; that class is a real
        # (lightweight) installed package here, not one of conftest's
        # stubbed google.* modules, and its own internals reach into the
        # globally-shared google.auth.transport.requests mock module in a
        # way that is not safe to depend on across tests. Stub it directly
        # so the 1.0 fallback tests never touch real google auth glue.
        patch('google_auth_httplib2.AuthorizedHttp', return_value=MagicMock()),
    ]


def _apply(patches):
    for p in patches:
        p.start()
    return patches


def _stop(patches):
    for p in patches:
        p.stop()


# --------------------------------------------------------------------------
# 1. OFF is byte-identical: oneshot never called, 1.0 path runs.
# --------------------------------------------------------------------------

def test_flag_off_never_calls_oneshot_deep_scan(monkeypatch):
    monkeypatch.delenv('ONBOARDING_BACKFILL_ONESHOT', raising=False)
    fake_db = _fake_db()

    def _boom(*a, **k):
        raise AssertionError("run_oneshot_deep_scan must not be called "
                              "when the flag is off")

    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_boom))
    _apply(patches)
    try:
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)

    assert counts['emails_scanned'] == 0


# --------------------------------------------------------------------------
# 2. ON + success: 1.0 SmartScanner never built; counts adapted from 2.0.
# --------------------------------------------------------------------------

def test_flag_on_success_uses_oneshot_and_skips_1_0(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    job_log = []
    fake_db = _fake_db(job_log)

    fake_result = {
        'events': [{'title': 'A'}, {'title': 'B'}],
        'action_items': [{'task': 'Sign form'}],
        '_email_count': 42,
        '_lookback_days': 133,
    }
    captured = {}

    def _fake_deep_scan(db, user_id, **kwargs):
        captured['user_id'] = user_id
        captured.update(kwargs)
        return fake_result

    patches = _common_patches(fake_db, _RaisingScanner)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    _apply(patches)
    try:
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)

    assert counts == {
        'emails_scanned': 42,
        'events_persisted': 2,
        'action_items_persisted': 1,
        'days_back': 133,
    }
    assert captured['user_id'] == 'u1'
    assert captured.get('force') is True
    assert captured.get('persist') is True
    assert job_log and job_log[-1]['status'] == 'success'


# --------------------------------------------------------------------------
# 2b. ON + a zero-email deep-scan result: falls back to 1.0 rather than
#     reporting false success. run_oneshot_deep_scan's own early-return
#     branch (nothing gathered) returns BEFORE calling persist_parsed, so
#     a 0-email result means nothing was actually written -- even if
#     `events` in the result is non-empty (recover_published_school_days
#     can inject calendar rows into that return value on that exact
#     branch). Code review caught this: without the guard, a quiet-inbox
#     signup would be marked a successful backfill with an empty account,
#     which is precisely what this flag's sunset condition forbids.
# --------------------------------------------------------------------------

def test_flag_on_zero_emails_falls_back_to_1_0_even_with_events(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    fake_db = _fake_db()

    def _fake_deep_scan(db, user_id, **kwargs):
        # run_oneshot_deep_scan's not-gathered branch: _email_count=0,
        # but `events` can be non-empty from recover_published_school_days
        # even though persist_parsed was never reached.
        return {
            'events': [{'title': 'Published school holiday'}],
            'action_items': [],
            '_email_count': 0,
            '_lookback_days': 133,
        }

    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    _apply(patches)
    try:
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)

    # Must have fallen through to 1.0 (which reports 0 for this stub),
    # never trusted the 2.0 result's misleadingly non-empty events list.
    assert counts['emails_scanned'] == 0
    assert counts['events_persisted'] == 0


# --------------------------------------------------------------------------
# 3. ON + a failing 2.0 result: falls back to 1.0 so the signup still
#    gets scanned.
# --------------------------------------------------------------------------

def test_flag_on_error_result_falls_back_to_1_0(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    fake_db = _fake_db()

    def _fake_deep_scan(db, user_id, **kwargs):
        return {'error': 'ValueError: boom'}

    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    _apply(patches)
    try:
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)

    # 1.0's early-return path (no emails) still completed successfully —
    # a signup is not left with nothing just because 2.0 failed.
    assert counts['emails_scanned'] == 0


# --------------------------------------------------------------------------
# 4. ON + the 2.0 call raising: same fallback, defensively.
# --------------------------------------------------------------------------

def test_flag_on_deep_scan_raising_falls_back_to_1_0(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    fake_db = _fake_db()

    def _fake_deep_scan(db, user_id, **kwargs):
        raise RuntimeError("unexpected — the real function never raises, "
                            "but the wrapper must not trust that blindly")

    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    _apply(patches)
    try:
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)

    assert counts['emails_scanned'] == 0


# --------------------------------------------------------------------------
# 5. Never touches the live-path A/B cutover gate.
# --------------------------------------------------------------------------

def test_flag_on_never_calls_live_path_gate(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    fake_db = _fake_db()

    def _fake_deep_scan(db, user_id, **kwargs):
        return {'events': [], 'action_items': [], '_email_count': 0,
                '_lookback_days': 120}

    def _boom(*a, **k):
        raise AssertionError(
            "onboarding backfill must never call the live-path cutover "
            "gate")

    # This fake deep-scan result reports 0 emails gathered, which
    # correctly falls back to 1.0 (see the zero-emails regression test
    # above) -- so the scanner here must be a working 1.0 stand-in, not
    # _RaisingScanner. This test's own assertion (below) is only about
    # the live-path gate never being touched, on either path.
    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    patches.append(patch.object(oneshot_digest, 'user_on_live_path',
                                side_effect=_boom))
    import oneshot_cutover
    patches.append(patch.object(oneshot_cutover, 'cutover_live_for',
                                side_effect=_boom))
    _apply(patches)
    try:
        main_mod.run_initial_scan_for_user('u1', hours_back=720)
    finally:
        _stop(patches)
    # No AssertionError raised means neither gate was ever touched.


# --------------------------------------------------------------------------
# 6. camp_lookback inherits the same ON/OFF behavior, no separate flag.
# --------------------------------------------------------------------------

def test_camp_lookback_default_scan_runner_inherits_flag_on(monkeypatch):
    monkeypatch.setenv('ONBOARDING_BACKFILL_ONESHOT', '1')
    fake_db = _fake_db()

    fake_result = {
        'events': [{'title': 'Camp first day'}],
        'action_items': [],
        '_email_count': 7,
        '_lookback_days': 21,
    }
    captured = {}

    def _fake_deep_scan(db, user_id, **kwargs):
        captured['called'] = True
        return fake_result

    patches = _common_patches(fake_db, _RaisingScanner)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_fake_deep_scan))
    _apply(patches)
    try:
        counts = camp_lookback._default_scan_runner('u1', 21 * 24)
    finally:
        _stop(patches)

    assert captured.get('called') is True
    # camp_lookback.lookback_for_user reads exactly these three keys off
    # the scan_runner's return.
    assert counts['events_persisted'] == 1
    assert counts['action_items_persisted'] == 0
    assert counts['emails_scanned'] == 7


def test_camp_lookback_default_scan_runner_inherits_flag_off(monkeypatch):
    monkeypatch.delenv('ONBOARDING_BACKFILL_ONESHOT', raising=False)
    fake_db = _fake_db()

    def _boom(*a, **k):
        raise AssertionError("run_oneshot_deep_scan must not be called "
                              "when the flag is off")

    patches = _common_patches(fake_db, _FakeScanner1_0)
    patches.append(patch.object(oneshot_digest, 'run_oneshot_deep_scan',
                                side_effect=_boom))
    _apply(patches)
    try:
        counts = camp_lookback._default_scan_runner('u1', 21 * 24)
    finally:
        _stop(patches)

    assert counts['emails_scanned'] == 0
