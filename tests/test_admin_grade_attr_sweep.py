"""/admin/grade-attr-sweep — retroactive grade-level attribution correction.

Applies the same rule as attribution_rules.apply_grade_level_attribution_veto to
STORED pending_events + action_items for a user (and household partners): a
program-LEVEL item (3K/4K/UPK/Pre-K/K/'Nth grade') mis-tagged to a sibling whose
grade contradicts the level moves to the ONE registered kid of that level, when
the tagged kid is absent from the source. Anchor: jpkafenbaum's "3K registration"
rows tagged Spencer(-3)/Mason(K) -> Julian(-2, the only 3K-age kid).

Key-gated (404 on missing/wrong key). Dry-run changes nothing. Execute applies +
logs an attribution_corrections row per move.
"""
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    uid = 'uid-jp'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'jp@x.com', 'g', 'America/New_York'))
        conn.commit()
    # jp's roster: Julian -2 (3K age), Mason 0 (K), Spencer -3 (not enrolled).
    db.add_child(uid, 'Julian', grade=-2)
    db.add_child(uid, 'Mason', grade=0)
    db.add_child(uid, 'Spencer', grade=-3)

    def _ev(eid, title, child, subj):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events (event_id, user_id, title, "
                "start_time, child_name, source_subject, source_email_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (eid, uid, title, '2026-07-15 00:00:00', child, subj, 'gm1'))
            conn.commit()

    def _ac(iid, task, child, subj):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, child_name, "
                "source_subject, source_email_id) VALUES (?,?,?,?,?,?)",
                (iid, uid, task, child, subj, 'gm2'))
            conn.commit()

    # The two real jp shapes: 3K items tagged the wrong kid. Source subjects
    # name NO kid, so the veto moves them to Julian.
    _ev('e-3k-spencer',
        "Gather required documents for Spencer's 3K registration appointment",
        'Spencer', "Summer registration for 3K seat at East 57th Street")
    _ac('a-3k-mason',
        "Schedule and attend the East 57th Street 3K registration appointment",
        'Mason', "East 57th 3K Acceptance")
    # A non-level item -> untouched.
    _ev('e-swim', "Private swim lesson at Imagine", 'Mason',
        "Imagine Swimming: enrollment confirmation")
    # A 3K item already tagged Julian -> untouched (no contradiction).
    _ev('e-3k-julian', "3K packet due", 'Julian', "3K reminder")
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _kid(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT child_name FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return r['child_name'] if r else None


# ----- auth -----

def test_404_without_key(client):
    assert client.get(
        '/admin/grade-attr-sweep?user=jp@x.com').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/grade-attr-sweep?key=wrong&user=jp@x.com').status_code == 404


# ----- dry run -----

def test_dry_finds_the_two_3k_moves(client, admin_key):
    r = client.get(f'/admin/grade-attr-sweep?key={admin_key}&user=jp@x.com')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    assert body['correction_source'] == 'grade_level_veto'
    by_id = {row['id']: row for row in body['moves']}
    assert set(by_id) == {'e-3k-spencer', 'a-3k-mason'}
    assert by_id['e-3k-spencer']['before_kid'] == 'Spencer'
    assert by_id['e-3k-spencer']['after_kid'] == 'Julian'
    assert by_id['a-3k-mason']['before_kid'] == 'Mason'
    assert by_id['a-3k-mason']['after_kid'] == 'Julian'
    assert body['proposed_moves'] == 2
    # Each move carries source-name-absence evidence.
    ev = by_id['e-3k-spencer']['evidence']
    assert ev['from_kid_named_in_source'] is False
    assert 'ABSENT' in ev['note']
    assert ev['source_subject_checked'] == \
        "Summer registration for 3K seat at East 57th Street"
    # The event title carried the invented "Spencer's" -> rewritten to Julian's.
    ev_move = by_id['e-3k-spencer']
    assert ev_move['title_rewritten'] is True
    assert "Spencer" in ev_move['title_before']
    assert "Spencer" not in ev_move['title_after']
    assert "Julian's 3K registration" in ev_move['title_after']
    # The action task named no kid -> title not rewritten.
    assert by_id['a-3k-mason']['title_rewritten'] is False


def test_dry_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/grade-attr-sweep?key={admin_key}&user=jp@x.com')
    assert _kid(db_path, 'pending_events', 'event_id', 'e-3k-spencer') == 'Spencer'
    assert _kid(db_path, 'action_items', 'item_id', 'a-3k-mason') == 'Mason'


# ----- execute -----

def test_execute_applies_and_logs(client, admin_key, seeded_db):
    db_path, uid = seeded_db
    r = client.get(
        f'/admin/grade-attr-sweep?key={admin_key}&user=jp@x.com&execute=1')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['execute'] is True
    assert body['applied'] == 2
    # Rows moved to Julian.
    assert _kid(db_path, 'pending_events', 'event_id', 'e-3k-spencer') == 'Julian'
    assert _kid(db_path, 'action_items', 'item_id', 'a-3k-mason') == 'Julian'
    # The rewritten title is PERSISTED (pill + text agree in storage).
    from database import Database as _DB
    with _DB(db_path)._connection() as _c:
        _c.row_factory = sqlite3.Row
        _t = _c.execute(
            "SELECT title FROM pending_events WHERE event_id=?",
            ('e-3k-spencer',)).fetchone()['title']
    assert "Spencer" not in _t
    assert "Julian's 3K registration" in _t
    # Untouched rows unchanged.
    assert _kid(db_path, 'pending_events', 'event_id', 'e-swim') == 'Mason'
    assert _kid(db_path, 'pending_events', 'event_id', 'e-3k-julian') == 'Julian'
    # attribution_corrections logged one row per move, source-tagged.
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM attribution_corrections WHERE user_id=? "
            "ORDER BY item_id", (uid,)).fetchall()
    assert len(rows) == 2
    by_item = {r['item_id']: r for r in rows}
    assert by_item['e-3k-spencer']['field_changed'] == 'child_name'
    assert by_item['e-3k-spencer']['from_value'] == 'Spencer'
    assert by_item['e-3k-spencer']['to_value'] == 'Julian'
    assert by_item['a-3k-mason']['from_value'] == 'Mason'
    assert by_item['a-3k-mason']['to_value'] == 'Julian'
