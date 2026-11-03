"""An automatic step moved a stored event's day; a person puts it back.

Issue 672 (Oct 18, 2026): the date second read moved "PS9: Parent/Teacher
Conferences" from Nov 5 to Nov 2 off a sign-up date and stored it. The
route is dry by default, scoped to the named family, keeps the clock, and
writes through the same method the Fix It links use.
"""
from contextlib import contextmanager
from unittest import mock

import pytest

import web_server

KEY = 'test-admin-key'


class _Cursor:
    def __init__(self, rows):
        self._rows = rows
        self.queries = []

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        uid = params[0]
        if 'event_id = ?' in sql:
            self._out = [r for r in self._rows
                         if r['user_id'] == uid and r['event_id'] == params[1]]
        else:
            needle = params[1].strip('%')
            self._out = [r for r in self._rows
                         if r['user_id'] == uid and needle in r['title'].lower()]

    def fetchall(self):
        return [dict(r) for r in self._out]


def _db(rows):
    db = mock.MagicMock()
    db.get_user_by_email.side_effect = lambda e: (
        {'id': 'u-ps9', 'email': e} if e == 'fam@example.com' else None)
    cur = _Cursor(rows)
    conn = mock.MagicMock()
    conn.cursor.return_value = cur

    @contextmanager
    def _connection():
        yield conn
    db._connection = _connection
    db.update_item_attribution_and_date.return_value = True
    db.cursor = cur
    return db


ROWS = [{'user_id': 'u-ps9', 'event_id': 'ev-ps9', 'title': 'PS9: Parent/Teacher Conferences',
         'child_name': 'Mia', 'start_time': '2026-11-02 16:00', 'end_time': None},
        {'user_id': 'u-other', 'event_id': 'ev-x', 'title': 'PS9: Parent/Teacher Conferences',
         'child_name': None, 'start_time': '2026-11-02', 'end_time': None}]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def test_no_or_wrong_key_is_a_404(client, monkeypatch):
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: _db(ROWS))
    assert client.get('/admin/correct-event-date?user=fam@example.com').status_code == 404
    assert client.get('/admin/correct-event-date?key=no&user=fam@example.com').status_code == 404


def test_title_search_lists_only_that_familys_rows(client, monkeypatch):
    db = _db(ROWS)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/correct-event-date?key={KEY}&user=fam@example.com&title=conferences')
    assert r.status_code == 200
    assert [m['event_id'] for m in r.get_json()['matches']] == ['ev-ps9']
    db.update_item_attribution_and_date.assert_not_called()


def test_dry_run_shows_the_change_and_writes_nothing(client, monkeypatch):
    db = _db(ROWS)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/correct-event-date?key={KEY}&user=fam@example.com'
                   '&event_id=ev-ps9&date=2026-11-05')
    body = r.get_json()
    assert body['before'] == '2026-11-02 16:00' and body['after'] == '2026-11-05 16:00'
    assert body['execute'] is False
    db.update_item_attribution_and_date.assert_not_called()


def test_execute_writes_the_day_and_keeps_the_clock(client, monkeypatch):
    db = _db(ROWS)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/correct-event-date?key={KEY}&user=fam@example.com'
                   '&event_id=ev-ps9&date=2026-11-05&execute=1')
    assert r.get_json()['written'] is True
    db.update_item_attribution_and_date.assert_called_once_with(
        'u-ps9', 'event', 'ev-ps9', new_date='2026-11-05 16:00')


def test_another_familys_event_id_is_not_found(client, monkeypatch):
    db = _db(ROWS)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/correct-event-date?key={KEY}&user=fam@example.com'
                   '&event_id=ev-x&date=2026-11-05&execute=1')
    assert r.status_code == 404
    db.update_item_attribution_and_date.assert_not_called()


def test_a_bad_date_is_refused(client, monkeypatch):
    db = _db(ROWS)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    r = client.get(f'/admin/correct-event-date?key={KEY}&user=fam@example.com'
                   '&event_id=ev-ps9&date=Nov%205&execute=1')
    assert r.status_code == 400
    db.update_item_attribution_and_date.assert_not_called()
