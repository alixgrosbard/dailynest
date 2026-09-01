""" /admin/source-links — the measurement behind SOURCE_LINK_PROOF.

Lauren 2026-08-31: See-email buttons opened the wrong Gmail message.
The audit door shipped with the proof itself (4001a281) and had no
tests. It reads persisted source_email_id / source_subject and, only
when asked, fetches Gmail metadata. That fetch runs on the one web
worker that writes morning letters, so verify must stay opt-in, and
a missing admin key must look like the page does not exist.
"""
import sys
import types
from unittest import mock

import pytest

import web_server
from database import Database


KEY = 'test-admin-key'


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = Database(db_path=str(tmp_path / 'source_links.db'))
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: d)
    return d


def _user(db, email='lauren@example.com'):
    return db.create_user(email, 'g-lauren', 'Lauren')


def _event(db, uid, title, gid, subject, eid):
    db.add_pending_event(
        event_id=eid, title=title, start_time='2026-09-11',
        user_id=uid, source_email_id=gid, source_subject=subject)


def _action(db, uid, task, gid, subject, iid):
    db.add_action_item(
        item_id=iid, task=task, user_id=uid,
        source_email_id=gid, source_subject=subject)


def _url(user, extra=''):
    return f'/admin/source-links?key={KEY}&user={user}{extra}'


# ------------------------------------------------------------------- auth

class TestAuth:
    def test_no_key_is_404(self, client, db):
        uid = _user(db)
        r = client.get(f'/admin/source-links?user={uid}')
        assert r.status_code == 404
        assert r.get_json()['error'] == 'not found'

    def test_wrong_key_is_404(self, client, db):
        uid = _user(db)
        r = client.get(f'/admin/source-links?key=nope&user={uid}')
        assert r.status_code == 404

    def test_unset_admin_key_fails_closed(self, client, db, monkeypatch):
        monkeypatch.delenv('ADMIN_KEY', raising=False)
        uid = _user(db)
        r = client.get(_url(uid))
        assert r.status_code == 404

    def test_header_key_is_not_enough(self, client, db):
        """This door only reads ?key=. A header-only call must not
        leak a family's stored subjects."""
        uid = _user(db)
        r = client.get(f'/admin/source-links?user={uid}',
                       headers={'X-Admin-Key': KEY})
        assert r.status_code == 404


# ---------------------------------------------------------- param doors

class TestParams:
    def test_missing_user_is_400(self, client, db):
        r = client.get(f'/admin/source-links?key={KEY}')
        assert r.status_code == 400
        assert 'user' in r.get_json()['error']

    def test_unknown_user_is_404(self, client, db):
        r = client.get(_url('nobody@example.com'))
        assert r.status_code == 404
        assert 'not found' in r.get_json()['error']

    def test_days_junk_defaults_to_three(self, client, db):
        uid = _user(db)
        r = client.get(_url(uid, '&days=banana'))
        assert r.status_code == 200
        assert r.get_json()['window_days'] == 3

    def test_days_and_max_ids_clamp(self, client, db):
        uid = _user(db)
        low = client.get(_url(uid, '&days=0&max_ids=0')).get_json()
        high = client.get(_url(uid, '&days=999&max_ids=999')).get_json()
        assert low['window_days'] == 1
        assert high['window_days'] == 60


# ----------------------------------------------------- collapse (no Gmail)

class TestCollapse:
    def test_shared_id_is_the_top_collapse(self, client, db):
        uid = _user(db)
        _event(db, uid, 'Wildwood afterschool', 'aaa111',
               'Wildwood ASE: Fall session begins Monday', 'e1')
        _event(db, uid, "Maddie's birthday", 'aaa111',
               "Maddie's Squishy Dumpling Birthday Party", 'e2')
        _event(db, uid, 'Bell schedule', 'aaa111',
               'PUSD: regular bell schedule begins', 'e3')
        _event(db, uid, 'No link row', '', '', 'e4')
        _action(db, uid, 'Sign the form', 'bbb222',
                'Please sign the afterschool form', 'a1')

        r = client.get(_url('lauren@example.com'))
        assert r.status_code == 200
        data = r.get_json()
        assert data['user_email'] == 'lauren@example.com'
        assert data['rows'] == 5
        assert data['rows_with_no_link'] == 1
        assert data['distinct_source_emails'] == 2
        assert data['verified'] is False
        assert 'verify' not in data
        top = data['collapse'][0]
        assert top['gmail_id'] == 'aaa111'
        assert top['rows'] == 3
        assert "Maddie's birthday" in top['titles']

    def test_collapse_never_calls_gmail(self, client, db, monkeypatch):
        uid = _user(db)
        _event(db, uid, 'Practice', 'aaa111', 'Soccer practice', 'e1')
        called = []
        monkeypatch.setattr(
            web_server, 'get_user_credentials',
            lambda *a, **k: called.append('creds'))
        r = client.get(_url(uid))
        assert r.status_code == 200
        assert r.get_json()['verified'] is False
        assert called == []


# ------------------------------------------------------- verify (opt-in)

def _install_gmail(monkeypatch, subjects, unreadable=()):
    class _Get:
        def __init__(self, gid):
            self.gid = gid

        def execute(self):
            if self.gid in unreadable:
                raise RuntimeError('gone')
            return {'payload': {'headers': [
                {'name': 'Subject', 'value': subjects[self.gid]}]}}

    class _Msgs:
        def get(self, userId, id, format, metadataHeaders):
            return _Get(id)

    class _Users:
        def messages(self):
            return _Msgs()

    class _Svc:
        def users(self):
            return _Users()

    def _build(*a, **k):
        return _Svc()

    try:
        import googleapiclient.discovery as disc
        monkeypatch.setattr(disc, 'build', _build)
    except ImportError:
        disc = types.ModuleType('googleapiclient.discovery')
        disc.build = _build
        monkeypatch.setitem(sys.modules, 'googleapiclient.discovery', disc)
        if 'googleapiclient' not in sys.modules:
            monkeypatch.setitem(
                sys.modules, 'googleapiclient',
                types.ModuleType('googleapiclient'))
    monkeypatch.setattr(web_server, 'get_user_credentials',
                        lambda *a, **k: mock.Mock())


class TestVerify:
    def test_no_credentials_reports_and_does_not_crash(self, client, db,
                                                       monkeypatch):
        uid = _user(db)
        _event(db, uid, 'Practice', 'aaa111', 'Soccer practice', 'e1')
        monkeypatch.setattr(web_server, 'get_user_credentials',
                            lambda *a, **k: None)
        r = client.get(_url(uid, '&verify=1'))
        assert r.status_code == 200
        data = r.get_json()
        assert data['verified'] is True
        assert 'no Gmail credentials' in data['verify_error']
        assert data['verify']['distinct_ids_checked'] == 0

    def test_wrong_subject_is_a_proven_mismatch(self, client, db,
                                                monkeypatch):
        uid = _user(db)
        _event(db, uid, "Maddie's birthday", 'aaa111',
               "Maddie's Squishy Dumpling Birthday Party", 'e1')
        _event(db, uid, 'Afterschool', 'aaa111',
               'Wildwood ASE: Fall session begins Monday', 'e2')
        _install_gmail(monkeypatch, {
            'aaa111': 'Wildwood ASE: Fall session begins Monday',
        })
        r = client.get(_url(uid, '&verify=1'))
        assert r.status_code == 200
        data = r.get_json()
        assert data['verified'] is True
        assert data['verify']['distinct_ids_checked'] == 1
        assert data['verify']['rows_pointing_at_the_wrong_email'] == 1
        bad = [d for d in data['verify']['detail']
               if d.get('verdict') == 'wrong_email']
        assert bad[0]['row'] == "Maddie's birthday"
        assert 'Squishy' in bad[0]['row_claims_subject']
        assert 'Wildwood' in bad[0]['link_actually_opens']

    def test_matching_subject_is_not_a_mismatch(self, client, db,
                                                monkeypatch):
        uid = _user(db)
        _event(db, uid, 'Afterschool', 'aaa111',
               'Wildwood ASE: Fall session begins Monday', 'e1')
        _install_gmail(monkeypatch, {
            'aaa111': 'Wildwood ASE: Fall session begins Monday',
        })
        r = client.get(_url(uid, '&verify=1'))
        data = r.get_json()
        assert data['verify']['rows_pointing_at_the_wrong_email'] == 0
        assert data['verify']['detail'] == []

    def test_unreadable_id_is_counted_not_crashed(self, client, db,
                                                  monkeypatch):
        uid = _user(db)
        _event(db, uid, 'Gone mail', 'dead999', 'A vanished subject', 'e1')
        _install_gmail(monkeypatch, {}, unreadable=('dead999',))
        r = client.get(_url(uid, '&verify=1'))
        data = r.get_json()
        assert data['verify']['unreadable_ids'] == 1
        assert data['verify']['distinct_ids_checked'] == 0
        assert data['verify']['detail'][0]['verdict'] == 'unreadable'

    def test_max_ids_caps_gmail_calls(self, client, db, monkeypatch):
        uid = _user(db)
        _event(db, uid, 'One', 'aaa111', 'Subject one', 'e1')
        _event(db, uid, 'Two', 'bbb222', 'Subject two', 'e2')
        seen = []

        class _Get:
            def __init__(self, gid):
                seen.append(gid)

            def execute(self):
                return {'payload': {'headers': [
                    {'name': 'Subject', 'value': 'x'}]}}

        class _Svc:
            def users(self):
                return self

            def messages(self):
                return self

            def get(self, userId, id, format, metadataHeaders):
                return _Get(id)

        try:
            import googleapiclient.discovery as disc
            monkeypatch.setattr(disc, 'build', lambda *a, **k: _Svc())
        except ImportError:
            disc = types.ModuleType('googleapiclient.discovery')
            disc.build = lambda *a, **k: _Svc()
            monkeypatch.setitem(sys.modules, 'googleapiclient.discovery', disc)
        monkeypatch.setattr(web_server, 'get_user_credentials',
                            lambda *a, **k: mock.Mock())
        r = client.get(_url(uid, '&verify=1&max_ids=1'))
        assert r.status_code == 200
        assert len(seen) == 1
        assert r.get_json()['verify']['distinct_ids_checked'] == 1
