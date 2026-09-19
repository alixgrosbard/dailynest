"""/admin/door-kid-restamp — fleet cleanup of old guessed kid names.

Same door as parse time (clue_attribution.apply_to_item + teacher-memory
quotes). Dry-run by default and a genuine no-op. Execute stamps
kid_write_source='machine' on every row it changes. A row a parent fixed
herself (kid_write_source='user') is never touched. A parser-asserted
genuine Family stays. Missing sender quotes fail open.

Also pins the parent-edit stamping: tap-to-correct, Coming Up edit (kid
change only), and the SMS kid reply all write kid_write_source='user'.

Postgres parity for the kid_write_source column itself is enforced by
tests/test_schema_drift.py (SQLite column without a migration fails
there), plus an explicit revision-chain check here.
"""
import json
import os
import sqlite3
import sys
import tempfile
import uuid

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


def _ev(db, uid, eid, title, child, desc='', subj='', sender='',
        kid_write_source=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, description, start_time,
                child_name, source_subject, source_sender, kid_write_source)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (eid, uid, title, desc, '2027-09-08 17:00:00', child, subj,
             sender, kid_write_source))
        conn.commit()


def _ac(db, uid, iid, task, child, kid_write_source=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline,
                kid_write_source)
               VALUES (?,?,?,?,?,?)""",
            (iid, uid, task, child, '2027-09-01', kid_write_source))
        conn.commit()


def _row(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT child_name, door_kid_source, kid_write_source "
            f"FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return dict(r) if r else None


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)

    # Household 1 — the founder-shaped picnic golden (Lucie Pre-K, Jack 1st).
    alix = 'uid-alix'
    _mk_user(db, alix, 'alix-restamp@x.com')
    db.add_child(alix, 'Lucie', grade=-1)
    db.add_child(alix, 'Jack', grade=1)
    # Picnic golden: stored-row shape (title + description + current guess).
    _ev(db, alix, 'picnic', 'Welcome Picnic', 'Unknown',
        desc='Dear Pre-K and Kindergarten Families, Tuesday September 8 '
             '5-6:30pm at Sheep Meadow',
        sender='ECFS Events <events@ecfs.org>')
    # Parent already fixed this one herself — must never be touched, even
    # though the door would blank it (no unique clue in the text).
    _ev(db, alix, 'userfix', 'Book fair volunteers needed', 'Jack',
        kid_write_source='user')
    # Parser-asserted genuine Family (stored rows carry no model raw, so
    # the door fail-opens to keep Family).
    _ev(db, alix, 'family', 'Family potluck in the park', 'Family')
    # Stuck guess with no unique clue -> door blanks it.
    _ac(db, alix, 'noclue', 'Return the permission slip', 'Jack')

    # Household 2 — the Sawyer golden (Meg-shaped).
    meg = 'uid-meg'
    _mk_user(db, meg, 'meg-restamp@x.com')
    db.add_child(meg, 'Charlie', grade=3)
    db.add_child(meg, 'Louie', grade=0)
    db.add_child(meg, 'Eddie', grade=6)
    _ac(db, meg, 'sawyer',
        'Register Charlie and/or Louie for ECFS fall after school programs '
        'through Sawyer', 'Eddie')

    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, extra=''):
    r = client.get(f'/admin/door-kid-restamp?key={admin_key}{extra}')
    assert r.status_code == 200, r.data
    return json.loads(r.data)


def test_404_without_key(client):
    assert client.get(
        '/admin/door-kid-restamp?user=all').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/door-kid-restamp?key=wrong&user=all').status_code == 404


def test_400_without_user(client, admin_key):
    assert client.get(
        f'/admin/door-kid-restamp?key={admin_key}').status_code == 400


def test_dry_run_proposes_and_changes_nothing(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&user=alix-restamp@x.com')
    assert body['dry_run'] is True
    rep = body['reports'][0]
    by_id = {r['id']: r for r in rep['rows']}

    # Picnic golden: grade band uniquely names Lucie.
    assert by_id['picnic']['before'] == 'Unknown'
    assert by_id['picnic']['after'] == 'Lucie'
    assert by_id['picnic']['door_source'] == 'clue_grade'

    # No-clue stuck guess proposed as a blank.
    assert by_id['noclue']['before'] == 'Jack'
    assert by_id['noclue']['after'] == ''

    # Parent-fixed row skipped, genuine Family not in the diff.
    assert 'userfix' not in by_id
    assert 'family' not in by_id
    assert rep['skipped_because_user'] == 1

    # And the DB is byte-identical: nothing was written.
    assert _row(seeded_db, 'pending_events', 'event_id', 'picnic') == {
        'child_name': 'Unknown', 'door_kid_source': None,
        'kid_write_source': None}
    assert _row(seeded_db, 'action_items', 'item_id', 'noclue') == {
        'child_name': 'Jack', 'door_kid_source': None,
        'kid_write_source': None}
    assert _row(seeded_db, 'pending_events', 'event_id', 'userfix') == {
        'child_name': 'Jack', 'door_kid_source': None,
        'kid_write_source': 'user'}


def test_sawyer_golden_dry_run(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&user=meg-restamp@x.com')
    rep = body['reports'][0]
    sawyer = next(r for r in rep['rows'] if r['id'] == 'sawyer')
    assert sawyer['before'] == 'Eddie'
    assert sawyer['after'] == 'Charlie,Louie'
    assert 'Eddie' not in sawyer['after']
    # Dry: stored row untouched.
    assert _row(seeded_db, 'action_items', 'item_id', 'sawyer')[
        'child_name'] == 'Eddie'


def test_execute_stamps_machine_and_touches_only_changed_rows(
        client, admin_key, seeded_db):
    body = _get(client, admin_key, '&user=alix-restamp@x.com&execute=1')
    assert body['execute'] is True
    assert body['dry_run'] is False

    picnic = _row(seeded_db, 'pending_events', 'event_id', 'picnic')
    assert picnic == {'child_name': 'Lucie', 'door_kid_source': 'clue_grade',
                      'kid_write_source': 'machine'}

    noclue = _row(seeded_db, 'action_items', 'item_id', 'noclue')
    assert noclue == {'child_name': '', 'door_kid_source': 'blank',
                      'kid_write_source': 'machine'}

    # The parent's fix survives, byte for byte.
    assert _row(seeded_db, 'pending_events', 'event_id', 'userfix') == {
        'child_name': 'Jack', 'door_kid_source': None,
        'kid_write_source': 'user'}

    # Genuine Family stays, and — untouched — carries NO machine stamp.
    assert _row(seeded_db, 'pending_events', 'event_id', 'family') == {
        'child_name': 'Family', 'door_kid_source': None,
        'kid_write_source': None}


def test_execute_is_idempotent(client, admin_key, seeded_db):
    _get(client, admin_key, '&user=alix-restamp@x.com&execute=1')
    body = _get(client, admin_key, '&user=alix-restamp@x.com&execute=1')
    # Second pass finds nothing left to change.
    assert body['reports'][0]['changed'] == 0


def test_user_all_paginates(client, admin_key, seeded_db):
    page1 = _get(client, admin_key, '&user=all&limit=1')
    assert page1['users_processed'] == 1
    assert page1['next_resume_after'] == 'alix-restamp@x.com'
    page2 = _get(client, admin_key,
                 f"&user=all&limit=1&resume_after={page1['next_resume_after']}")
    assert page2['users_processed'] == 1
    assert page2['reports'][0]['user'] == 'meg-restamp@x.com'


def test_missing_quotes_fail_open(client, admin_key, seeded_db):
    # The picnic row carries a source_sender with NO sender_kid_signals /
    # processed_emails behind it — the quotes lookup returns nothing and
    # the door still runs off the grade band without crashing.
    body = _get(client, admin_key, '&user=alix-restamp@x.com')
    rep = body['reports'][0]
    assert rep.get('errors') in (None, [])
    assert any(r['id'] == 'picnic' for r in rep['rows'])


def test_unknown_user_404(client, admin_key):
    assert client.get(
        f'/admin/door-kid-restamp?key={admin_key}&user=nobody@x.com'
    ).status_code == 404


# ---------------------------------------------------------------------------
# Parent edit paths stamp kid_write_source='user'
# ---------------------------------------------------------------------------

def _onboarded_user_with_event(temp_db):
    uid = temp_db.create_user('stamp@x.com', 'g-stamp', 'Stamp Tester')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    temp_db.add_child(uid, 'Charles', 'ECFS', '1st')
    temp_db.add_child(uid, 'Luca', 'ECFS', 'Pre-K')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id=eid, title='Closing assembly',
        start_time='2026-06-09', user_id=uid, child_name='Charles')
    return uid, eid


def _stamp_of(temp_db, table, idcol, idval):
    with temp_db._connection() as conn:
        r = conn.execute(
            f"SELECT child_name, kid_write_source FROM {table} "
            f"WHERE {idcol}=?", (idval,)).fetchone()
    return r


def test_tap_to_correct_stamps_user(app, temp_db):
    from flask import session
    from web_server import coming_up_correct_attribution
    uid, eid = _onboarded_user_with_event(temp_db)
    with app.test_request_context(
            f'/coming-up/event/{eid}/correct-attribution',
            method='POST', data={'new_child': 'Luca'}):
        session['user_id'] = uid
        body, status = coming_up_correct_attribution('event', eid)
    assert status == 200, body
    kid, stamp = _stamp_of(temp_db, 'pending_events', 'event_id', eid)
    assert kid == 'Luca'
    assert stamp == 'user'


def test_coming_up_edit_kid_change_stamps_user(app, temp_db):
    from flask import session
    from web_server import coming_up_edit
    uid, eid = _onboarded_user_with_event(temp_db)
    with app.test_request_context(
            f'/coming-up/event/{eid}/edit', method='POST',
            data={'title': 'Closing assembly', 'start_time': '2026-06-09',
                  'child_name': 'Luca'}):
        session['user_id'] = uid
        coming_up_edit('event', eid)
    kid, stamp = _stamp_of(temp_db, 'pending_events', 'event_id', eid)
    assert kid == 'Luca'
    assert stamp == 'user'


def test_coming_up_edit_title_only_does_not_stamp(app, temp_db):
    # Re-saving the form without changing the kid must NOT freeze a
    # machine guess as the parent's own claim.
    from flask import session
    from web_server import coming_up_edit
    uid, eid = _onboarded_user_with_event(temp_db)
    with app.test_request_context(
            f'/coming-up/event/{eid}/edit', method='POST',
            data={'title': 'Closing assembly (gym)',
                  'start_time': '2026-06-09', 'child_name': 'Charles'}):
        session['user_id'] = uid
        coming_up_edit('event', eid)
    kid, stamp = _stamp_of(temp_db, 'pending_events', 'event_id', eid)
    assert kid == 'Charles'
    assert stamp is None


def test_sms_kid_reply_stamps_user(temp_db):
    uid = temp_db.create_user('sms-stamp@x.com', 'g-sms-stamp', 'SMS')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id=eid, title='Swim practice', start_time='2026-06-09',
        user_id=uid, child_name='', source_email_id='sms-msg-1')
    n = temp_db.attribute_sms_items_to_kid(uid, 'sms-msg-1', 'Lucie')
    assert n == 1
    kid, stamp = _stamp_of(temp_db, 'pending_events', 'event_id', eid)
    assert kid == 'Lucie'
    assert stamp == 'user'


# ---------------------------------------------------------------------------
# Postgres parity — the column ships in Alembic 0034, not a second Python
# implementation (the deep parity net is tests/test_schema_drift.py).
# ---------------------------------------------------------------------------

def test_alembic_0034_carries_kid_write_source():
    root = os.path.join(os.path.dirname(__file__), '..')
    sql_path = os.path.join(root, 'migrations', 'sql',
                            '0034_kid_write_source.sql')
    with open(sql_path) as f:
        sql = f.read()
    assert 'ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS kid_write_source' in sql
    assert 'ALTER TABLE action_items ADD COLUMN IF NOT EXISTS kid_write_source' in sql
    ver_path = os.path.join(root, 'migrations', 'versions',
                            '0034_kid_write_source.py')
    with open(ver_path) as f:
        src = f.read()
    assert "revision: str = '0034'" in src
    assert "down_revision: Union[str, Sequence[str], None] = '0033'" in src
