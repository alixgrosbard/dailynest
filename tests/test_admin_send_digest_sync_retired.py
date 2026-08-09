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


def test_the_admin_key_still_gates_first(client, monkeypatch):
    """A wrong key must not learn anything from the new refusal, including
    that the parameter changed."""
    _key(monkeypatch)

    resp = client.get('/admin/send-digest/parent@example.com'
                      '?key=wrong&sync=1')

    assert resp.status_code == 404
