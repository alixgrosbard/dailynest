"""The waitlist launch email must never go to the same person twice.

Its memory used to be one JSON file beside the database; it is now one
`app_state` row per address, claimed BEFORE the send (waitlist_launch_state).
These tests cover the memory itself and both admin routes that share it.
"""

import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_state  # noqa: E402
import waitlist_launch_state as wls  # noqa: E402

KEY = 'k' * 20


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'waitlist.db'))
    monkeypatch.setenv('ADMIN_KEY', KEY)
    return tmp_path


# ---------------------------------------------------------------- memory --

def test_a_first_claim_wins_and_a_second_loses():
    assert wls.claim_send('Mom@Example.com') == (True, None)
    assert wls.claim_send('mom@example.com') == (False, wls.CLAIMED)
    assert wls.already_sent('MOM@example.com') == wls.CLAIMED
    assert wls.already_sent('other@example.com') is None


def test_only_one_of_many_simultaneous_runs_gets_the_send():
    wins = []
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        wins.append(wls.claim_send('race@example.com')[0])

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wins.count(True) == 1


def test_releasing_a_claim_makes_the_address_retryable():
    won, previous = wls.claim_send('a@example.com')
    wls.release_send('a@example.com', previous)
    assert wls.already_sent('a@example.com') is None
    assert wls.claim_send('a@example.com')[0] is True


def test_force_overwrites_and_a_failed_forced_send_restores_the_old_time():
    app_state.set(wls.MIGRATED_KEY, '1')
    app_state.set(wls.key_for('a@example.com'), '2026-08-01T00:00:00Z')
    won, previous = wls.claim_send('a@example.com', force=True)
    assert won is True and previous == '2026-08-01T00:00:00Z'
    assert wls.already_sent('a@example.com') != '2026-08-01T00:00:00Z'
    wls.release_send('a@example.com', previous)
    assert wls.already_sent('a@example.com') == '2026-08-01T00:00:00Z'


def test_the_old_file_is_carried_across_once(_own_database):
    (_own_database / 'waitlist_launch_sent.json').write_text(json.dumps(
        {'joshmohrer@gmail.com': '2026-08-02T10:00:00Z',
         'Brooke@Example.com': '2026-08-02T10:01:00Z'}))
    assert wls.already_sent('joshmohrer@gmail.com') == '2026-08-02T10:00:00Z'
    assert wls.already_sent('brooke@example.com') == '2026-08-02T10:01:00Z'
    assert wls.claim_send('joshmohrer@gmail.com')[0] is False
    # Once: a later edit of the stale file changes nothing.
    (_own_database / 'waitlist_launch_sent.json').write_text(
        json.dumps({'late@example.com': 'x'}))
    assert wls.already_sent('late@example.com') is None


def test_an_unreadable_old_file_starts_fresh_but_is_read_again_next_time(
        _own_database):
    path = _own_database / 'waitlist_launch_sent.json'
    path.write_text('{ broken')
    assert wls.already_sent('a@example.com') is None
    assert app_state.get(wls.MIGRATED_KEY) is None       # not marked done
    path.write_text(json.dumps({'a@example.com': '2026-08-02T10:00:00Z'}))
    assert wls.already_sent('a@example.com') == '2026-08-02T10:00:00Z'


def test_no_old_file_is_fine(_own_database):
    assert wls.already_sent('a@example.com') is None
    assert app_state.get(wls.MIGRATED_KEY) == '1'


def test_no_file_is_written_any_more(_own_database):
    wls.claim_send('a@example.com')
    assert not (_own_database / 'waitlist_launch_sent.json').exists()


def test_a_database_that_cannot_be_read_raises_rather_than_guessing(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')
    monkeypatch.setattr(app_state, 'get', boom)
    with pytest.raises(RuntimeError):
        wls.already_sent('a@example.com')
    with pytest.raises(RuntimeError):
        wls.claim_send('a@example.com')


# ---------------------------------------------------------------- routes --

@pytest.fixture
def client(monkeypatch):
    import web_server
    return web_server.app.test_client()


@pytest.fixture
def sent(monkeypatch):
    """Capture sends; `fail` names addresses whose send raises."""
    import email_service
    calls = []
    fail = set()

    def fake(to, subject, html_body, text_body, extra_headers=None, **kw):
        if to in fail:
            raise RuntimeError('resend said no')
        calls.append(to)
        return {'id': 'x'}

    monkeypatch.setattr(email_service, 'send_email', fake)
    fake.calls = calls
    fake.fail = fail
    return fake


def _statuses(body):
    return {r['email']: r['status'] for r in body['results']}


def test_launch_route_needs_the_admin_key(client):
    assert client.get('/admin/send-waitlist-launch').status_code == 404


def test_launch_route_dry_run_sends_and_claims_nothing(client, sent):
    body = client.get(f'/admin/send-waitlist-launch?key={KEY}&dry_run=1').get_json()
    assert body['mode'] == 'dry_run'
    assert set(_statuses(body).values()) == {'dry_run'}
    assert sent.calls == []
    assert wls.already_sent('joshmohrer@gmail.com') is None
    assert 'state_path' in body and 'results' in body and 'force_resend' in body


def test_launch_route_sends_once_then_skips(client, sent):
    first = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    assert set(_statuses(first).values()) == {'sent'}
    assert len(sent.calls) == 4
    second = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    assert set(_statuses(second).values()) == {'skipped'}
    assert len(sent.calls) == 4


def test_launch_route_skips_everyone_the_old_file_said_was_sent(
        client, sent, _own_database):
    (_own_database / 'waitlist_launch_sent.json').write_text(json.dumps(
        {'joshmohrer@gmail.com': '2026-08-02T10:00:00Z'}))
    body = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    st = _statuses(body)
    assert st['joshmohrer@gmail.com'] == 'skipped'
    assert 'already sent at 2026-08-02T10:00:00Z' in next(
        r['reason'] for r in body['results'] if r['email'] == 'joshmohrer@gmail.com')
    assert 'joshmohrer@gmail.com' not in sent.calls
    assert len(sent.calls) == 3


def test_a_failed_send_stays_retryable(client, sent):
    sent.fail.add('brookekruger@gmail.com')
    first = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    assert _statuses(first)['brookekruger@gmail.com'] == 'error'
    assert wls.already_sent('brookekruger@gmail.com') is None
    sent.fail.clear()
    second = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    st = _statuses(second)
    assert st['brookekruger@gmail.com'] == 'sent'
    assert st['joshmohrer@gmail.com'] == 'skipped'
    assert sent.calls.count('brookekruger@gmail.com') == 1


def test_force_resend_sends_again(client, sent):
    client.get(f'/admin/send-waitlist-launch?key={KEY}')
    body = client.get(
        f'/admin/send-waitlist-launch?key={KEY}&force_resend=1').get_json()
    assert set(_statuses(body).values()) == {'sent'}
    assert len(sent.calls) == 8


def test_launch_route_sends_nothing_when_it_cannot_tell_who_was_sent(
        client, sent, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')
    monkeypatch.setattr(app_state, 'get', boom)
    resp = client.get(f'/admin/send-waitlist-launch?key={KEY}')
    assert resp.status_code == 500
    assert sent.calls == []


def test_launch_route_sends_nothing_to_an_address_it_cannot_claim(
        client, sent, monkeypatch):
    real_claim = app_state.claim

    def boom(*a, **k):
        raise RuntimeError('db down')
    monkeypatch.setattr(app_state, 'claim', boom)
    body = client.get(f'/admin/send-waitlist-launch?key={KEY}').get_json()
    assert set(_statuses(body).values()) == {'error'}
    assert sent.calls == []
    monkeypatch.setattr(app_state, 'claim', real_claim)


# post-launch route (everyone else on the waitlist table)

@pytest.fixture
def waitlist(_own_database, monkeypatch):
    import web_server
    from database import Database
    db = Database(db_path=str(_own_database / 'waitlist.db'))
    for e in ('a@example.com', 'b@example.com', 'c@example.com'):
        db.add_to_waitlist(e, 'test')
    return db


def test_postlaunch_dry_run_lists_targets_and_claims_nothing(client, sent, waitlist):
    body = client.get(f'/admin/send-waitlist-postlaunch?key={KEY}&dry_run=1').get_json()
    assert sorted(body['targets']) == ['a@example.com', 'b@example.com', 'c@example.com']
    assert sent.calls == []
    assert wls.already_sent('a@example.com') is None


def test_postlaunch_only_narrows_and_sends_once(client, sent, waitlist):
    body = client.get(
        f'/admin/send-waitlist-postlaunch?key={KEY}&only=b@example.com').get_json()
    assert [r['email'] for r in body['results']] == ['b@example.com']
    assert sent.calls == ['b@example.com']
    again = client.get(
        f'/admin/send-waitlist-postlaunch?key={KEY}&only=b@example.com').get_json()
    assert again['results'] == [] and sent.calls == ['b@example.com']


def test_postlaunch_skips_the_already_sent_and_leaves_failures_retryable(
        client, sent, waitlist):
    wls.claim_send('a@example.com')
    sent.fail.add('c@example.com')
    body = client.get(f'/admin/send-waitlist-postlaunch?key={KEY}').get_json()
    st = _statuses(body)
    assert st == {'b@example.com': 'sent', 'c@example.com': 'error'}
    assert any(s['email'] == 'a@example.com' and 'already sent' in s['reason']
               for s in body['skipped'])
    assert wls.already_sent('c@example.com') is None
    assert 'a@example.com' not in sent.calls


def test_the_two_routes_share_one_memory(client, sent, waitlist):
    """The original 4 were sent by the first route; the second must not
    resend to one of them if they also appear on the waitlist table."""
    waitlist.add_to_waitlist('joshmohrer@gmail.com', 'test')
    client.get(f'/admin/send-waitlist-launch?key={KEY}')
    sent.calls.clear()
    body = client.get(f'/admin/send-waitlist-postlaunch?key={KEY}').get_json()
    assert 'joshmohrer@gmail.com' not in sent.calls
    assert any(s['email'] == 'joshmohrer@gmail.com' for s in body['skipped'])
