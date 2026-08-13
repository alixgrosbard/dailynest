"""/admin/clue-cleanup — Meg/Becky drawer retro (reattribute / hide / unlabel).

Dry-run by default. Fail-closed on a missing/wrong ADMIN_KEY (404).
Execute reattributes Sawyer-class rows, hides catalog/adult recoverably,
unlabels GYFL-on-Millie. Fencing is not touched.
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


def _mk_user(db, uid, email):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, email, 'g-' + uid, 'America/New_York'))
        conn.commit()


def _ev(db, uid, eid, title, child, desc='', subj=''):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, description, start_time,
                child_name, source_subject)
               VALUES (?,?,?,?,?,?,?)""",
            (eid, uid, title, desc, '2027-09-08 17:00:00', child, subj))
        conn.commit()


def _ac(db, uid, iid, task, child):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline)
               VALUES (?,?,?,?,?)""",
            (iid, uid, task, child, '2027-09-01'))
        conn.commit()


def _kid(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT child_name, hidden_at, hidden_reason FROM {table} "
            f"WHERE {idcol}=?", (idval,)).fetchone()
    return dict(r) if r else None


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)

    meg = 'uid-meg'
    _mk_user(db, meg, 'meg.murphy07@gmail.com')
    db.add_child(meg, 'Charlie', grade=3)
    db.add_child(meg, 'Louie', grade=0)
    db.add_child(meg, 'Eddie', grade=6)
    _ac(db, meg, 'sawyer',
        'Register Charlie and/or Louie for ECFS fall after school programs '
        'through Sawyer', 'Eddie')
    _ev(db, meg, 'nory',
        'NORY Explorers Week 3 (Boston & NYC)', 'Family')
    _ev(db, meg, 'raebo',
        "Raebo's Rooftop Bar & Grille Summerfest 2.0", 'Eddie')
    _ev(db, meg, 'magnus',
        'Magnus Health physical for Edward', 'Eddie')

    becky = 'uid-becky'
    _mk_user(db, becky, 'beckykatzdavis@gmail.com')
    db.add_child(becky, 'Oliver')
    db.add_child(becky, 'Millie')
    db.add_child(becky, 'Vivi')
    _ev(db, becky, 'gyfl', 'GYFL Flag Football - Week 1', 'Millie')
    _ev(db, becky, 'fencing',
        'Elite Chess & Sabre Fencing Summer Camp - Last Day', '')
    _ac(db, becky, 'atp',
        'Select ATP Camp session(s): Session 1 (6/24-6/28)', 'Unknown')
    _ac(db, becky, 'ms',
        'Morgan Stanley webinar: back to school', 'Unknown')

    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, extra=''):
    r = client.get(f'/admin/clue-cleanup?key={admin_key}{extra}')
    assert r.status_code == 200
    return json.loads(r.data)


def test_404_without_key(client):
    assert client.get(
        '/admin/clue-cleanup?user=both').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/clue-cleanup?key=wrong&user=both').status_code == 404


def test_400_without_user(client, admin_key):
    assert client.get(
        f'/admin/clue-cleanup?key={admin_key}').status_code == 400


def test_dry_run_proposes_and_changes_nothing(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&user=both')
    assert body['dry_run'] is True
    by_user = {r['user']: r for r in body['reports']}
    meg = by_user['meg.murphy07@gmail.com']
    becky = by_user['beckykatzdavis@gmail.com']

    sawyer = next(x for x in meg['rows_reattribute'] if x['id'] == 'sawyer')
    assert sawyer['before'] == 'Eddie'
    assert sawyer['after'] == 'Charlie,Louie'
    assert 'Eddie' not in sawyer['after']

    nory_ids = {x['id'] for x in meg['rows_hide']}
    assert 'nory' in nory_ids
    assert 'raebo' in nory_ids
    assert 'magnus' not in nory_ids

    unlabel_ids = {x['id'] for x in becky['rows_unlabel']}
    assert 'gyfl' in unlabel_ids
    hide_ids = {x['id'] for x in becky['rows_hide']}
    assert 'atp' in hide_ids
    assert 'ms' in hide_ids
    assert 'fencing' not in hide_ids
    assert 'fencing' not in unlabel_ids

    assert _kid(seeded_db, 'action_items', 'item_id', 'sawyer')['child_name'] == 'Eddie'
    assert _kid(seeded_db, 'pending_events', 'event_id', 'nory')['hidden_at'] is None
    assert _kid(seeded_db, 'pending_events', 'event_id', 'gyfl')['child_name'] == 'Millie'
    assert _kid(seeded_db, 'pending_events', 'event_id', 'fencing')['child_name'] == ''


def test_execute_applies(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&user=both&execute=1')
    assert body['execute'] is True
    assert body['dry_run'] is False

    sawyer = _kid(seeded_db, 'action_items', 'item_id', 'sawyer')
    assert sawyer['child_name'] == 'Charlie,Louie'
    assert sawyer['hidden_at'] is None

    nory = _kid(seeded_db, 'pending_events', 'event_id', 'nory')
    assert nory['hidden_at'] is not None
    assert nory['hidden_reason'] == 'family_noise'

    raebo = _kid(seeded_db, 'pending_events', 'event_id', 'raebo')
    assert raebo['hidden_at'] is not None

    magnus = _kid(seeded_db, 'pending_events', 'event_id', 'magnus')
    assert magnus['hidden_at'] is None
    assert magnus['child_name'] == 'Eddie'

    gyfl = _kid(seeded_db, 'pending_events', 'event_id', 'gyfl')
    assert gyfl['child_name'] == 'Unknown'
    assert gyfl['hidden_at'] is None

    fencing = _kid(seeded_db, 'pending_events', 'event_id', 'fencing')
    assert fencing['hidden_at'] is None
    assert fencing['child_name'] == ''

    atp = _kid(seeded_db, 'action_items', 'item_id', 'atp')
    assert atp['hidden_at'] is not None
    ms = _kid(seeded_db, 'action_items', 'item_id', 'ms')
    assert ms['hidden_at'] is not None


def test_picnic_grade_band_from_stored_description(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-alix'
    _mk_user(db, uid, 'picnic@x.com')
    db.add_child(uid, 'Lucie', grade=-1)
    db.add_child(uid, 'Jack', grade=1)
    _ev(db, uid, 'picnic', 'Welcome Picnic', 'Unknown',
        desc='Dear Pre-K and Kindergarten Families, Tue Sep 8 Sheep Meadow')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    r = c.get(f'/admin/clue-cleanup?key={admin_key}&user=picnic@x.com')
    body = json.loads(r.data)
    rows = body['reports'][0]['rows_reattribute']
    picnic = next(x for x in rows if x['id'] == 'picnic')
    assert picnic['after'] == 'Lucie'
    assert picnic['rule'] == 'clue_grade'
