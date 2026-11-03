"""App breakages the Postgres suite surfaced (docs/postgres/PG_SUITE_REPORT.md),
pinned on BOTH engines (SQLite always; Postgres when PG_TEST_URL /
DATABASE_URL / PG_SUITE_URL points at a database at alembic head).

1. children.grade holds a MIX (3, -1, '1st', 'Pre-K'): SQLite's INTEGER affinity
   kept each as written, Postgres INTEGER rejected the text. Migration 0059 makes
   it TEXT; `grade_utils.coerce_stored_grade` hands readers what SQLite always
   did (digits -> int, anything else untouched).
2. `substr()` / `replace()` over a TIMESTAMP column (web_server admin routes).
3. sms_moments compared a datetime to a str (Postgres returns datetimes).
"""

import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

PG_TEST_DSN = (os.environ.get('PG_TEST_URL') or os.environ.get('DATABASE_URL')
               or None)
KEY = 'pg-breakages-admin-key'

# What the app has stored in children.grade, and what readers must see.
MIXED = [(3, 3), (0, 0), (-1, -1), ('1st', '1st'), ('Pre-K', 'Pre-K'),
         ('3', 3), ('-2', -2), (None, None)]


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        psycopg2.connect(PG_TEST_DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()


@pytest.fixture(params=[
    'sqlite',
    pytest.param('postgres', marks=pytest.mark.skipif(
        not _PG_AVAILABLE, reason='no test Postgres reachable (PG_TEST_URL)')),
])
def engine(request, tmp_path, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    if request.param == 'sqlite':
        monkeypatch.setenv('DATABASE_BACKEND', 'sqlite')
        monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'breakages.db'))
    else:
        monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
        monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
    from database import Database
    db = Database()
    if request.param == 'postgres':
        _truncate(db)
    yield request.param, db
    if request.param == 'postgres':
        _truncate(db)


def _truncate(db):
    with db._connection() as conn:
        conn.cursor().execute(
            'TRUNCATE users, households, children, pending_events, '
            'action_items, editor_actions, digest_history RESTART IDENTITY '
            'CASCADE')


@pytest.fixture
def client(monkeypatch):
    from web_server import app
    monkeypatch.setitem(app.config, 'TESTING', True)
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_SECURE', False)
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    return app.test_client()


def _make_user(db, email='parent@example.com'):
    return db.create_user(email=email, google_id=uuid.uuid4().hex,
                          display_name='Test Parent')


def _exec(db, sql, params=()):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.rowcount


# ------------------------------------------------------- 1. children.grade --

def test_coerce_stored_grade_gives_readers_what_sqlite_always_did():
    from grade_utils import coerce_stored_grade as c
    assert [c(raw) for raw, _ in MIXED] == [want for _, want in MIXED]
    assert c(' 7 ') == 7 and c('') == '' and c(3.0) == 3
    assert c(True) is True            # bool is not a grade; never rewritten
    assert c('3rd') == '3rd' and c('K') == 'K' and c('-') == '-'


def test_grade_label_lookups_accept_postgres_text():
    import web_server as ws
    from database import grade_label_for
    for stored, label in ((3, '3rd grade'), ('3', '3rd grade'), (0, 'Kindergarten'),
                          ('0', 'Kindergarten'), ('-1', 'Pre-K'), (-2, 'Daycare')):
        assert ws.GRADE_LABEL_BY_INT.get(stored, '').startswith(label[:5])
    assert ws.GRADE_LABEL_BY_INT.get('1st') is None
    assert ws.GRADE_LABEL_BY_INT.get('1st', '') == ''
    assert ws.GRADE_LABEL_BY_INT.get(None) is None
    assert '3' in ws.GRADE_LABEL_BY_INT and 3 in ws.GRADE_LABEL_BY_INT
    assert grade_label_for('3') == grade_label_for(3) == '3rd grade'
    assert grade_label_for('1st') == '' and grade_label_for(None) == ''


def test_early_grade_check_reads_a_text_minus_one():
    """'-1' as a str used to fail the isinstance(int) test, so a Pre-K kid's
    early-grade guard silently switched off on Postgres."""
    import attribution_rules as ar
    fn = ar._is_early_childhood_kid
    assert fn({'grade': -1}) is True
    assert fn({'grade': '-1'}) is True
    assert fn({'grade': '-2'}) is True
    assert fn({'grade': '3'}) is False
    assert fn({'grade': '1st'}) is False


def test_mixed_grades_round_trip_on_this_engine(engine):
    name, db = engine
    uid = _make_user(db)
    from grade_utils import coerce_stored_grade
    for i, (raw, want) in enumerate(MIXED):
        db.add_child(uid, f'Kid{i}', school='Test School', grade=raw)
    kids = {k['name']: k for k in db.get_user_children(uid)}
    for i, (raw, want) in enumerate(MIXED):
        got = coerce_stored_grade(kids[f'Kid{i}']['grade'])
        assert got == want and type(got) is type(want), (name, raw, got)


def test_a_grade_edit_through_the_app_stores_text_and_ints_alike(engine):
    name, db = engine
    uid = _make_user(db)
    cid = db.add_child(uid, 'Ellie', school='Walnut Acres', grade='1st')
    from grade_utils import coerce_stored_grade as c
    assert c(db.get_user_children(uid)[0]['grade']) == '1st'
    db.update_child(cid, grade=4)
    assert c(db.get_user_children(uid)[0]['grade']) == 4
    db.update_child(cid, grade='Pre-K')
    assert c(db.get_user_children(uid)[0]['grade']) == 'Pre-K'


@pytest.mark.skipif(not _PG_AVAILABLE, reason='no test Postgres reachable')
def test_postgres_column_is_text_not_integer(engine):
    name, db = engine
    if name != 'postgres':
        pytest.skip('postgres only')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'children' AND column_name = 'grade'")
        assert cur.fetchone()[0] == 'text'


def test_backfill_copies_a_mixed_grade_column(engine, tmp_path):
    """Production SQLite holds 3 and '1st' in the same column; the copy must
    land every value, and the verifier must see them as equal."""
    name, db = engine
    if name != 'postgres':
        pytest.skip('postgres target only')
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
    import postgres_backfill as pb
    import postgres_backfill_verify as verify

    path = str(tmp_path / 'src.db')
    src = sqlite3.connect(path)
    src.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT NOT NULL, "
                "google_id TEXT)")
    src.execute("CREATE TABLE children (id TEXT PRIMARY KEY, user_id TEXT, "
                "name TEXT, grade INTEGER)")
    src.execute("INSERT INTO users VALUES ('u1', 'copy@example.com', 'g1')")
    for i, (raw, _want) in enumerate(MIXED):
        src.execute("INSERT INTO children VALUES (?, 'u1', ?, ?)",
                    (f'c{i}', f'Kid{i}', raw))
    src.commit()
    # SQLite really does keep both shapes in the INTEGER column.
    kinds = {r[0] for r in src.execute("SELECT typeof(grade) FROM children")}
    assert {'integer', 'text', 'null'} <= kinds
    src.close()

    db_name = urlparse(PG_TEST_DSN).path.lstrip('/')
    report = pb.run_backfill(path, PG_TEST_DSN, execute=True,
                             expect_db_name=db_name)
    table = report['per_table']['children']
    assert table['unexpected_error_count'] == 0, report['skip_log']
    assert table['inserted_count'] == len(MIXED)

    from grade_utils import coerce_stored_grade as c
    kids = {k['name']: c(k['grade']) for k in db.get_user_children('u1')}
    assert kids == {f'Kid{i}': want for i, (_r, want) in enumerate(MIXED)}

    import json
    rp = str(tmp_path / 'report.json')
    with open(rp, 'w') as f:
        json.dump(report, f, default=str)
    result = verify.run_verify(path, PG_TEST_DSN, db_name, rp)
    assert result['content_mismatches'].get('children', {}) in ({}, [], None) \
        or not result['content_mismatches'], result['content_mismatches']


# ------------------------------------------- 2. substr/replace on timestamps --

B1 = '2026-08-03 00:27:02'


def _event_with_keep(db, uid, stamp, title, hidden='2026-06-23 09:00:00'):
    eid = uuid.uuid4().hex
    db.add_pending_event(eid, title, '2099-01-01', user_id=uid)
    _exec(db, 'UPDATE pending_events SET user_unhidden_at = ?, hidden_at = ?, '
              "hidden_reason = 'judge_relevance' WHERE event_id = ?",
          (stamp, hidden, eid))
    return eid


def test_unforge_keeps_buckets_a_timestamp_column(engine, client, monkeypatch):
    name, db = engine
    monkeypatch.setenv('UNFORGE_KEEPS_ENABLED', '1')
    uid = _make_user(db)
    inside = _event_with_keep(db, uid, B1, 'Spirit Day')
    outside = _event_with_keep(db, uid, '2026-08-03 00:27:03',
                               'Chess Club Tournament')   # one second off
    r = client.get('/admin/unforge-keeps', query_string={'key': KEY})
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    ids = [c['id'] for c in body['candidates']]
    assert inside in ids and outside not in ids
    assert body['counts']['events'] == 1

    r = client.get('/admin/unforge-keeps',
                   query_string={'key': KEY, 'execute': '1'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['cleared'] == 1
    with db._connection() as conn:
        rows = dict(conn.execute(
            'SELECT event_id, user_unhidden_at FROM pending_events').fetchall())
    assert rows[inside] is None and rows[outside] is not None


def test_schedule_drift_audit_reads_a_timestamp_column(engine, client):
    name, db = engine
    uid = _make_user(db)
    hh = db.get_user(uid)['household_id']
    _exec(db, "UPDATE households SET digest_time = '09:15' WHERE id = ?", (hh,))
    r = client.get('/admin/household/schedule-drift', query_string={'key': KEY})
    assert r.status_code == 200, r.get_data(as_text=True)
    html = r.get_data(as_text=True)
    assert 'parent@example.com' in html
    today = datetime.now(timezone.utc).strftime('%Y-%m-')
    assert today[:4] in html          # the signed-up date (10 chars of created_at)


# ------------------------------------------------- 3. sms_moments datetimes --

def test_surfaced_compares_datetimes_and_text_alike():
    import sms_moments as sm
    sent_text = '2026-09-30 12:00:00'
    sent_dt = datetime(2026, 9, 30, 12, 0, 0)
    for sent in (sent_text, sent_dt, sent_dt.replace(tzinfo=timezone.utc),
                 '2026-09-30T12:00:00'):
        for created_before in ('2026-09-30 11:59:59',
                               datetime(2026, 9, 30, 11, 59, 59)):
            assert sm._surfaced({'created_at': created_before}, sent) is True
        for created_after in ('2026-09-30 12:00:01',
                              datetime(2026, 9, 30, 12, 0, 1)):
            assert sm._surfaced({'created_at': created_after}, sent) is False
    assert sm._surfaced({'created_at': sent_dt}, None) is False
    assert sm._surfaced({'created_at': None}, sent_dt) is False
    assert sm._ts_str(datetime(2026, 9, 30, 8, 0, 0,
                               tzinfo=timezone(timedelta(hours=-4)))
                      ) == '2026-09-30 12:00:00'


def test_backtest_runs_on_this_engine(engine):
    name, db = engine
    import sms_moments
    uid = _make_user(db)
    db.update_user(uid, timezone='America/New_York')
    from datetime import datetime as _dt
    import pytz
    tz = pytz.timezone('America/New_York')
    target = (_dt.now(tz) - timedelta(days=3)).strftime('%Y-%m-%d')
    db.add_pending_event(event_id='past1', title='Spirit Day', start_time=target,
                         child_name='Lucie', user_id=uid)
    _exec(db, "UPDATE pending_events SET created_at = ? WHERE event_id = 'past1'",
          ((_dt.utcnow() - timedelta(days=10)).strftime('%Y-%m-%d %H:%M:%S'),))
    result = sms_moments.backtest_user(db, db.get_user(uid), days=14)
    assert result['ok'] is True
    assert result['nights_with_text'] == 1


# ---------------------------------------------- hand-off: database_pg readers --

def test_grade_advance_reads_an_integer_grade_on_this_engine(engine):
    """advance_child_grade / plan_grade_advance_for_child do integer math on
    the stored grade. On Postgres the column is TEXT, so database_pg.py must
    pass the raw value through grade_utils.coerce_stored_grade (in
    get_user_children, advance_child_grade, plan_grade_advance_for_child and
    update_child's changed-grade compare)."""
    name, db = engine
    uid = _make_user(db)
    cid = db.add_child(uid, 'Kid', school='S', grade=3)
    kid = db.get_user_children(uid)[0]
    assert kid['grade'] == 3
    assert db.plan_grade_advance_for_child(kid) is not None
    assert db.advance_child_grade(cid) == 4


def test_unchanged_grade_does_not_stamp_confirmed(engine):
    """update_child's changed-grade compare reads the stored grade; on
    Postgres that is text, so an unchanged digit grade must still compare
    equal (a false 'changed' would stamp grade_confirmed_at and block the
    September auto-advance)."""
    name, db = engine
    uid = _make_user(db)
    cid = db.add_child(uid, 'Kid', school='S', grade=3)
    db.update_child(cid, stamp_grade_confirmed=True, grade=3)
    assert db.get_user_children(uid)[0].get('grade_confirmed_at') is None
    db.update_child(cid, stamp_grade_confirmed=True, grade=4)
    assert db.get_user_children(uid)[0].get('grade_confirmed_at') is not None

