"""The never-connected guard in run_digest_for_user (2026-07-31).

Once an account can exist before Gmail is attached, "no OAuth tokens" stops
meaning "your Google access lapsed". The scheduler gate
(household_is_onboarded) keeps those accounts off the cron, but an admin
"Send Digest Now" reaches run_digest_for_user directly, and without this guard
that run raises "Could not load OAuth credentials ... Please re-authenticate",
matches _is_reauth_error, pauses the account, alerts the founder, and mails
"reconnect your Gmail" to someone who never connected one.

What must stay true:
  - never connected           -> job 'skipped_never_connected', no alert, no email
  - real customer, dead tokens -> still the re-auth path (the rescue must work)
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import main
from database import Database


class _CredsCalled(Exception):
    """Raised in place of the OAuth credential load, to prove a run got PAST
    the guard."""


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(db_path=str(tmp_path / 'never.db'))
    monkeypatch.setattr(main, 'Database', lambda *a, **kw: db)

    alerts = []
    import notifications
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda subject, body, recipient=None: alerts.append(subject))
    import web_server
    monkeypatch.setattr(web_server, '_send_admin_alert',
                        lambda subject, details=None, **kw: alerts.append(subject))

    emails = []
    import email_service
    monkeypatch.setattr(email_service, 'send_reauth_reconnect_email',
                        lambda to_email, user_name='': emails.append(to_email))

    def sentinel(user_id):
        raise _CredsCalled(user_id)
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', sentinel)
    return db, alerts, emails


def _user(db, email='customer@example.com'):
    return db.create_user(email, 'google-%s' % email, 'Test Parent')


def test_never_connected_account_is_skipped_not_paused(env, capsys):
    db, alerts, emails = env
    uid = _user(db)

    result = main.run_digest_for_user(uid)

    assert result is None
    job = db.get_latest_digest_job(uid)
    assert job['status'] == 'skipped_never_connected'
    assert '[never-connected]' in capsys.readouterr().out
    # The two things this guard exists to prevent.
    assert alerts == []
    assert emails == []
    assert not db.get_user(uid).get('reauth_required_at')


def test_connected_account_runs_normally(env):
    """Tokens present: the guard is invisible."""
    db, alerts, emails = env
    uid = _user(db)
    db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')

    with pytest.raises(_CredsCalled):
        main.run_digest_for_user(uid)


def test_a_real_customer_with_deleted_tokens_still_gets_the_reauth_path(env):
    """The line this guard must not cross. A customer who has been sent
    digests and whose tokens were later deleted is a re-auth case, not a
    never-connected one, and must keep reaching the rescue.
    """
    db, alerts, emails = env
    uid = _user(db)
    db.log_digest(email_count=3, items_extracted=2,
                  content='<html>x</html>', user_id=uid)
    assert db.get_user_tokens(uid) is None

    with pytest.raises(_CredsCalled):
        main.run_digest_for_user(uid)

    job = db.get_latest_digest_job(uid)
    assert job['status'] != 'skipped_never_connected'


def test_guard_fails_open(env, monkeypatch):
    """A broken check must never swallow a digest."""
    db, alerts, emails = env
    uid = _user(db)

    def boom(*a, **kw):
        raise RuntimeError('db is unhappy')

    # type(db): on Postgres `Database()` is a PostgresDatabase.
    monkeypatch.setattr(type(db), 'get_user_tokens', boom)

    with pytest.raises(_CredsCalled):
        main.run_digest_for_user(uid)


def test_skip_is_recorded_on_the_job_row_not_silently(env):
    """A skipped run has to be visible in digest_jobs, or the account looks
    like it simply never ran."""
    db, alerts, emails = env
    uid = _user(db)
    job_id = db.create_digest_job(uid, trigger_source='manual')

    main.run_digest_for_user(uid, job_id=job_id)

    job = db.get_latest_digest_job(uid)
    assert job['id'] == job_id
    assert job['status'] == 'skipped_never_connected'
    assert 'no Gmail connected' in (job.get('error') or '')
