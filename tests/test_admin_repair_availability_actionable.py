"""/admin/repair-availability-actionable — recover the action items the pre-fix
apply_availability_deadline_guard SILENTLY DELETED.

THE CASUALTY CLASS: the guard nulled an action's deadline without forcing
parent_actionable = 1. A DATED action renders whatever its parent_actionable
value; an UNDATED one renders only if todo_promotion.on_your_list_member passes
it, which requires parent_actionable == '1'. So every row it touched with
parent_actionable NULL stopped rendering -- not dismissed, not hidden, not in
the recoverable Hidden footer, not in any count. The code fix (main 499a631)
protects new mail; this endpoint recovers the 11 already-broken rows.

Covers: key-gate, the 11 restored, both marker branches, every exclusion
(deliberate 0 / dismissed / done / hidden / dated / no-availability-marker),
dry-run persists nothing, idempotency, and the write-time guard re-check
winning a race against a concurrent change.

NO REAL CUSTOMER TEXT IN THIS FILE. The prod casualties name real children;
these fixtures reproduce the two task SHAPES the guard produces, not the rows.
"""
import importlib
import os
import tempfile
import uuid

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


def _mk_action(db, uid, task, **kw):
    aid = str(uuid.uuid4())
    db.add_action_item(item_id=aid, task=task, user_id=uid,
                       deadline=kw.pop('deadline', None), item_type='action',
                       source_email_id=kw.pop('source_email_id', aid), **kw)
    return aid


def _pa(db, item_id):
    with db._connection() as conn:
        row = conn.execute(
            "SELECT parent_actionable FROM action_items WHERE item_id = ?",
            (item_id,)).fetchone()
    return None if row is None else row[0]


# The two shapes the guard leaves behind. Branch A: the guard appended its own
# parenthetical. Branch B: the task ALREADY contained the word "available", so
# the guard's `if 'available' not in task.lower()` check suppressed the note and
# the strip left no fingerprint at all -- which is why the tighter
# "(available starting" predicate is not sufficient on its own.
NOTE_APPENDED = [
    'Download the field-trip app (available starting June 17)',
    'Read the full camp info document (available starting July 2)',
    'Obtain a graphing calculator for physics (available starting August 9)',
    'Visit the photo gallery to view and order (available starting May 3)',
    'Log in to the bowling account and upgrade (available starting June 1)',
    'Reply to the club to book a tennis lesson slot '
    '(available starting April 12)',
    'Confirm the tutoring session (available starting September 6)',
    'Decide on a theme and entertainment for the party '
    '(available starting October 4)',
]
WORD_ONLY = [
    'Wait for the coordinator to send available dates',
    'If interested in a read-aloud, sign up when slots are available',
    'Shop the final sale while sizes are still available',
]
ELEVEN = NOTE_APPENDED + WORD_ONLY


@pytest.fixture
def seeded(db_path):
    """11 casualties + one row for every exclusion the endpoint must respect."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-avail-1'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            (uid, 'founder@example.com', 'g-avail-1', 'America/New_York'))
        conn.commit()

    casualties = [_mk_action(db, uid, t) for t in ELEVEN]

    # --- exclusions ---
    # deliberate 0: somebody DECIDED this is not for the parent. Never overwrite.
    deliberate_zero = _mk_action(
        db, uid, 'Newsletter archive (available starting July 31)')
    with db._connection() as c:
        c.execute("UPDATE action_items SET parent_actionable = 0 "
                  "WHERE item_id = ?", (deliberate_zero,))
        c.commit()
    # already repaired / already 1
    already_one = _mk_action(
        db, uid, 'Order lunch forms (available starting July 31)')
    with db._connection() as c:
        c.execute("UPDATE action_items SET parent_actionable = 1 "
                  "WHERE item_id = ?", (already_one,))
        c.commit()
    dismissed = _mk_action(
        db, uid, 'Ignore this one (available starting July 31)')
    db.dismiss_action_item(uid, dismissed)
    done = _mk_action(
        db, uid, 'Already handled (available starting July 31)')
    with db._connection() as c:
        c.execute("UPDATE action_items SET done = 1 WHERE item_id = ?", (done,))
        c.commit()
    hidden = _mk_action(
        db, uid, 'Promo blast (available starting July 31)')
    db.mark_action_hidden(uid, hidden, reason='marketing_sender')
    # dated -> renders already, needs nothing
    dated = _mk_action(db, uid, 'Turn in the form (available starting July 31)',
                       deadline='2026-09-01')
    # undated + NULL but NO availability marker: this is the fleet's other ~322
    # unclassified rows. SCOPE DISCIPLINE -- must not be touched.
    other_undated = _mk_action(db, uid, 'Order the class photo package')

    return {
        'db_path': db_path, 'uid': uid, 'casualties': casualties,
        'deliberate_zero': deliberate_zero, 'already_one': already_one,
        'dismissed': dismissed, 'done': done, 'hidden': hidden,
        'dated': dated, 'other_undated': other_undated,
    }


@pytest.fixture
def client(seeded, admin_key):
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


URL = '/admin/repair-availability-actionable'


# ----- key gate (fail closed) -----

def test_404_without_key(client):
    assert client.get(URL).status_code == 404


def test_404_wrong_key(client):
    assert client.get(f'{URL}?key=nope').status_code == 404


def test_404_when_admin_key_env_is_unset(client, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get(f'{URL}?key=').status_code == 404


# ----- the population -----

def test_dry_run_finds_exactly_the_eleven(client, admin_key, seeded):
    r = client.get(f'{URL}?key={admin_key}')
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert body['candidates'] == 11
    assert {row['item_id'] for row in body['rows']} == set(seeded['casualties'])
    assert all(row['will_repair'] for row in body['rows'])


def test_dry_run_persists_nothing(client, admin_key, seeded):
    from database import Database
    client.get(f'{URL}?key={admin_key}')
    db = Database(seeded['db_path'])
    for aid in seeded['casualties']:
        assert _pa(db, aid) is None


def test_execute_restores_all_eleven(client, admin_key, seeded):
    from database import Database
    r = client.get(f'{URL}?key={admin_key}&execute=1')
    assert r.status_code == 200
    body = r.get_json()
    assert body['repaired'] == 11
    assert body['refused_by_write_guard'] == 0
    assert body['errors'] == 0
    db = Database(seeded['db_path'])
    for aid in seeded['casualties']:
        assert _pa(db, aid) == 1


def test_restored_rows_now_pass_on_your_list_member(client, admin_key, seeded):
    """The whole point: the repaired row renders again. Assert against the real
    render gate, not a proxy for it."""
    from database import Database
    from todo_promotion import on_your_list_member
    db = Database(seeded['db_path'])
    aid = seeded['casualties'][0]
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        before = dict(conn.execute(
            "SELECT * FROM action_items WHERE item_id = ?", (aid,)).fetchone())
    assert on_your_list_member(before) is False

    client.get(f'{URL}?key={admin_key}&execute=1')
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        after = dict(conn.execute(
            "SELECT * FROM action_items WHERE item_id = ?", (aid,)).fetchone())
    assert on_your_list_member(after) is True


def test_both_marker_branches_are_reported(client, admin_key):
    r = client.get(f'{URL}?key={admin_key}')
    body = r.get_json()
    assert body['by_marker']['availability_note_appended'] == len(NOTE_APPENDED)
    assert body['by_marker']['available_word_only'] == len(WORD_ONLY)


def test_word_only_branch_is_repaired_too(client, admin_key, seeded):
    """The tighter '(available starting' predicate would MISS these rows: the
    guard skips its note when the task already says 'available'."""
    from database import Database
    client.get(f'{URL}?key={admin_key}&execute=1')
    db = Database(seeded['db_path'])
    for aid in seeded['casualties'][len(NOTE_APPENDED):]:
        assert _pa(db, aid) == 1


# ----- exclusions -----

@pytest.mark.parametrize('key', ['deliberate_zero', 'dismissed', 'done',
                                 'hidden', 'dated', 'other_undated',
                                 'already_one'])
def test_excluded_rows_are_not_candidates(client, admin_key, seeded, key):
    body = client.get(f'{URL}?key={admin_key}').get_json()
    assert seeded[key] not in {row['item_id'] for row in body['rows']}


def test_deliberate_zero_is_never_overwritten(client, admin_key, seeded):
    from database import Database
    client.get(f'{URL}?key={admin_key}&execute=1')
    assert _pa(Database(seeded['db_path']), seeded['deliberate_zero']) == 0


@pytest.mark.parametrize('key', ['dismissed', 'done', 'hidden', 'dated',
                                 'other_undated'])
def test_excluded_rows_stay_untouched_after_execute(client, admin_key,
                                                    seeded, key):
    from database import Database
    client.get(f'{URL}?key={admin_key}&execute=1')
    assert _pa(Database(seeded['db_path']), seeded[key]) is None


# ----- idempotency -----

def test_second_execute_writes_nothing(client, admin_key, seeded):
    first = client.get(f'{URL}?key={admin_key}&execute=1').get_json()
    assert first['repaired'] == 11
    second = client.get(f'{URL}?key={admin_key}&execute=1').get_json()
    assert second['candidates'] == 0
    assert second['repaired'] == 0
    assert second['rows'] == []


def test_execute_logs_one_editor_action_per_repair(client, admin_key, seeded):
    from database import Database
    client.get(f'{URL}?key={admin_key}&execute=1')
    db = Database(seeded['db_path'])
    with db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM editor_actions "
            "WHERE action = 'availability_actionable_repair'").fetchone()[0]
    assert n == 11


# ----- scoping / bounds -----

def test_scope_to_one_user(client, admin_key, seeded):
    body = client.get(f'{URL}?key={admin_key}&user=founder@example.com').get_json()
    assert body['candidates'] == 11


def test_unknown_user_404s(client, admin_key):
    assert client.get(f'{URL}?key={admin_key}&user=nobody@example.com'
                      ).status_code == 404


def test_limit_is_honored_and_truncation_is_reported(client, admin_key):
    body = client.get(f'{URL}?key={admin_key}&limit=5').get_json()
    assert body['candidates'] == 5
    assert body['truncated'] is True
    assert 'truncated_note' in body


def test_limit_is_hard_capped(client, admin_key):
    body = client.get(f'{URL}?key={admin_key}&limit=99999').get_json()
    assert body['limit'] == 500


# ----- the write-time guard, tested on the DB method itself -----

def test_write_guard_refuses_a_row_that_changed_after_selection(seeded):
    """A concurrent change must win the race. The guards live inside the
    UPDATE's own WHERE, not only in the caller's pre-filter."""
    from database import Database
    db = Database(seeded['db_path'])
    uid = seeded['uid']

    dismissed_late = seeded['casualties'][0]
    db.dismiss_action_item(uid, dismissed_late)
    assert db.repair_availability_actionable(uid, dismissed_late) is False
    assert _pa(db, dismissed_late) is None

    hidden_late = seeded['casualties'][1]
    db.mark_action_hidden(uid, hidden_late, reason='marketing_sender')
    assert db.repair_availability_actionable(uid, hidden_late) is False
    assert _pa(db, hidden_late) is None

    done_late = seeded['casualties'][2]
    with db._connection() as c:
        c.execute("UPDATE action_items SET done = 1 WHERE item_id = ?",
                  (done_late,))
        c.commit()
    assert db.repair_availability_actionable(uid, done_late) is False
    assert _pa(db, done_late) is None

    classified_late = seeded['casualties'][3]
    with db._connection() as c:
        c.execute("UPDATE action_items SET parent_actionable = 0 "
                  "WHERE item_id = ?", (classified_late,))
        c.commit()
    assert db.repair_availability_actionable(uid, classified_late) is False
    assert _pa(db, classified_late) == 0

    redated_late = seeded['casualties'][4]
    with db._connection() as c:
        c.execute("UPDATE action_items SET deadline = '2026-12-01' "
                  "WHERE item_id = ?", (redated_late,))
        c.commit()
    assert db.repair_availability_actionable(uid, redated_late) is False
    assert _pa(db, redated_late) is None


def test_write_guard_scopes_to_the_owning_user(seeded):
    from database import Database
    db = Database(seeded['db_path'])
    aid = seeded['casualties'][0]
    assert db.repair_availability_actionable('some-other-uid', aid) is False
    assert _pa(db, aid) is None


def test_db_method_is_idempotent(seeded):
    from database import Database
    db = Database(seeded['db_path'])
    aid = seeded['casualties'][0]
    assert db.repair_availability_actionable(seeded['uid'], aid) is True
    assert db.repair_availability_actionable(seeded['uid'], aid) is False
    assert _pa(db, aid) == 1
