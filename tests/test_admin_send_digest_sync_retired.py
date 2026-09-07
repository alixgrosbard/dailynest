"""/admin/send-digest/<email>?sync=1 is retired (2026-08-09).

Sync mode runs the full Gmail + Claude pipeline in the request thread of the
ONE gunicorn sync worker, so nothing else is served while it runs — including
Render's health check. On 2026-08-05 that 502'd the whole site for real
customers while an admin waited on a debug send.

The capability is still occasionally the right tool (it is the only way to see
a pipeline traceback inline), so it is renamed rather than deleted:
`unsafe_sync=1` keeps the old behavior and says what it costs. The old
spelling refuses and explains, because muscle memory is the actual risk here.
"""

from pathlib import Path

import yaml


def _key(monkeypatch, value='secret'):
    monkeypatch.setenv('ADMIN_KEY', value)


def _customer(db, email='parent@example.com'):
    uid = db.create_user(email, f'g-{email}', 'Parent')
    db.update_user(uid, onboarding_complete=1)
    return uid


def _jobs(db, uid):
    with db._connection() as c:
        return c.execute("SELECT id FROM digest_jobs WHERE user_id = ?",
                         (uid,)).fetchall()


def test_sync_is_refused_with_an_explanation(client, monkeypatch):
    from database import Database
    _key(monkeypatch)
    d = Database()
    _customer(d)

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=secret&sync=1')

    assert resp.status_code == 400
    body = resp.get_json()
    assert 'unsafe_sync=1' in body['error']
    assert 'only web worker' in body['error']


def test_a_refusal_leaves_no_job_row_behind(client, monkeypatch):
    """Refused before the job row and the provenance write, so a mistyped
    send does not litter the ledger it exists to keep honest."""
    from database import Database
    _key(monkeypatch)
    d = Database()
    uid = _customer(d)

    client.get('/admin/send-digest/parent@example.com?key=secret&sync=1')

    assert _jobs(d, uid) == []


def test_unsafe_sync_runs_the_old_behavior(client, monkeypatch):
    from database import Database
    import main
    _key(monkeypatch)
    d = Database()
    uid = _customer(d)
    ran = []
    monkeypatch.setattr(main, 'run_digest_for_user',
                        lambda uid_, **kw: ran.append((uid_, kw)))

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=secret&unsafe_sync=1')

    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'sent'
    assert [r[0] for r in ran] == [uid], 'it really ran in the request thread'


def test_repeat_one_asks_the_pipeline_to_allow_a_second_copy(
        client, monkeypatch):
    """repeat=1 is the human 'yes I mean it' after today's letter exists.
    The in-flight lock already honors it; the same-day guard must too."""
    from database import Database
    import main
    _key(monkeypatch)
    d = Database()
    uid = _customer(d)
    ran = []
    monkeypatch.setattr(main, 'run_digest_for_user',
                        lambda uid_, **kw: ran.append((uid_, kw)))

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=secret&unsafe_sync=1&repeat=1')

    assert resp.status_code == 200
    assert ran and ran[0][1].get('allow_repeat') is True


def test_unsafe_sync_still_returns_the_traceback_on_failure(client,
                                                            monkeypatch):
    """The whole reason the capability survives at all."""
    from database import Database
    import main
    _key(monkeypatch)
    d = Database()
    _customer(d)

    def _boom(uid_, **kw):
        raise RuntimeError('gmail refused the token')

    monkeypatch.setattr(main, 'run_digest_for_user', _boom)

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=secret&unsafe_sync=1')

    assert resp.status_code == 500
    body = resp.get_json()
    assert body['status'] == 'error'
    assert 'gmail refused the token' in body['traceback']


def test_the_async_default_is_unchanged(client, monkeypatch):
    from database import Database
    _key(monkeypatch)
    d = Database()
    uid = _customer(d)

    resp = client.get('/admin/send-digest/parent@example.com?key=secret')

    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'sending'
    assert len(_jobs(d, uid)) == 1


def test_admin_send_accepts_secret_in_header_not_logged_query(client,
                                                               monkeypatch):
    from database import Database
    _key(monkeypatch)
    d = Database()
    _customer(d)
    monkeypatch.setattr('web_server.threading.Thread.start',
                        lambda _thread: None)

    resp = client.get('/admin/send-digest/parent@example.com',
                      headers={'X-Admin-Key': 'secret'})

    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'sending'


def test_admin_send_coalesces_accidental_repeat_requests(client, monkeypatch):
    from database import Database
    _key(monkeypatch)
    d = Database()
    uid = _customer(d)
    monkeypatch.setattr('web_server.threading.Thread.start',
                        lambda _thread: None)

    first = client.get('/admin/send-digest/parent@example.com',
                       headers={'X-Admin-Key': 'secret'})
    second = client.get('/admin/send-digest/parent@example.com',
                        headers={'X-Admin-Key': 'secret'})

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.get_json()['status'] == 'already_sending'
    assert len(_jobs(d, uid)) == 1


def test_web_access_log_excludes_query_strings():
    """Legacy ?key= callers must not leave ADMIN_KEY in Render logs."""
    blueprint = yaml.safe_load(
        (Path(__file__).parents[1] / 'render.yaml').read_text())
    web = next(service for service in blueprint['services']
               if service.get('name') == 'dailynest')
    command = web['startCommand']

    assert '--access-logformat' in command
    assert '%(U)s' in command
    assert '%(q)s' not in command
    assert '%(f)s' not in command


def test_failed_sync_send_releases_duplicate_claim(client, monkeypatch):
    from database import Database
    import main
    _key(monkeypatch)
    _customer(Database())

    def _boom(_uid, **_kwargs):
        raise RuntimeError('writer unavailable')

    monkeypatch.setattr(main, 'run_digest_for_user', _boom)
    first = client.get('/admin/send-digest/parent@example.com?unsafe_sync=1',
                       headers={'X-Admin-Key': 'secret'})
    monkeypatch.setattr(main, 'run_digest_for_user',
                        lambda _uid, **_kwargs: None)
    retry = client.get('/admin/send-digest/parent@example.com?unsafe_sync=1',
                       headers={'X-Admin-Key': 'secret'})

    assert first.status_code == 500
    assert retry.status_code == 200


def test_stale_admin_worker_cannot_release_new_workers_claim():
    import uuid
    from database import Database
    db = Database()
    key = f'admin-send-active:{uuid.uuid4().hex}'
    assert db.claim_code_test_send_ttl(key, 'worker-one', ttl_seconds=600)
    with db._connection() as conn:
        conn.execute(
            "UPDATE code_test_sends "
            "SET done_at = datetime('now', '-601 seconds') "
            "WHERE send_key = ?", (key,))
    assert db.claim_code_test_send_ttl(key, 'worker-two', ttl_seconds=600)

    assert db.release_code_test_send_if_owner(key, 'worker-one') is False
    assert db.has_code_test_send(key) is True
    assert db.release_code_test_send_if_owner(key, 'worker-two') is True


def test_the_admin_key_still_gates_first(client, monkeypatch):
    """A wrong key must not learn anything from the new refusal, including
    that the parameter changed."""
    _key(monkeypatch)

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=wrong&sync=1')

    assert resp.status_code == 404


# ------------------------------------------------- the rest of the class


SIBLINGS = ['/admin/initial-scan/parent@example.com',
            '/admin/send-week-ahead/parent@example.com']


class TestTheWholeClassIsRetired:
    """/admin/send-digest was the route that took the site down, but it was
    never the only one wearing this pattern. Two siblings run the same full
    pipeline in the same request thread on the same single worker. Retiring
    one spelling and leaving two standing just moves where the next 502
    comes from, so the refusal covers the class."""

    def test_each_sibling_refuses_sync(self, client, monkeypatch):
        from database import Database
        _key(monkeypatch)
        _customer(Database())

        for path in SIBLINGS:
            resp = client.get(f'{path}?key=secret&sync=1')
            assert resp.status_code == 400, path
            assert 'unsafe_sync=1' in resp.get_json()['error'], path

    def test_a_refused_week_ahead_leaves_no_job_row(self, client,
                                                    monkeypatch):
        from database import Database
        _key(monkeypatch)
        d = Database()
        uid = _customer(d)

        client.get('/admin/send-week-ahead/parent@example.com'
                   '?key=secret&sync=1')

        assert _jobs(d, uid) == []

    def test_unsafe_sync_still_works_on_the_siblings(self, client,
                                                     monkeypatch):
        from database import Database
        import main
        _key(monkeypatch)
        _customer(Database())
        monkeypatch.setattr(main, 'run_initial_scan_for_user',
                            lambda uid, **kw: {'emails_scanned': 7,
                                               'events_persisted': 2,
                                               'action_items_persisted': 1,
                                               'days_back': 30})
        monkeypatch.setattr(main, 'run_week_ahead_for_user',
                            lambda uid, **kw: None)

        for path in SIBLINGS:
            resp = client.get(f'{path}?key=secret&unsafe_sync=1')
            assert resp.status_code == 200, path

    def test_the_async_default_is_unchanged_on_the_siblings(self, client,
                                                            monkeypatch):
        from database import Database
        _key(monkeypatch)
        _customer(Database())

        for path in SIBLINGS:
            resp = client.get(f'{path}?key=secret')
            assert resp.status_code == 200, path
            assert resp.get_json()['status'] in ('scanning', 'sending'), path

    def test_the_admin_key_still_gates_the_siblings_first(self, client,
                                                          monkeypatch):
        _key(monkeypatch)
        for path in SIBLINGS:
            resp = client.get(f'{path}?key=wrong&sync=1')
            assert resp.status_code == 404, path
