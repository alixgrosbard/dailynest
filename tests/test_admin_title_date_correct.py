"""/admin/title-date-correct — repair a STORED date that contradicts an explicit
calendar date in the row's OWN title.

Anchor (founder spot-check 2026-07-28, allisonrothbart): an action item stored
with a deadline ~6 weeks out whose task text reads "...pack pajamas for camper
for Friday July 10th". The title is verbatim from the sender; our date was an
inference over a multi-date "Special Events Calendar" email, so the title wins.

The endpoint reuses claude_parser._title_date_contradiction — no second
detector — so its abstentions are inherited and asserted here end-to-end:
  * month-name RANGES ("July 6-10") abstain (a span names no single day);
  * bare hyphenated number pairs ("Ages 6-13", "Grades 4-6") abstain (read as
    month/day they fabricate a date out of a child's AGE);
  * year-bearing numeric and ISO forms still correct.

Every fixture date is computed from date.today(), never hardcoded: five
week-strip tests pinned to a literal calendar day went red when that week
passed and blocked another session's deploy (mistakes ledger M3).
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


# The wrong date we stored (well in the future, so it is in an upcoming digest).
STORED_D = _d(45)
STORED_EVENT = STORED_D.isoformat() + ' 09:30:00'
STORED_ACTION = STORED_D.isoformat()
# The date the title actually names (earlier than the stored one, later than the
# row's created_at — exactly the anchor's shape).
TITLE_D = _d(10)
CREATED = _d(-30).isoformat() + ' 12:00:00'
# Deliberately ancient created_at for the ABSTENTION fixtures. Read as month/day,
# "Ages 6-13" resolves to Jun 13 and "Grades 4-6" to Apr 6 — both of which the
# title-date-before-creation guard would swallow on a normal created_at, so the
# test would pass even with the abstention deleted. With an ancient created_at
# the ONLY thing that can save these rows is the abstention itself. (Verified by
# negative control: deleting either abstention turns these tests red.)
_ANCIENT = '2020-01-01 12:00:00'


def _md(dt):
    """'August 8' — the month-name form the anchor title uses."""
    return f"{dt.strftime('%B')} {dt.day}"


ANCHOR_TASK = (f"Plan and pack pajamas for camper for "
               f"{TITLE_D.strftime('%A')} {_md(TITLE_D)}th")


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


def _ev(db, uid, eid, title, start=STORED_EVENT, end=None, gm='gm-e',
        created=CREATED, hidden=False, dismissed=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, "
            "end_time, source_email_id, created_at, hidden_at, dismissed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (eid, uid, title, start, end, gm, created,
             created if hidden else None,
             created if dismissed else None))
        conn.commit()


def _ac(db, uid, iid, task, deadline=STORED_ACTION, gm='gm-a',
        created=CREATED, hidden=False, dismissed=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "source_email_id, created_at, hidden_at, dismissed_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (iid, uid, task, deadline, gm, created,
             created if hidden else None,
             created if dismissed else None))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    """One account carrying every shape: the anchor, both abstention classes,
    the year-bearing forms, and each skip bucket."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-allison'
    _mk_user(db, uid, 'allison@x.com')

    # ---- THE ANCHOR: title names a date, stored date contradicts it. --------
    _ac(db, uid, 'anchor-pajamas', ANCHOR_TASK, gm='gm-special-events-calendar')
    # Same class on the event table, with a time-of-day and an end_time.
    _ev(db, uid, 'anchor-event', f"Dress-up day {_md(TITLE_D)}",
        end=STORED_D.isoformat() + ' 15:00:00')

    # ---- ABSTAIN: month-name RANGE. Four days, no single one of them. -------
    _ac(db, uid, 'abstain-range',
        f"Register for Conservatory: Scene into Song ({TITLE_D.strftime('%B')} 6-10)",
        created=_ANCIENT)
    _ev(db, uid, 'abstain-range-ev',
        f"Book fair {TITLE_D.strftime('%b')} 12-16", created=_ANCIENT)

    # ---- ABSTAIN: bare hyphenated number pair (an AGE / a GRADE). ----------
    _ac(db, uid, 'abstain-ages', 'All-Sports Summer Camp ends (Ages 6-13)',
        created=_ANCIENT)
    _ev(db, uid, 'abstain-grades', 'Week 6 Session End (Grades 4-6)',
        created=_ANCIENT)

    # ---- Year-bearing forms must still correct. ----------------------------
    _ac(db, uid, 'year-num', f"Return the form due {TITLE_D.strftime('%m-%d-%Y')}")
    _ac(db, uid, 'year-iso', f"Concert on {TITLE_D.isoformat()}")

    # ---- Skip buckets ------------------------------------------------------
    _ac(db, uid, 'skip-dismissed', ANCHOR_TASK, dismissed=True)
    _ac(db, uid, 'skip-hidden', ANCHOR_TASK, hidden=True)
    # Title names a date already PAST when the row was stored -> the separate
    # unverifiable class; never corrected, only counted.
    _ac(db, uid, 'skip-before-creation',
        f"Field trip {_md(_d(-60))}", created=_d(-5).isoformat() + ' 12:00:00')
    # Stored date already in the past -> cannot reach an upcoming digest.
    _ac(db, uid, 'skip-stored-past', ANCHOR_TASK,
        deadline=_d(-3).isoformat(), created=_d(-90).isoformat() + ' 12:00:00')
    # No parseable stored date -> nothing to contradict.
    _ev(db, uid, 'skip-tbd', ANCHOR_TASK, start='TBD')
    # No date in the title at all -> untouched.
    _ac(db, uid, 'no-title-date', 'Sign the camp health form')

    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, **kw):
    q = '&'.join(f'{k}={v}' for k, v in kw.items())
    r = client.get(f'/admin/title-date-correct?key={admin_key}&{q}')
    return r, json.loads(r.data)


def _by_id(body):
    return {c['row_id']: c for c in (body.get('candidates') or [])}


def _stored(db_path, kind, rid):
    from database import Database
    db = Database(db_path)
    tbl, col, idc = (('pending_events', 'start_time', 'event_id')
                     if kind == 'event'
                     else ('action_items', 'deadline', 'item_id'))
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(f"SELECT {col} AS v FROM {tbl} WHERE {idc}=?",
                         (rid,)).fetchone()
    return r['v'] if r else None


# ----------------------------- auth ------------------------------------------

def test_404_without_key(client):
    assert client.get(
        '/admin/title-date-correct?user=allison@x.com').status_code == 404


def test_404_with_wrong_key(client):
    assert client.get(
        '/admin/title-date-correct?key=nope&user=allison@x.com'
    ).status_code == 404


def test_404_when_admin_key_env_unset(client, monkeypatch):
    """Fail closed: no ADMIN_KEY in the environment means no endpoint."""
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get(
        '/admin/title-date-correct?key=&user=allison@x.com').status_code == 404


def test_400_without_user(client, admin_key):
    r = client.get(f'/admin/title-date-correct?key={admin_key}')
    assert r.status_code == 400


def test_404_unknown_user(client, admin_key):
    r, _ = _get(client, admin_key, user='nobody@x.com')
    assert r.status_code == 404


# ----------------------------- the anchor ------------------------------------

def test_anchor_action_is_detected(client, admin_key):
    r, body = _get(client, admin_key, user='allison@x.com')
    assert r.status_code == 200
    c = _by_id(body)['anchor-pajamas']
    assert c['stored_date'] == STORED_D.isoformat()
    assert c['title_date'] == TITLE_D.isoformat()
    assert c['cue'] == 'md_name'
    assert c['kind'] == 'action'


def test_candidate_row_shows_everything_the_founder_must_eyeball(
        client, admin_key):
    _, body = _get(client, admin_key, user='allison@x.com')
    c = _by_id(body)['anchor-pajamas']
    for k in ('user', 'row_id', 'stored_date', 'title_date', 'title',
              'source_email_id'):
        assert c.get(k), f'missing {k} in the dry-run row'
    assert c['user'] == 'allison@x.com'
    assert c['source_email_id'] == 'gm-special-events-calendar'
    assert 'pajamas' in c['title']


def test_anchor_event_is_detected_too(client, admin_key):
    _, body = _get(client, admin_key, user='allison@x.com')
    c = _by_id(body)['anchor-event']
    assert c['kind'] == 'event'
    assert (c['stored_date'], c['title_date']) == (
        STORED_D.isoformat(), TITLE_D.isoformat())


def test_anchor_is_corrected_on_execute(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert body['applied'] >= 1
    assert _stored(db_path, 'action', 'anchor-pajamas') == TITLE_D.isoformat()


def test_execute_preserves_time_of_day(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(client, admin_key, user='allison@x.com', execute=1)
    assert _stored(db_path, 'event', 'anchor-event') == (
        TITLE_D.isoformat() + ' 09:30:00')


def test_execute_shifts_end_time_by_the_same_delta(client, admin_key,
                                                   seeded_db):
    db_path, _ = seeded_db
    _get(client, admin_key, user='allison@x.com', execute=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        conn.row_factory = sqlite3.Row
        end = conn.execute(
            "SELECT end_time AS v FROM pending_events WHERE event_id=?",
            ('anchor-event',)).fetchone()['v']
    assert end == TITLE_D.isoformat() + ' 15:00:00'


# ----------------------------- abstentions -----------------------------------

def test_month_name_range_abstains(client, admin_key, seeded_db):
    """"July 6-10" names a span, not a day. No candidate, no write."""
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'abstain-range' not in _by_id(body)
    assert 'abstain-range-ev' not in _by_id(body)
    assert _stored(db_path, 'action', 'abstain-range') == STORED_ACTION
    assert _stored(db_path, 'event', 'abstain-range-ev') == STORED_EVENT


def test_age_pair_abstains(client, admin_key, seeded_db):
    """"Ages 6-13" read as month/day fabricates a date from a child's age."""
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'abstain-ages' not in _by_id(body)
    assert _stored(db_path, 'action', 'abstain-ages') == STORED_ACTION


def test_grade_pair_abstains(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'abstain-grades' not in _by_id(body)
    assert _stored(db_path, 'event', 'abstain-grades') == STORED_EVENT


def test_title_with_no_date_is_untouched(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'no-title-date' not in _by_id(body)
    assert _stored(db_path, 'action', 'no-title-date') == STORED_ACTION


# ----------------------------- year-bearing forms ----------------------------

def test_year_bearing_numeric_form_still_corrects(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert _by_id(body)['year-num']['title_date'] == TITLE_D.isoformat()
    assert _stored(db_path, 'action', 'year-num') == TITLE_D.isoformat()


def test_iso_form_still_corrects(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert _by_id(body)['year-iso']['cue'] == 'iso'
    assert _stored(db_path, 'action', 'year-iso') == TITLE_D.isoformat()


# ----------------------------- skip buckets ----------------------------------

def test_dismissed_row_is_never_touched(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'skip-dismissed' not in _by_id(body)
    assert body['skipped']['skipped_dismissed'] == 1
    assert _stored(db_path, 'action', 'skip-dismissed') == STORED_ACTION


def test_hidden_row_is_never_touched_but_is_counted(client, admin_key,
                                                    seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'skip-hidden' not in _by_id(body)
    assert body['skipped']['skipped_hidden'] == 1
    assert _stored(db_path, 'action', 'skip-hidden') == STORED_ACTION


def test_title_date_before_creation_is_reported_not_corrected(
        client, admin_key, seeded_db):
    """The separate unverifiable class (evening handoff §6). Sized, never fixed."""
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'skip-before-creation' not in _by_id(body)
    assert body['skipped']['skipped_title_date_before_creation'] == 1
    assert _stored(db_path, 'action', 'skip-before-creation') == STORED_ACTION


def test_past_stored_date_skipped_by_default(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'skip-stored-past' not in _by_id(body)
    assert body['skipped']['skipped_stored_date_past'] == 1
    assert _stored(db_path, 'action', 'skip-stored-past') == _d(-3).isoformat()


def test_include_past_widens_the_scope(client, admin_key):
    _, body = _get(client, admin_key, user='allison@x.com', include_past=1)
    c = _by_id(body).get('skip-stored-past')
    assert c is not None
    assert c['stored_date_in_past'] is True


def test_unparseable_stored_date_is_ignored(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert 'skip-tbd' not in _by_id(body)
    assert _stored(db_path, 'event', 'skip-tbd') == 'TBD'


# ----------------------------- dry run is inert ------------------------------

def test_dry_run_is_the_default_and_writes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r, body = _get(client, admin_key, user='allison@x.com')
    assert r.status_code == 200
    assert body['dry_run'] is True and body['execute'] is False
    assert body['applied'] == 0
    assert body['correctable'] >= 4
    assert _stored(db_path, 'action', 'anchor-pajamas') == STORED_ACTION
    assert _stored(db_path, 'event', 'anchor-event') == STORED_EVENT


def test_dry_run_writes_no_audit_rows(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _get(client, admin_key, user='allison@x.com')
    from database import Database
    with Database(db_path)._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM editor_actions "
            "WHERE action='title_date_correct'").fetchone()[0]
    assert n == 0


# ----------------------------- audit + undo ----------------------------------

def test_execute_logs_one_reversible_editor_action_per_mutation(
        client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM editor_actions WHERE action='title_date_correct'"
        ).fetchall()
    assert len(rows) == body['applied']
    by_item = {r['item_id']: r for r in rows}
    a = by_item['anchor-pajamas']
    # from_value is the EXACT previous column value: this row IS the undo.
    assert a['from_value'] == STORED_ACTION
    assert a['to_value'] == TITLE_D.isoformat()
    assert a['reason_class'] == 'title_md_name'
    assert a['item_kind'] == 'action'
    assert a['user_email'] == 'allison@x.com'


def test_execute_logs_a_quality_event_per_mutation(client, admin_key,
                                                   seeded_db):
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    from database import Database
    with Database(db_path)._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM digest_quality_events "
            "WHERE kind='auto_fixed' AND detail='title_date_correct'"
        ).fetchone()[0]
    assert n == body['applied']


def test_undo_sql_restores_the_previous_dates(client, admin_key, seeded_db):
    """Run the undo the response hands back and the rows go back."""
    db_path, _ = seeded_db
    _, body = _get(client, admin_key, user='allison@x.com', execute=1)
    assert body['applied'] >= 1
    from database import Database
    with Database(db_path)._connection() as conn:
        conn.execute(body['undo']['events'])
        conn.execute(body['undo']['actions'])
        conn.commit()
    assert _stored(db_path, 'action', 'anchor-pajamas') == STORED_ACTION
    assert _stored(db_path, 'event', 'anchor-event') == STORED_EVENT


def test_execute_is_idempotent(client, admin_key, seeded_db):
    _get(client, admin_key, user='allison@x.com', execute=1)
    _, second = _get(client, admin_key, user='allison@x.com')
    assert second['correctable'] == 0


# ----------------------------- runaway guard ---------------------------------

@pytest.fixture
def big_db(db_path):
    """121 correctable rows: one over the 120 guard."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-many'
    _mk_user(db, uid, 'many@x.com')
    for i in range(121):
        _ac(db, uid, f'many-{i}', f"Item {i}: pack pajamas for {_md(TITLE_D)}")
    return db_path, uid


@pytest.fixture
def big_client(big_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_over_120_candidates_refuses_the_dry_run(big_client, admin_key):
    r, body = _get(big_client, admin_key, user='many@x.com')
    assert r.status_code == 400
    assert body['refused'] is True
    assert body['correctable'] == 121
    assert body['max_rows'] == 120
    assert len(body['preview']) == 20
    assert 'candidates' not in body


def test_over_120_candidates_refuses_to_write(big_client, admin_key, big_db):
    db_path, _ = big_db
    r, body = _get(big_client, admin_key, user='many@x.com', execute=1)
    assert r.status_code == 400
    assert body['applied'] == 0
    assert _stored(db_path, 'action', 'many-0') == STORED_ACTION
    from database import Database
    with Database(db_path)._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM editor_actions "
            "WHERE action='title_date_correct'").fetchone()[0]
    assert n == 0


def test_exactly_120_is_allowed(big_client, admin_key, big_db):
    """The guard is 'more than 120', not 'at least 120'."""
    db_path, _ = big_db
    from database import Database
    with Database(db_path)._connection() as conn:
        conn.execute("DELETE FROM action_items WHERE item_id='many-120'")
        conn.commit()
    r, body = _get(big_client, admin_key, user='many@x.com')
    assert r.status_code == 200
    assert body['correctable'] == 120
    assert body.get('refused') is None


# ----------------------------- fleet scope -----------------------------------

def test_user_all_scans_every_account(client, admin_key):
    r, body = _get(client, admin_key, user='all')
    assert r.status_code == 200
    assert body['scope'] == 'all'
    assert body['users_scanned'] >= 1
    assert 'anchor-pajamas' in _by_id(body)
    assert body['per_user'][0]['user'] == 'allison@x.com'


def test_response_names_the_shared_detector(client, admin_key):
    _, body = _get(client, admin_key, user='allison@x.com')
    assert body['detector'] == 'claude_parser._title_date_contradiction'
