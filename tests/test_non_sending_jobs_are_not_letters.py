"""A job that cannot send a letter is not evidence that a letter was sent.

Found 2026-08-31 on Patricia Ryfa, a brand-new signup, while trying to get her
first briefing built ahead of time and reviewed.

WHAT HAPPENED. Her signup inbox backfill (`digest_jobs.trigger_source =
'initial_scan'`) completed status='success' at 03:00 UTC. From that moment the
first-letter freeze sweep skipped her every tick with:

    patryfa@gmail.com: already has a letter today

She had zero letters. `digest_history` was empty. `run_initial_scan_for_user`
says so in its own docstring: "Does NOT send a digest email."

THE CAUSE. `database.has_digest_job_since` matched ANY digest_jobs row with
status success/duplicate_blocked and no trigger filter at all, and
`digest_recovery.has_letter_today` uses it as its fallback when digest_history
is empty. Two of the nine live trigger sources cannot put a letter in an inbox:

    initial_scan   the signup backfill; populates the store, sends nothing
    freeze_build   builds the letter and PARKS the bytes for review; the
                   releaser sends them later as 'freeze_release'

WHY IT MATTERS BEYOND ONE ACCOUNT. A new signup's scan succeeding is the
NORMAL case, not an edge. So on the morning that decides whether a family
stays:
  - the first-letter freeze could never build their letter -- the exact
    population it exists for -- and
  - digest recovery would have declined to rescue a killed first letter,
    for the same reason.
Both features were self-defeating for new signups.

WHY EXCLUDING THEM IS SAFE. `has_letter_today` is deliberately fail-CLOSED
("the cost of a wrong False is a second letter in her inbox"). This change
cannot produce a second letter, because history is checked FIRST and anything
that actually calls Resend writes a digest_history row -- including the
freeze's own fail-open path, where a lost park marker sends at build time
instead of parking.

ONE LIST, IMPORTED BY NAME (`digest_recovery.NON_SENDING_TRIGGERS`), so the
freeze sweep, digest recovery and the missed-digest watchdog cannot drift on
what counts as a send.
"""
import datetime as dt
import shutil
import tempfile

import pytest

import digest_recovery as dr
from database import Database


@pytest.fixture
def db():
    d = tempfile.mkdtemp()
    database = Database(db_path=d + "/nonsending.db")
    yield database
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def uid(db):
    return db.create_user("mimi@example.com", "g-mimi", "Mimi")


def _finished(db, uid, trigger, status='success'):
    job = db.create_digest_job(uid, trigger_source=trigger)
    db.complete_digest_job(job, status=status)
    return job


def _now():
    return dt.datetime.now(dt.timezone.utc)


# ------------------------------------------------------------- the list itself

def test_the_non_sending_triggers_are_named():
    assert set(dr.NON_SENDING_TRIGGERS) == {
        'initial_scan', 'freeze_build', 'horizon_empty'}


def test_sending_triggers_are_not_in_the_list():
    """Every trigger that can mail a parent must stay countable, or the guard
    stops protecting her from a duplicate."""
    for trigger in ('scheduled', 'catch_up', 'manual', 'admin', 'direct',
                    'onboarding', 'billing_success', 'connect_attach',
                    'freeze_release'):
        assert trigger not in dr.NON_SENDING_TRIGGERS


def test_the_list_lives_in_one_place():
    """Measurement-parity rule: one definition, and the readers import it
    rather than restating the trigger names."""
    import inspect

    import database
    src = inspect.getsource(database.Database.has_digest_job_since)
    assert "'initial_scan'" not in src, (
        "restating the list here is how two callers drift apart")
    assert 'NON_SENDING_TRIGGERS' in inspect.getsource(dr.has_letter_today)


def test_the_watchdog_question_is_left_alone():
    """The exclusion is opt-in. The missed-digest watchdog asks 'should I
    alarm', and for a new account a successful signup scan is good reason
    NOT to alarm on signup day, so it keeps counting every job kind.
    Pinned because merging the two questions is what broke
    test_first_digest_on_schedule when this fix was first written too
    broadly."""
    import inspect

    import database
    sig = inspect.signature(database.Database.has_digest_job_since)
    assert sig.parameters['exclude_triggers'].default == ()

    import missed_digest_watchdog as mdw
    src = inspect.getsource(mdw)
    assert "exclude_triggers=('horizon_empty',)" in src
    assert "exclude_triggers=('initial_scan'" not in src


# --------------------------------------------------- Patricia's exact morning

def test_a_successful_signup_scan_is_not_a_letter(db, uid):
    _finished(db, uid, 'initial_scan')
    assert db.has_digest_job_since(
        uid, '2000-01-01 00:00:00',
        exclude_triggers=dr.NON_SENDING_TRIGGERS) is False
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is False


def test_the_default_call_still_counts_every_job(db, uid):
    """Unchanged for every caller that does not opt in."""
    _finished(db, uid, 'initial_scan')
    assert db.has_digest_job_since(uid, '2000-01-01 00:00:00') is True


def test_a_parked_freeze_build_is_not_a_letter(db, uid):
    _finished(db, uid, 'initial_scan')
    _finished(db, uid, 'freeze_build')
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is False


def test_a_real_scheduled_send_still_counts(db, uid):
    _finished(db, uid, 'initial_scan')
    _finished(db, uid, 'freeze_build')
    _finished(db, uid, 'scheduled')
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is True


def test_the_freeze_release_that_sends_parked_bytes_counts(db, uid):
    _finished(db, uid, 'freeze_build')
    _finished(db, uid, 'freeze_release')
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is True


def test_a_failed_send_is_not_a_letter(db, uid):
    _finished(db, uid, 'scheduled', status='failed')
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is False


def test_a_success_job_without_history_is_not_a_mailed_letter(db, uid):
    """Hold / quiet-start / parked freeze: job success, inbox empty.
    Recovery still treats the job as sent (fail-closed). The send
    path must not — history_has_letter_today is False."""
    _finished(db, uid, 'scheduled', status='success')
    user = uid_user(db, uid)
    now = _now()
    assert dr.has_letter_today(db, user, now) is True
    assert dr.history_has_letter_today(db, user, now) is False


def test_duplicate_blocked_still_counts_as_sent(db, uid):
    """A duplicate-blocked scheduled row means the letter was already out."""
    _finished(db, uid, 'scheduled', status='duplicate_blocked')
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is True


# ------------------------------------------------------- fail-closed direction

def test_history_is_still_checked_first(db, uid, monkeypatch):
    """A row in digest_history wins even when no sending job row exists --
    this is what makes excluding the two triggers safe, because every real
    send writes history."""
    _finished(db, uid, 'initial_scan')
    monkeypatch.setattr(
        db, 'get_user_digest_history',
        lambda _uid, limit=10: [
            {'sent_at': _now().strftime('%Y-%m-%d %H:%M:%S')}])
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is True


def test_an_unreadable_answer_still_means_sent(db, uid, monkeypatch):
    """Fail-closed is unchanged: a read error must never invite a second
    letter into a parent's inbox."""
    monkeypatch.setattr(
        db, 'get_user_digest_history',
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    assert dr.has_letter_today(db, uid_user(db, uid), _now()) is True


def uid_user(db, uid):
    return db.get_user(uid)
