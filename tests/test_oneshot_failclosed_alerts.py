"""ONESHOT_FAILCLOSED_ALERTS — mute the per-failure founder emails.

Default OFF: a 2.0 letter that cannot be written still does not send to
the family, but Alix is not mailed every retry. The watchdog "retry also
stuck" mail uses the same gate. Founder 2026-08-24: those emails kept
arriving after the switch off Anthropic because the SDK still prints
Anthropic's docs link on a Grok timeout.
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from tests.neutral_db import session as neutral_session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
import oneshot_digest


@pytest.fixture(autouse=True)
def _clear_flag(tmp_path, monkeypatch):
    monkeypatch.delenv('ONESHOT_FAILCLOSED_ALERTS', raising=False)
    monkeypatch.delenv('NEVER_CLAIM_DAY_CLEAR', raising=False)
    monkeypatch.delenv('CURSOR_API_KEY', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_URL', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_KEY', raising=False)
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))


def test_flag_off_by_default():
    assert oneshot_digest.failclosed_alerts_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_FAILCLOSED_ALERTS', '1')
    assert oneshot_digest.failclosed_alerts_enabled() is True


def test_scrub_drops_anthropic_docs_link():
    raw = (
        'APITimeoutError: Request timed out or interrupted. '
        'See https://docs.anthropic.com/en/api/errors#long-requests '
        'for more details.'
    )
    out = oneshot_digest.scrub_failclosed_error(raw)
    assert 'docs.anthropic.com' not in out
    assert 'APITimeoutError' in out


def test_actionable_failure_sends_even_when_legacy_flag_is_off(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for jenna.p.wood@gmail.com',
        'APITimeoutError: Request timed out. '
        'See https://docs.anthropic.com/en/api/errors#long-requests')
    assert sent_ok is True
    assert sent[0][0].startswith('Action needed:')


def test_transient_provider_failure_stays_quiet_during_automatic_recovery(
        monkeypatch):
    """A temporary provider outage is logged and retried, not emailed."""
    sent = []
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for jenna.p.wood@gmail.com',
        "Error code: 503 - {'code': 'unavailable', 'error': "
        "'Service temporarily unavailable. The model availability is "
        "currently degraded.'}", automatic_recovery=True)
    assert oneshot_digest.failclosed_alerts_enabled() is True
    assert sent_ok is False
    assert sent == []


def test_maybe_alert_sends_clear_action_email_for_non_transient_failure(
        monkeypatch):
    sent = []
    monkeypatch.setenv('ONESHOT_FAILCLOSED_ALERTS', '1')
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for jenna.p.wood@gmail.com',
        'Invalid response schema: required briefing field is missing')
    assert sent_ok is True
    assert len(sent) == 1
    assert sent[0][0] == (
        'Action needed: DailyNest could not prepare a briefing for '
        'jenna.p.wood@gmail.com')
    assert 'What happened:' in sent[0][1]
    assert 'What to do:' in sent[0][1]
    assert 'https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4' in sent[0][1]
    assert '/admin/digest-jobs' not in sent[0][1]
    assert 'second family' in sent[0][1]


def test_transient_failure_emails_when_no_automatic_recovery(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for missed@example.com',
        'HTTP 503 Service Unavailable', automatic_recovery=False)
    assert sent_ok is True
    assert sent[0][0] == (
        'Action needed: DailyNest could not prepare a briefing for '
        'missed@example.com')
    assert 'temporary provider' in sent[0][1]
    assert 'does not look like a temporary provider outage' not in sent[0][1]
    assert 'Automatic recovery is not active for this attempt' in sent[0][1]
    assert 'https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4' in sent[0][1]


def test_cloudflare_without_automatic_recovery_reports_provider_failure(monkeypatch):
    sent = []
    monkeypatch.setattr('notifications.send_alert_email',
                        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for missed@example.com',
        "Error code: 520 - {'cloudflare_error': True, 'retryable': True}",
        automatic_recovery=False)
    assert sent_ok is True
    assert 'temporary provider' in sent[0][1]
    assert 'does not look like a temporary provider outage' not in sent[0][1]
    assert 'Automatic recovery is not active for this attempt' in sent[0][1]


def test_cloudflare_origin_blip_stays_quiet_during_automatic_recovery(
        monkeypatch):
    """The 2026-09-15 19:14 UTC production payload for Yvonne Pearse:
    Cloudflare 520 fronting api.x.ai, not the model itself unwell."""
    sent = []
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    payload = (
        "oneshot_digest.brief_chunks chunk 1 failed: Error code: 520 - "
        "{'type': 'https://developers.cloudflare.com/support/troubleshooting/"
        "http-status-codes/cloudflare-5xx-errors/error-520/', "
        "'title': 'Error 520: Web server is returning an unknown error', "
        "'status': 520, 'error_code': 520, 'error_name': 'unknown_origin_error', "
        "'zone': 'api.x.ai', 'cloudflare_error': True, 'retryable': True, "
        "'retry_after': 60}")
    assert oneshot_digest._transient_failclosed_error(payload) is True
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for ypearse@gmail.com',
        payload, automatic_recovery=True)
    assert sent_ok is False
    assert sent == []


def test_unexpected_failure_emails_even_with_automatic_recovery(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for missed@example.com',
        'Invalid response schema: required briefing field is missing',
        automatic_recovery=True)
    assert sent_ok is True
    assert sent[0][0].startswith('Action needed:')


def test_live_path_emails_when_no_automatic_recovery_exists(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    monkeypatch.setattr('auth.get_user_credentials', lambda uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds', lambda c: object())
    monkeypatch.setattr(
        oneshot_digest, 'maybe_spawn_cutover_deep_scan', lambda *a, **k: None)
    monkeypatch.setattr(
        oneshot_digest, 'first_letter_may1_enabled', lambda: False)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *a, **k: {
            'error': 'APITimeoutError: Request timed out. '
                     'See https://docs.anthropic.com/en/api/errors#long-requests'})
    db = MagicMock()
    out = main._run_oneshot_live_digest(
        db, {'id': 'u1', 'email': 'jenna.p.wood@gmail.com'},
        'u1', 'jenna.p.wood@gmail.com', 'job1',
        ['jenna.p.wood@gmail.com'], {'web_server': {}})
    assert out is None
    assert len(sent) == 1
    assert sent[0][0].startswith('Action needed:')
    db.complete_digest_job.assert_called_once()
    assert 'oneshot fail-closed' in db.complete_digest_job.call_args.kwargs.get(
        'error', '') or 'oneshot fail-closed' in str(
            db.complete_digest_job.call_args)


def test_live_path_does_not_email_on_transient_timeout(monkeypatch):
    sent = []
    monkeypatch.setenv('ONESHOT_FAILCLOSED_ALERTS', '1')
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    monkeypatch.setattr('auth.get_user_credentials', lambda uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds', lambda c: object())
    monkeypatch.setattr(
        oneshot_digest, 'maybe_spawn_cutover_deep_scan', lambda *a, **k: None)
    monkeypatch.setattr(
        oneshot_digest, 'first_letter_may1_enabled', lambda: False)
    monkeypatch.setattr(
        'first_letter_freeze._freeze_jobs_today', lambda *a, **k: 1)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *a, **k: {
            'error': 'APITimeoutError: Request timed out. '
                     'See https://docs.anthropic.com/en/api/errors#long-requests'})
    db = MagicMock()
    main._run_oneshot_live_digest(
        db, {'id': 'u1', 'email': 'jenna.p.wood@gmail.com'},
        'u1', 'jenna.p.wood@gmail.com', 'job1',
        ['jenna.p.wood@gmail.com'], {'web_server': {}},
        job_trigger_source='freeze_build')
    assert sent == []


def test_flag_is_registered():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert "('ONESHOT_FAILCLOSED_ALERTS', 'bool', None)" in text


def test_watchdog_sweep_waits_for_the_shared_threshold():
    """Renamed from ..._waits_25_minutes on 2026-08-31: the threshold moved
    to 40 because letters were measured taking up to 24-25 minutes, so 25
    was killing live jobs. The point of the test is that the sweep and the
    default are the SAME number, not what that number happens to be."""
    import inspect
    import os
    from database import (Database, STALE_DIGEST_JOB_MINUTES,
                          stale_job_minutes)
    from pathlib import Path
    assert STALE_DIGEST_JOB_MINUTES == 40
    default = inspect.signature(
        Database.expire_stale_digest_jobs
    ).parameters['max_age_minutes'].default
    assert default == STALE_DIGEST_JOB_MINUTES
    # 2026-09-01: the sweep now reads stale_job_minutes(), which returns
    # the same constant unless an env var overrides it. The invariant this
    # test exists for is unchanged — sweep and default are the SAME number
    # — but it is now "same by default" rather than "same literal", because
    # school terms move the slowest real build and a constant meant a
    # restart inside a send window to change it.
    prior = os.environ.pop('STALE_DIGEST_JOB_MINUTES', None)
    try:
        assert stale_job_minutes() == STALE_DIGEST_JOB_MINUTES
    finally:
        if prior is not None:
            os.environ['STALE_DIGEST_JOB_MINUTES'] = prior
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert 'max_age_minutes=stale_job_minutes()' in text


def test_watchdog_timeout_alerts_when_retries_are_exhausted(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    from database import Database
    db = Database()
    uid = db.create_user(
        email='jenna.p.wood@gmail.com', google_id='g-jenna',
        display_name='Jenna')
    with neutral_session(db) as _c:
        for _days in (30, 15):
            _c.execute(
                "INSERT INTO digest_history (user_id, email_count, "
                "items_extracted, digest_content, sent_at) "
                f"VALUES (?, 1, 1, 'x', datetime('now', '-{_days} days'))",
                (uid,))
    job_id = db.create_digest_job(
        uid, trigger_source='catch_up', retry_count=1)
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET created_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) - timedelta(minutes=30)
              ).strftime('%Y-%m-%d %H:%M:%S'), job_id))
    alerts = []
    monkeypatch.setattr(
        'web_server._send_admin_alert',
        lambda subject, details: alerts.append(subject))
    retries = db.expire_stale_digest_jobs(max_age_minutes=10)
    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'failed'
    assert 'Timed out after retry' in job['error']
    assert len(alerts) == 1
    assert alerts[0].startswith('Action needed:')


def test_watchdog_timeout_alert_sends_when_flag_on(tmp_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_FAILCLOSED_ALERTS', '1')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    from database import Database
    db = Database()
    uid = db.create_user(
        email='jenna.p.wood@gmail.com', google_id='g-jenna2',
        display_name='Jenna')
    with neutral_session(db) as _c:
        for _days in (30, 15):
            _c.execute(
                "INSERT INTO digest_history (user_id, email_count, "
                "items_extracted, digest_content, sent_at) "
                f"VALUES (?, 1, 1, 'x', datetime('now', '-{_days} days'))",
                (uid,))
    job_id = db.create_digest_job(
        uid, trigger_source='catch_up', retry_count=1)
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET created_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) - timedelta(minutes=30)
              ).strftime('%Y-%m-%d %H:%M:%S'), job_id))
    alerts = []
    monkeypatch.setattr(
        'web_server._send_admin_alert',
        lambda subject, details: alerts.append((subject, details)))
    db.expire_stale_digest_jobs(max_age_minutes=10)
    assert len(alerts) == 1
    assert alerts[0][0] == (
        'Action needed: DailyNest briefing timed out for '
        'jenna.p.wood@gmail.com')
    assert 'What to do:' in alerts[0][1]
    assert 'Anthropic' not in alerts[0][1]


def test_empty_letter_hold_stays_quiet_during_automatic_recovery(monkeypatch):
    """maisiedority 2026-09-29: the 6:33am ET pre-build held an empty
    letter and emailed the founder; the retry two minutes later found a
    row and mailed at her 10am slot. A retry that is already coming owns
    an empty hold the same way it owns a provider blip."""
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    for err in (oneshot_digest.EMPTY_LETTER_HOLD_ERROR,
                oneshot_digest.EMPTY_LETTER_RESCUE_ERROR):
        sent_ok = oneshot_digest.maybe_alert_failclosed(
            'DailyNest: 2.0 digest failed closed for maisiedority.ugc@gmail.com',
            f'The 2.0 briefing call failed, so nothing shipped.\n\n{err}',
            automatic_recovery=True)
        assert sent_ok is False
    assert sent == []


def test_empty_letter_hold_emails_once_recovery_is_spent(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    sent_ok = oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for maisiedority.ugc@gmail.com',
        oneshot_digest.EMPTY_LETTER_HOLD_ERROR, automatic_recovery=False)
    assert sent_ok is True
    assert sent[0][0].startswith('Action needed:')
