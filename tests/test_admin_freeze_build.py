"""A person can ask for one family's letter to be built and parked now.

Founder, 2026-08-31, on Patricia Ryfa's first morning:

    the point was you were sending what you created and fix. not letting
    her 10 am PT send and surprise you

The freeze sweep is the automatic version of this, but it is a SWEEP: it
picks its own candidates, it is capped at two attempts per family per day,
and once those are spent there is no door to ask for one. Patricia burned
all three attempts to a separate bug before 08:04 UTC, so for the rest of
her first day there was no way to produce a letter anyone could read before
it shipped -- the scheduler would render fresh at her slot and whatever came
out is what she got.

WHAT THIS ENDPOINT BYPASSES, on purpose, because an operator asking by name
has already made the scheduling decision:
  - the lead window (normally a build only starts within FREEZE_LEAD_HOURS)
  - the two-attempts-per-day cap

WHAT IT MUST NEVER BYPASS, because those guards protect the customer:
  - the freeze being switched off entirely
  - the first-letters window -- this must never park letter 3 for someone
  - already having a letter today
  - an intentionally quiet account (paused, stopped, dead Gmail token)

And it is dry-run by default, like every other acting admin route here.
"""
from unittest import mock

import pytest

import web_server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


KEY = 'test-admin-key'
USER = {'id': 'u-mimi', 'email': 'mimi@example.com',
        'timezone': 'America/Los_Angeles', 'digest_time': '07:00',
        'digest_days': 'everyday'}


@pytest.fixture
def happy(monkeypatch):
    """Every guard open, nothing dispatched yet."""
    db = mock.MagicMock()
    db.get_user_by_email.return_value = dict(USER)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    import digest_recovery as dr
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'freeze_enabled', lambda: True)
    monkeypatch.setattr(flf, 'within_first_letters', lambda *a: True)
    monkeypatch.setattr(flf, 'open_freeze_hold', lambda *a: None)
    monkeypatch.setattr(flf, 'release_at_for',
                        lambda *a, **k: '2026-08-31T14:01:00+00:00')
    monkeypatch.setattr(flf, '_dispatch', lambda *a: 'job-123')
    monkeypatch.setattr(dr, '_intentionally_quiet', lambda *a: None)
    monkeypatch.setattr(dr, 'has_letter_today', lambda *a: False)
    return db


# ------------------------------------------------------------------- auth

def test_no_key_is_a_404(client):
    r = client.get('/admin/freeze/build?user=mimi@example.com')
    assert r.status_code == 404


def test_wrong_key_is_a_404(client, happy):
    r = client.get('/admin/freeze/build?key=nope&user=mimi@example.com')
    assert r.status_code == 404


def test_missing_user_is_a_400(client, happy):
    r = client.get(f'/admin/freeze/build?key={KEY}')
    assert r.status_code == 400


def test_unknown_user_is_a_404(client, monkeypatch):
    db = mock.MagicMock()
    db.get_user_by_email.return_value = None
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/freeze/build?key={KEY}&user=nobody@example.com')
    assert r.status_code == 404


# --------------------------------------------------------------- dry first

def test_dry_run_by_default_and_dispatches_nothing(client, happy,
                                                   monkeypatch):
    import first_letter_freeze as flf
    called = []
    monkeypatch.setattr(flf, '_dispatch',
                        lambda *a: called.append(a) or 'job-123')
    r = client.get(f'/admin/freeze/build?key={KEY}&user=mimi@example.com')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'dry_run'
    assert called == []


def test_dry_run_reports_when_it_would_send(client, happy):
    r = client.get(f'/admin/freeze/build?key={KEY}&user=mimi@example.com')
    assert r.get_json()['would_release_at_utc'] == '2026-08-31T14:01:00+00:00'


def test_execute_dispatches_a_build(client, happy, monkeypatch):
    import first_letter_freeze as flf
    called = []
    monkeypatch.setattr(flf, '_dispatch',
                        lambda *a: (called.append(a), 'job-123')[1])
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    body = r.get_json()
    assert r.status_code == 200
    assert body['status'] == 'building'
    assert body['job_id'] == 'job-123'
    assert len(called) == 1


# ------------------------------------------- the guards that must not budge

def test_refused_when_the_freeze_is_off(client, happy, monkeypatch):
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'freeze_enabled', lambda: False)
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.status_code == 409
    assert any('switched off' in x for x in r.get_json()['reasons'])


def test_refused_past_the_first_letters_window(client, happy, monkeypatch):
    """The whole point of the window: this must never park an ordinary
    daily letter for an established family."""
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'within_first_letters', lambda *a: False)
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.status_code == 409
    assert any('first-letters window' in x for x in r.get_json()['reasons'])


def test_refused_when_a_letter_already_went_out_today(client, happy,
                                                      monkeypatch):
    import digest_recovery as dr
    monkeypatch.setattr(dr, 'has_letter_today', lambda *a: True)
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.status_code == 409
    assert any('already has a letter' in x for x in r.get_json()['reasons'])


def test_refused_for_an_intentionally_quiet_account(client, happy,
                                                    monkeypatch):
    import digest_recovery as dr
    monkeypatch.setattr(dr, '_intentionally_quiet',
                        lambda *a: 'needs to reconnect Gmail')
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.status_code == 409
    assert any('quiet' in x for x in r.get_json()['reasons'])


def test_a_refusal_dispatches_nothing(client, happy, monkeypatch):
    import digest_recovery as dr
    import first_letter_freeze as flf
    called = []
    monkeypatch.setattr(dr, 'has_letter_today', lambda *a: True)
    monkeypatch.setattr(flf, '_dispatch',
                        lambda *a: called.append(a) or 'job-123')
    client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert called == []


def test_every_refusal_is_reported_not_just_the_first(client, happy,
                                                      monkeypatch):
    """An operator fixing one blocker should not discover the next one by
    trying again."""
    import digest_recovery as dr
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'within_first_letters', lambda *a: False)
    monkeypatch.setattr(dr, 'has_letter_today', lambda *a: True)
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert len(r.get_json()['reasons']) == 2


# ------------------------------------------------- what it deliberately skips

def test_the_daily_attempt_cap_is_not_consulted(client, happy, monkeypatch):
    """Patricia's three spent attempts are exactly why this door exists."""
    import first_letter_freeze as flf
    monkeypatch.setattr(
        flf, '_freeze_jobs_today',
        lambda *a: (_ for _ in ()).throw(
            AssertionError("the cap must not gate a hand-asked build")))
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.get_json()['status'] == 'building'


def test_the_lead_window_is_not_consulted(client, happy, monkeypatch):
    """A build asked for at 4am for a 7am slot is the point, not an error."""
    import first_letter_freeze as flf
    monkeypatch.setattr(
        flf, 'eligible',
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("the sweep's own eligibility must not gate this")))
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    assert r.get_json()['status'] == 'building'


def test_an_existing_open_hold_is_reported_not_refused(client, happy,
                                                       monkeypatch):
    """digest_sender supersedes the old row when the new letter parks, so
    this is information rather than a blocker."""
    import first_letter_freeze as flf
    monkeypatch.setattr(flf, 'open_freeze_hold', lambda *a: {'id': 42})
    r = client.get(
        f'/admin/freeze/build?key={KEY}&user=mimi@example.com&execute=1')
    body = r.get_json()
    assert body['status'] == 'building'
    assert body['existing_open_hold'] == 42
