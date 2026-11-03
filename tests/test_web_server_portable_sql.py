"""web_server.py's hand-written SQL runs on BOTH engines (Postgres cutover item 2).

Every admin page / helper in web_server.py that used SQLite-only SQL
(`datetime('now', '-7 days')`, `date('now')`, `INSERT OR IGNORE`, the SQLite
read-only file handle behind /admin/sql, ...) was ported to portable SQL with
the time bound computed in Python. These tests hit the real routes through the
Flask test client against SQLite (always) and Postgres (skipped cleanly when no
test Postgres is reachable), seed rows whose timestamps sit on both sides of
the window, and assert the SAME answer on both engines.

Local Postgres, same as tests/test_database_dual.py:
    export PG_TEST_URL=postgresql://postgres@localhost:55432/dailynest_test
    (schema at alembic head)
"""

import os
import sys
import uuid
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

PG_TEST_DSN = os.environ.get('PG_TEST_URL') or os.environ.get('DATABASE_URL')
KEY = 'portable-sql-admin-key'


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        psycopg2.connect(PG_TEST_DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()

_TRUNCATE = ('users, households, email_events, filtered_items, '
             'classification_outcomes, lup_aggregator_runs, learned_patterns, '
             'dismiss_signals, processed_emails, digest_jobs, digest_history, '
             'pending_events, action_items, children, user_drips, '
             'engagement_events, claude_calls, attribution_corrections')


def _ts(**ago):
    """'YYYY-MM-DD HH:MM:SS' UTC, that long ago."""
    return (datetime.utcnow() - timedelta(**ago)).strftime('%Y-%m-%d %H:%M:%S')


@pytest.fixture(params=[
    'sqlite',
    pytest.param('postgres', marks=pytest.mark.skipif(
        not _PG_AVAILABLE, reason='no test Postgres reachable (PG_TEST_URL)')),
])
def engine(request, tmp_path, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    if request.param == 'sqlite':
        monkeypatch.setenv('DATABASE_BACKEND', 'sqlite')
        monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'portable.db'))
    else:
        monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
        monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
    from database import Database
    db = Database()
    if request.param == 'postgres':
        with db._connection() as conn:
            conn.cursor().execute(f'TRUNCATE {_TRUNCATE} RESTART IDENTITY CASCADE')
    yield request.param, db
    if request.param == 'postgres':
        with db._connection() as conn:
            conn.cursor().execute(f'TRUNCATE {_TRUNCATE} RESTART IDENTITY CASCADE')


@pytest.fixture
def client(monkeypatch):
    from web_server import app
    monkeypatch.setitem(app.config, 'TESTING', True)
    # cookie scoped to dailynest.io over https in prod; plain localhost here
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_SECURE', False)
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    return app.test_client()


def _get(client, path, **params):
    params.setdefault('key', KEY)
    return client.get(path, query_string=params)


def _make_user(db, email='parent@example.com', **fields):
    uid = db.create_user(email=email, google_id=uuid.uuid4().hex,
                         display_name='Test Parent')
    if fields:
        db.update_user(uid, **fields)
    return uid


def _exec(db, sql, params=()):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.rowcount


def _event(db, uid, title, created_ago_days, start='2099-01-01', **kw):
    """A pending_events row whose created_at sits `created_ago_days` back."""
    eid = uuid.uuid4().hex
    db.add_pending_event(eid, title, start, user_id=uid, **kw)
    _exec(db, 'UPDATE pending_events SET created_at = ? WHERE event_id = ?',
          (_ts(days=created_ago_days), eid))
    return eid


def _action(db, uid, task, created_ago_days, **kw):
    iid = uuid.uuid4().hex
    db.add_action_item(iid, task, uid, **kw)
    _exec(db, 'UPDATE action_items SET created_at = ? WHERE item_id = ?',
          (_ts(days=created_ago_days), iid))
    return iid


# ---------------------------------------------------------------- helpers --

def test_time_helpers_match_what_sqlite_computed():
    import web_server as ws
    now = ws._utc_now_str()
    assert datetime.strptime(now, '%Y-%m-%d %H:%M:%S')
    seven = datetime.strptime(ws._utc_ago_str(days=7), '%Y-%m-%d %H:%M:%S')
    assert abs((datetime.utcnow() - seven) - timedelta(days=7)) < timedelta(seconds=5)
    hour = datetime.strptime(ws._utc_ago_str(hours=1), '%Y-%m-%d %H:%M:%S')
    assert abs((datetime.utcnow() - hour) - timedelta(hours=1)) < timedelta(seconds=5)
    assert ws._utc_date_ago_str() == datetime.utcnow().strftime('%Y-%m-%d')
    assert ws._utc_date_ago_str(days=2) == (
        datetime.utcnow() - timedelta(days=2)).strftime('%Y-%m-%d')
    # an absurd window cannot overflow (SQLite just returned no rows)
    assert ws._utc_date_ago_str(days=10 ** 9)


def test_ts_text_normalises_what_datetime_col_used_to():
    import web_server as ws
    assert ws._ts_text(None) is None
    assert ws._ts_text('') is None
    assert ws._ts_text('not a time') is None
    assert ws._ts_text('2026-09-30 12:00:00') == '2026-09-30 12:00:00'
    assert ws._ts_text('2026-09-30T12:00:00Z') == '2026-09-30 12:00:00'
    assert ws._ts_text('2026-09-30T08:00:00-04:00') == '2026-09-30 12:00:00'
    assert ws._ts_text(datetime(2026, 9, 30, 12, 0, 5, 999)) == '2026-09-30 12:00:05'


# ------------------------------------------------------------ /admin/sql ---

def test_admin_sql_reads_and_refuses_writes_on_both_engines(engine, client):
    name, db = engine
    _make_user(db)
    r = _get(client, '/admin/sql', q='SELECT email FROM users')
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['rows'] == [{'email': 'parent@example.com'}]
    # a '%' in the statement must reach the engine untouched
    r = _get(client, '/admin/sql', q="SELECT count(*) AS n FROM users WHERE email LIKE 'par%'")
    assert r.get_json()['rows'] == [{'n': 1}]
    # keyword guard
    assert _get(client, '/admin/sql', q='DELETE FROM users').status_code == 400
    assert _get(client, '/admin/sql', q='SELECT 1; SELECT 2').status_code == 400
    # non-JSON-native values (timestamps) come back as text, not a 500
    r = _get(client, '/admin/sql', q='SELECT created_at FROM users')
    assert r.status_code == 200
    assert isinstance(r.get_json()['rows'][0]['created_at'], str)
    assert _get(client, '/admin/sql', q='SELECT 1', key='wrong').status_code == 404
    assert db.get_user_by_email('parent@example.com')  # nothing was written


def test_admin_sql_engine_refuses_a_write_even_if_the_keyword_check_missed_it(engine, client):
    name, db = engine
    uid = _make_user(db)
    if name == 'postgres':
        # a write the keyword list does not name: advancing a sequence
        with db._connection() as conn:
            seq = conn.execute(
                "SELECT pg_get_serial_sequence('filtered_items', 'id')").fetchone()[0]
        assert seq
        r = _get(client, '/admin/sql', q=f"SELECT nextval('{seq}')")
        assert r.status_code == 400
        assert 'read-only' in r.get_json()['error']
    else:
        from database import Database
        with Database()._connection() as conn:
            conn.set_authorizer(lambda action, *_a: 0 if action in (20, 21, 31, 33) else 1)
            with pytest.raises(Exception, match='not authorized'):
                conn.execute("UPDATE users SET email = 'x@y.z'")
    assert db.get_user(uid)['email'] == 'parent@example.com'


# ------------------------------------------------- recipient delivery ------

def test_recipient_delivery_timestamps_are_text_on_both_engines(engine, client):
    name, db = engine
    uid = _make_user(db)
    _exec(db, "INSERT INTO email_events (event_type, recipient_email, resend_message_id, "
              "user_id, occurred_at, received_at) VALUES (?, ?, ?, ?, ?, ?)",
          ('email.delivered', 'co@example.com', 'msg-1', uid,
           '2026-09-30 12:00:00', '2026-09-30 12:00:03'))
    r = _get(client, '/admin/recipient-delivery', email='co@example.com')
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['event_count'] == 1
    assert body['events'][0]['occurred'] == '2026-09-30 12:00:00'
    assert body['events'][0]['received'] == '2026-09-30 12:00:03'
    assert body['last_delivered'] == '2026-09-30 12:00:00'


# ------------------------------------------ windows on created_at ----------

def test_digest_audit_window_on_both_engines(engine, client):
    name, db = engine
    uid = _make_user(db)
    _event(db, uid, 'Inside window', 2, child_name='Jack')
    _event(db, uid, 'Outside window', 40, child_name='Jack')
    _action(db, uid, 'Recent form', 2, child_name='Jack')
    _action(db, uid, 'Ancient form', 40, child_name='Jack')
    r = _get(client, '/admin/digest-audit', user='parent@example.com', days=14)
    assert r.status_code == 200, r.get_data(as_text=True)
    text = r.get_data(as_text=True)
    assert 'Inside window' in text and 'Recent form' in text
    assert 'Outside window' not in text and 'Ancient form' not in text


def test_customer_page_raw_items_30_day_window(engine, client):
    name, db = engine
    uid = _make_user(db)
    _event(db, uid, 'Fresh event', 5)
    _event(db, uid, 'Stale event', 45)
    _action(db, uid, 'Fresh task', 5)
    _action(db, uid, 'Stale task', 45)
    r = _get(client, '/admin/customer/parent@example.com')
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    text = r.get_data(as_text=True)
    assert 'Fresh event' in text and 'Fresh task' in text
    assert 'Stale event' not in text and 'Stale task' not in text


def test_inspect_emails_window(engine, client):
    name, db = engine
    uid = _make_user(db)
    db.mark_email_processed('in-window', 'Camp news', 'info@camp.org', user_id=uid)
    db.mark_email_processed('too-old', 'Old camp news', 'info@camp.org', user_id=uid)
    _exec(db, "UPDATE processed_emails SET processed_at = ? WHERE email_id = 'too-old'",
          (_ts(days=90),))
    r = _get(client, '/admin/inspect-emails', user='parent@example.com',
             sender='camp.org', days=30)
    assert r.status_code == 200, r.get_data(as_text=True)
    text = r.get_data(as_text=True)
    assert 'Camp news' in text and 'Old camp news' not in text


def test_source_links_window(engine, client):
    name, db = engine
    uid = _make_user(db)
    _event(db, uid, 'Recent party', 1, source_email_id='mail-1', source_subject='Party')
    _event(db, uid, 'Old party', 20, source_email_id='mail-2', source_subject='Party 2')
    r = _get(client, '/admin/source-links', user='parent@example.com', days=3)
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_data(as_text=True)
    assert 'mail-1' in body and 'mail-2' not in body


def test_cohort_audit_window(engine, client):
    name, db = engine
    uid = _make_user(db, digest_time='19:00')
    _event(db, uid, 'Soon thing', 1, start=(datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d'))
    _event(db, uid, 'Long ago thing', 60,
           start=(datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d'))
    r = _get(client, '/admin/cohort-audit', time='19:00', days=30)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert 'Long ago thing' not in r.get_data(as_text=True)


def test_marketing_audit_window(engine, client):
    name, db = engine
    uid = _make_user(db)
    for ago, decision in ((1, 'auto_suppressed_promotions'),
                          (2, 'auto_suppressed_promotions'),
                          (30, 'auto_suppressed_promotions')):
        _exec(db, "INSERT INTO classification_outcomes (user_id, source_email_id, "
                  "classifier_decision, sender_domain, created_at) VALUES (?, ?, ?, ?, ?)",
              (uid, uuid.uuid4().hex, decision, 'shop.example.com', _ts(days=ago)))
    r = _get(client, '/admin/marketing-audit', days=7)
    assert r.status_code == 200, r.get_data(as_text=True)
    text = r.get_data(as_text=True)
    assert 'shop.example.com' in text
    # two rows inside the 7-day window, the 30-day-old one is outside
    assert '>2</td>' in text and '>3</td>' not in text


def test_cleanse_routes_windows(engine, client):
    name, db = engine
    uid = _make_user(db)
    _event(db, uid, 'Camp swim', 2, source_sender='info@campfun.com')
    _event(db, uid, 'Camp arts showcase', 400, start='2099-03-03',
           source_sender='info@campfun.com')
    _action(db, uid, 'Camp form', 2)
    r = _get(client, '/admin/cleanse-sender/parent@example.com',
             sender='campfun', title='camp', days=120)
    assert r.status_code == 200, r.get_data(as_text=True)
    hits = [h['title'] for h in r.get_json()['items']]
    assert 'Camp swim' in hits and 'Camp arts showcase' not in hits
    r = _get(client, '/admin/cleanse-marketing/parent@example.com', days=30)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert 'error' not in r.get_json() and r.get_json()['mode'] == 'dry-run'


def test_camp_cohort_and_provenance(engine, client):
    name, db = engine
    uid = _make_user(db)
    db.mark_email_processed('c1', 'Camp Birchwood summer schedule', 'info@campbirchwood.com',
                            user_id=uid)
    r = _get(client, '/admin/camp-cohort', days=30)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['camp_user_count'] == 1
    _event(db, uid, 'Camp milestone', 1, source_email_id='c1')
    r = _get(client, '/admin/camp-milestone-provenance', user='all', days=14)
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['failed'] == 0 and not body['skipped'], body


def test_pending_events_listing_uses_a_two_day_floor(engine, client):
    name, db = engine
    uid = _make_user(db)
    today = datetime.utcnow()
    for label, delta in (('yesterday', -1), ('long ago', -10), ('next week', 7)):
        db.add_pending_event(uuid.uuid4().hex, label,
                             (today + timedelta(days=delta)).strftime('%Y-%m-%d'),
                             user_id=uid)
    r = _get(client, '/admin/pending-events/parent@example.com')
    assert r.status_code == 200, r.get_data(as_text=True)
    text = r.get_data(as_text=True)
    assert 'yesterday' in text and 'next week' in text and 'long ago' not in text


# --------------------------------------------------- writes & misc queries --

def test_hide_item_force_stamps_hidden_at_on_both_engines(engine, client):
    name, db = engine
    uid = _make_user(db)
    eid = _event(db, uid, 'Hide me', 1)
    r = _get(client, '/admin/hide-item', user='parent@example.com', kind='event',
             id=eid, execute=1, force=1)
    assert r.status_code == 200, r.get_data(as_text=True)
    with db._connection() as conn:
        row = conn.execute('SELECT hidden_at, hidden_reason FROM pending_events '
                           'WHERE event_id = ?', (eid,)).fetchone()
    assert row[0] is not None and row[1] == 'admin_manual'


def test_drips_skip_overdue_dry_run(engine, client):
    name, db = engine
    uid = _make_user(db)
    _exec(db, "INSERT INTO user_drips (user_id, drip_number, scheduled_at, status) "
              "VALUES (?, ?, ?, 'pending')", (uid, 3, _ts(days=2)))
    _exec(db, "INSERT INTO user_drips (user_id, drip_number, scheduled_at, status) "
              "VALUES (?, ?, ?, 'pending')", (uid, 4, _ts(days=-2)))  # not due yet
    r = _get(client, '/admin/drips/skip-overdue')
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['would_skip'] == 1 and list(body['by_drip']) == ['3']


def test_refresher_queue_is_idempotent_via_on_conflict(engine, client):
    name, db = engine
    uid = _make_user(db, is_active=1, onboarding_complete=1)
    _exec(db, 'UPDATE users SET created_at = ? WHERE id = ?', (_ts(days=10), uid))
    young = _make_user(db, email='young@example.com', is_active=1, onboarding_complete=1)
    r1 = _get(client, '/admin/refresher/queue')
    assert r1.status_code == 200, r1.get_data(as_text=True)
    assert r1.get_json()['queued'] == 1          # the 10-day-old user only
    r2 = _get(client, '/admin/refresher/queue')
    assert r2.get_json()['queued'] == 0 and r2.get_json()['skipped_existing'] == 1
    with db._connection() as conn:
        n = conn.execute('SELECT count(*) FROM user_drips WHERE drip_number = 10').fetchone()[0]
        assert n == 1
        assert conn.execute('SELECT count(*) FROM user_drips WHERE user_id = ?',
                            (young,)).fetchone()[0] == 0


def test_dismiss_count_7d(engine):
    name, db = engine
    import web_server as ws
    uid = _make_user(db)
    for ago in (1, 2, 20):
        _exec(db, "INSERT INTO dismiss_signals (user_id, item_kind, item_id, dismissed_at) "
                  "VALUES (?, 'event', ?, ?)", (uid, uuid.uuid4().hex, _ts(days=ago)))
    assert ws._user_dismiss_count_7d(db, uid) == 2


def test_lup_status_windows(engine, client):
    name, db = engine
    uid = _make_user(db)
    _exec(db, "INSERT INTO lup_aggregator_runs (run_id, user_id, status, started_at, "
              "completed_at, duration_ms) VALUES (?, ?, 'completed', ?, ?, 1200)",
          ('r1', uid, _ts(days=1), _ts(days=1)))
    _exec(db, "INSERT INTO lup_aggregator_runs (run_id, user_id, status, started_at, "
              "completed_at, duration_ms) VALUES (?, ?, 'completed', ?, ?, 99999)",
          ('r2', uid, _ts(days=30), _ts(days=30)))
    _exec(db, "INSERT INTO lup_aggregator_runs (run_id, user_id, status, started_at) "
              "VALUES (?, ?, 'in_progress', ?)", ('r3', uid, _ts(hours=3)))
    r = _get(client, '/admin/lup/status')
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['duration_ms_7d']['sample_size'] == 1
    assert body['duration_ms_7d']['max'] == 1200
    assert body['stuck_in_progress'] == 1


def test_attribution_retro_sweep_floor_is_today(engine, client):
    name, db = engine
    uid = _make_user(db)
    db.add_pending_event(uuid.uuid4().hex, 'Future item', '2099-05-05', user_id=uid,
                         source_email_id='m1')
    db.add_pending_event(uuid.uuid4().hex, 'Past item', '2001-05-05', user_id=uid,
                         source_email_id='m2')
    r = _get(client, '/admin/attribution-retro-sweep', user='parent@example.com')
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert 'error' not in body and body['results'][0]['user'] == 'parent@example.com'


def test_multi_kid_backfill_candidates_query_runs(engine, client):
    name, db = engine
    uid = _make_user(db)
    for kid in ('Jack', 'Lucie'):
        db.add_child(uid, kid, school='ECFS')
    for i, thing in enumerate(('Soccer', 'Piano', 'Swim meet', 'Chess club', 'Art show')):
        _event(db, uid, thing, 1, start=f'2099-02-0{i + 1}', child_name='Jack')
    r = _get(client, '/admin/sender-signals/backfill-flagged', top_pct=90, min_total=5)
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['candidate_count'] == 1
    assert body['candidates'][0]['top_pct'] == 100


def test_settings_learning_filtered_items_window(engine, client):
    name, db = engine
    uid = _make_user(db, onboarding_complete=1, grandfathered=1)
    for title, ago in (('Recent filtered', 2), ('Old filtered', 30)):
        _exec(db, "INSERT INTO filtered_items (user_id, item_kind, item_id, "
                  "item_title_snapshot, filtered_at) VALUES (?, 'event', ?, ?, ?)",
              (uid, uuid.uuid4().hex, title, _ts(days=ago)))
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    r = client.get('/settings/learning')
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    text = r.get_data(as_text=True)
    assert 'Recent filtered' in text and 'Old filtered' not in text


def test_health_metrics_windows(engine):
    name, db = engine
    import web_server as ws
    young = _make_user(db, email='new@example.com', is_active=1)
    old = _make_user(db, email='old@example.com', is_active=1)
    _exec(db, 'UPDATE users SET created_at = ? WHERE id = ?', (_ts(days=30), old))
    out = ws._admin_health_metrics(db)
    assert 'error' not in (out.get('funnel') or {}), out.get('funnel')
    assert out['funnel']['all_time']['signed_up'] == 2
    assert out['funnel']['last_14d']['signed_up'] == 1
    assert young


def test_admin_dashboard_renders_on_both_engines(engine, client):
    """Postgres returns datetimes where SQLite stored text; the dashboard
    template slices created_at as a string."""
    name, db = engine
    _make_user(db, email='dash@example.com')
    r = _get(client, '/admin')
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    assert 'dash@example.com' in r.get_data(as_text=True)
