"""/admin/repair-availability-deadlines — one-time backfill for the
availability-date-as-deadline defect (docs/handoffs/
AVAILABILITY_DATE_AS_DEADLINE_2026-07-30.md).

AVAILABILITY_DATE_SEMANTICS now protects NEW mail at parse time. This tool
repairs the ~28 already-stored action_items rows across ~13 users whose
deadline was wrongly set to an availability/opening date before the fix
shipped.

The endpoint reuses claude_parser._deadline_is_availability_only -- the EXACT
comparator the parse-time backstop uses -- so it and the parser can never
disagree about what counts as availability-only. No second implementation
of the judgment call is tested here; these tests only prove the endpoint's
own plumbing: fetch, verdict routing, dry-run inertness, execute writes
(demote_action_dateless + task-text note + audit rows), fail-soft on
unfetchable sources, cap enforcement, and restore_action_date round-tripping.
"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


_TODAY = date.today()


def _d(n):
    return _TODAY + timedelta(days=n)


# The PUSD anchor date -- always computed relative to today (mistakes ledger
# M3: no literal calendar dates in fixtures).
AVAIL_DATE = _d(20)
OBLIGATION_DATE = _d(25)


def _md(dt):
    return f"{dt.strftime('%B')} {dt.day}"


AVAIL_SUBJECT = (f"Let's Get Ready for a Great School Year! Complete Your "
                 f"Annual Update Starting {_md(AVAIL_DATE)}th")
AVAIL_BODY = (
    "Hello families,\n\n"
    "The PUSD Annual Update is available in your Infinite Campus Parent "
    f"Portal starting {_md(AVAIL_DATE)}th at 9:00 AM. Please complete it "
    "when you have a chance.\n\nThank you!"
)

OBLIGATION_SUBJECT = "Permission slip reminder"
OBLIGATION_BODY = (
    f"Please return the permission slip due by {_md(OBLIGATION_DATE)}. "
    "No late slips accepted."
)


# --------------------------------------------------------------------------
# Fake Gmail client -- exposes only what the endpoint calls:
# _get_email_details(message_id) -> {'subject':.., 'body':.., 'sender':..}
# --------------------------------------------------------------------------
class _FakeGmailClient:
    def __init__(self, store):
        self._store = store  # {gmail_id: {'subject':.., 'body':..}}

    def _get_email_details(self, message_id):
        if message_id == 'gm-explode':
            raise RuntimeError('simulated Gmail API error')
        m = self._store.get(message_id)
        if not m:
            return None
        return {
            'id': message_id,
            'subject': m.get('subject', ''),
            'sender': m.get('sender', 'school@piedmont.k12.ca.us'),
            'date': '',
            'body': m.get('body', ''),
        }


_GMAIL_STORE = {
    'gm-avail': {'subject': AVAIL_SUBJECT, 'body': AVAIL_BODY},
    'gm-obligation': {'subject': OBLIGATION_SUBJECT, 'body': OBLIGATION_BODY},
}


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------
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
            "INSERT INTO users (id, email, google_id, timezone) "
            "VALUES (?,?,?,?)",
            (uid, email, 'g-' + uid, 'America/New_York'))
        conn.commit()


def _ac(db, uid, iid, task, deadline, gm, dismissed=False, done=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "source_email_id, dismissed_at, done) VALUES (?,?,?,?,?,?,?)",
            (iid, uid, task, deadline, gm,
             '2026-01-01 00:00:00' if dismissed else None,
             1 if done else 0))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    """One account: the availability anchor, an obligation-language row, an
    already-tagged row, an unfetchable row (missing source_email_id), a row
    whose gmail fetch raises, a dismissed row (out of scope), and a done row
    (out of scope)."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-lauren'
    _mk_user(db, uid, 'lauren@x.com')

    _ac(db, uid, 'anchor-avail',
        'Complete the PUSD Annual Update in the Infinite Campus Parent Portal',
        AVAIL_DATE.isoformat(), gm='gm-avail')
    _ac(db, uid, 'real-obligation', 'Return the permission slip',
        OBLIGATION_DATE.isoformat(), gm='gm-obligation')
    _ac(db, uid, 'already-tagged',
        'Complete the Annual Update (available starting ' + _md(AVAIL_DATE) + ')',
        AVAIL_DATE.isoformat(), gm='gm-avail')
    _ac(db, uid, 'no-source', 'Some task with no source email',
        AVAIL_DATE.isoformat(), gm=None)
    _ac(db, uid, 'fetch-explodes', 'A task whose source email 500s',
        AVAIL_DATE.isoformat(), gm='gm-explode')
    _ac(db, uid, 'skip-dismissed', 'Dismissed task', AVAIL_DATE.isoformat(),
        gm='gm-avail', dismissed=True)
    _ac(db, uid, 'skip-done', 'Done task', AVAIL_DATE.isoformat(),
        gm='gm-avail', done=True)

    return db_path, uid


@pytest.fixture
def wired(seeded_db, admin_key, monkeypatch):
    """Reload web_server, wire the fake Gmail client through the SAME seam
    used elsewhere (auth.get_user_credentials + main._build_gmail_client_
    from_creds)."""
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True

    import auth
    import main
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: object())
    monkeypatch.setattr(
        main, '_build_gmail_client_from_creds',
        lambda creds: _FakeGmailClient(dict(_GMAIL_STORE)))

    return web_server.app.test_client()


def _get(client, admin_key, **kw):
    q = '&'.join(f'{k}={v}' for k, v in kw.items())
    r = client.get(f'/admin/repair-availability-deadlines?key={admin_key}&{q}')
    return r, json.loads(r.data)


def _stored(db_path, item_id):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT * FROM action_items WHERE item_id=?", (item_id,)
        ).fetchone()
    return dict(r) if r else None


def _by_id(bucket):
    return {row['item_id']: row for row in bucket}


# ----------------------------- auth ------------------------------------------

def test_404_without_key(wired):
    r = wired.get('/admin/repair-availability-deadlines?user=lauren@x.com&dry=1')
    assert r.status_code == 404


def test_404_with_wrong_key(wired):
    r = wired.get(
        '/admin/repair-availability-deadlines?key=nope&user=lauren@x.com&dry=1')
    assert r.status_code == 404


def test_404_when_admin_key_env_unset(wired, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    r = wired.get(
        '/admin/repair-availability-deadlines?key=&user=lauren@x.com&dry=1')
    assert r.status_code == 404


def test_404_unknown_user(wired, admin_key):
    r, _ = _get(wired, admin_key, user='nobody@x.com', dry=1)
    assert r.status_code == 404


# ------------------------- param validation -----------------------------------

def test_400_without_user_or_all_users(wired, admin_key):
    r, _ = _get(wired, admin_key, dry=1)
    assert r.status_code == 400


def test_400_with_neither_dry_nor_execute(wired, admin_key):
    r, body = _get(wired, admin_key, user='lauren@x.com')
    assert r.status_code == 400
    assert 'dry' in body['error'] or 'execute' in body['error']


def test_400_user_and_all_users_together(wired, admin_key):
    r, _ = _get(wired, admin_key, user='lauren@x.com', all_users=1, dry=1)
    assert r.status_code == 400


# ----------------------------- verdict routing --------------------------------

def test_availability_only_row_is_detected(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    got = _by_id(body['availability_only'])
    assert 'anchor-avail' in got
    row = got['anchor-avail']
    assert row['deadline'] == AVAIL_DATE.isoformat()
    assert 'available' in row['availability_note'].lower()
    assert row['frames'], 'dry-run row must carry a matched text frame'


def test_obligation_language_row_is_left_alone(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    got = _by_id(body['has_obligation_language'])
    assert 'real-obligation' in got
    assert got['real-obligation'].get('abstain_reason')


def test_already_tagged_row_is_its_own_bucket(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    got = _by_id(body['already_availability_tagged'])
    assert 'already-tagged' in got


def test_missing_source_email_id_is_unfetchable(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    got = _by_id(body['source_unfetchable'])
    assert 'no-source' in got
    assert got['no-source']['error']


def test_gmail_fetch_error_is_unfetchable_not_dropped(wired, admin_key):
    """A row whose fetch raises must be REPORTED, never silently skipped."""
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    got = _by_id(body['source_unfetchable'])
    assert 'fetch-explodes' in got
    assert got['fetch-explodes']['error']
    total_seen = (len(body['availability_only'])
                  + len(body['has_obligation_language'])
                  + len(body['already_availability_tagged'])
                  + len(body['source_unfetchable']))
    assert total_seen == body['rows_examined']


def test_dismissed_row_never_appears(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    all_ids = (set(_by_id(body['availability_only']))
               | set(_by_id(body['has_obligation_language']))
               | set(_by_id(body['already_availability_tagged']))
               | set(_by_id(body['source_unfetchable'])))
    assert 'skip-dismissed' not in all_ids


def test_done_row_never_appears(wired, admin_key):
    _, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    all_ids = (set(_by_id(body['availability_only']))
               | set(_by_id(body['has_obligation_language']))
               | set(_by_id(body['already_availability_tagged']))
               | set(_by_id(body['source_unfetchable'])))
    assert 'skip-done' not in all_ids


# ----------------------------- dry run is inert -------------------------------

def test_dry_run_writes_zero_rows(wired, admin_key, seeded_db):
    """Assert against the real (temp-file) DB that nothing moved."""
    db_path, _ = seeded_db
    before = _stored(db_path, 'anchor-avail')
    r, body = _get(wired, admin_key, user='lauren@x.com', dry=1)
    assert r.status_code == 200
    assert body['dry_run'] is True
    assert body['applied'] == 0
    after = _stored(db_path, 'anchor-avail')
    assert before == after
    assert after['deadline'] == AVAIL_DATE.isoformat()


def test_dry_run_writes_no_audit_rows(wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(wired, admin_key, user='lauren@x.com', dry=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM editor_actions "
            "WHERE action='availability_deadline_repair'").fetchone()[0]
    assert n == 0


def test_fake_db_write_spy_confirms_no_writes_on_dry(wired, admin_key,
                                                      monkeypatch):
    """Fake-DB assertion per spec: patch demote_action_dateless with a spy
    that would fail the test if called during a dry run."""
    import database
    calls = []
    original = database.Database.demote_action_dateless

    def _spy(self, user_id, item_id):
        calls.append((user_id, item_id))
        return original(self, user_id, item_id)

    monkeypatch.setattr(database.Database, 'demote_action_dateless', _spy)
    _get(wired, admin_key, user='lauren@x.com', dry=1)
    assert calls == []


# ------------------------------ execute mode -----------------------------------

def test_execute_nulls_only_availability_only_rows(wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(wired, admin_key, user='lauren@x.com', execute=1)
    assert body['applied'] == 1
    anchor = _stored(db_path, 'anchor-avail')
    assert anchor['deadline'] is None
    assert anchor['demoted_deadline'] == AVAIL_DATE.isoformat()
    obligation = _stored(db_path, 'real-obligation')
    assert obligation['deadline'] == OBLIGATION_DATE.isoformat()
    assert obligation['demoted_deadline'] in (None, '')


def test_execute_appends_availability_note_to_task(wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(wired, admin_key, user='lauren@x.com', execute=1)
    anchor = _stored(db_path, 'anchor-avail')
    assert 'available starting' in anchor['task'].lower()
    assert 'Complete the PUSD Annual Update' in anchor['task']


def test_execute_leaves_already_tagged_row_untouched(wired, admin_key,
                                                      seeded_db):
    db_path, _ = seeded_db
    before = _stored(db_path, 'already-tagged')
    _get(wired, admin_key, user='lauren@x.com', execute=1)
    after = _stored(db_path, 'already-tagged')
    assert before == after
    assert after['deadline'] == AVAIL_DATE.isoformat()


def test_execute_logs_editor_action_with_repair_tool_origin_stamp(
        wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(wired, admin_key, user='lauren@x.com', execute=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM editor_actions "
            "WHERE action='availability_deadline_repair'").fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row['item_id'] == 'anchor-avail'
    assert row['from_value'] == AVAIL_DATE.isoformat()
    assert row['to_value'] is None
    assert row['reason_class'] == 'availability_date_repair_tool'


def test_execute_logs_quality_event(wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(wired, admin_key, user='lauren@x.com', execute=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM digest_quality_events "
            "WHERE kind='auto_fixed' AND detail='availability_deadline_repair'"
        ).fetchone()[0]
    assert n == 1


def test_execute_is_idempotent(wired, admin_key):
    _get(wired, admin_key, user='lauren@x.com', execute=1)
    _, second = _get(wired, admin_key, user='lauren@x.com', dry=1)
    # The just-nulled row no longer has a deadline, so it drops out of scope
    # entirely on the next scan.
    assert 'anchor-avail' not in _by_id(second['availability_only'])
    assert 'anchor-avail' not in _by_id(second['has_obligation_language'])


# -------------------------- restore round-trip ---------------------------------

def test_restore_action_date_undoes_an_execute(wired, admin_key, seeded_db):
    db_path, _ = seeded_db
    r, body = _get(wired, admin_key, user='lauren@x.com', execute=1)
    assert body['applied'] == 1
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        uid = conn.execute(
            "SELECT user_id FROM action_items WHERE item_id='anchor-avail'"
        ).fetchone()['user_id']
    ok = db.restore_action_date(uid, 'anchor-avail')
    assert ok is True
    restored = _stored(db_path, 'anchor-avail')
    assert restored['deadline'] == AVAIL_DATE.isoformat()
    assert restored['demoted_deadline'] in (None, '')


# ----------------------------- fleet scope -------------------------------------

def test_all_users_scans_every_account(wired, admin_key, seeded_db):
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    _mk_user(db, 'uid-second', 'second@x.com')
    _ac(db, 'uid-second', 'second-avail',
        'Complete the Second District Update',
        AVAIL_DATE.isoformat(), gm='gm-avail')
    _, body = _get(wired, admin_key, all_users=1, dry=1)
    assert body['scope'] == 'all'
    assert body['users_scanned'] >= 2
    got = _by_id(body['availability_only'])
    assert 'anchor-avail' in got
    assert 'second-avail' in got


# ------------------------------ cap enforcement ---------------------------------

def test_cap_limits_rows_examined(wired, admin_key):
    r, body = _get(wired, admin_key, user='lauren@x.com', dry=1, cap=1)
    assert r.status_code == 200
    assert body['rows_examined'] == 1
    assert body['truncated'] is True
    assert body['not_processed_due_to_cap'] == body['total_eligible_rows'] - 1


def test_cap_over_hard_limit_refuses_without_override(wired, admin_key):
    r, body = _get(wired, admin_key, user='lauren@x.com', dry=1, cap=501)
    assert r.status_code == 400
    assert 'allow_large_cap' in body['error']


def test_cap_over_hard_limit_allowed_with_override(wired, admin_key):
    r, body = _get(wired, admin_key, user='lauren@x.com', dry=1, cap=501,
                   allow_large_cap=1)
    assert r.status_code == 200
    assert body['cap'] == 501


def test_over_cap_refuses_to_write_the_skipped_rows(wired, admin_key,
                                                     seeded_db):
    """With cap=1, rows queried in item_id order put 'already-tagged' first
    (alphabetically ahead of 'anchor-avail') -- confirm the row that WOULD be
    nulled ('anchor-avail') is never even examined, let alone written,
    because the cap stopped the scan before reaching it."""
    db_path, _ = seeded_db
    r, body = _get(wired, admin_key, user='lauren@x.com', execute=1, cap=1)
    assert r.status_code == 200
    assert body['rows_examined'] == 1
    assert body['applied'] == 0
    anchor = _stored(db_path, 'anchor-avail')
    assert anchor['deadline'] == AVAIL_DATE.isoformat()
