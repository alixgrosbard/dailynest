"""The modules outside the two backends that talk to the main database, run on
BOTH engines (Postgres cutover item 2, docs/postgres/CUTOVER_PLAN.md).

Each test ports one call site's SQL (a computed UTC cutoff instead of
`datetime('now', ...)`, `ON CONFLICT` instead of `INSERT OR IGNORE`, a
dialect-aware table probe instead of `sqlite_master`, a transaction lock
instead of `BEGIN IMMEDIATE`, ...) and asserts the same answer from SQLite
(always) and Postgres (skipped cleanly when no test Postgres is reachable;
see tests/test_database_dual.py's docstring for the local setup).
"""

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import db_portable
from database import Database

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

PG_TEST_DSN = os.environ.get("PG_TEST_URL") or os.environ.get("DATABASE_URL")


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        psycopg2.connect(PG_TEST_DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()
if _PG_AVAILABLE:
    from database_pg import PostgresDatabase

_TABLES = [
    'users', 'households', 'children', 'user_tokens', 'digest_jobs',
    'digest_history', 'processed_emails', 'pending_events', 'action_items',
    'user_drips', 'lifecycle_sends', 'email_events', 'qa_findings',
    'attachment_transcripts', 'briefing_builds', 'briefing_checkpoints',
    'school_calendars', 'school_calendar_events', 'census_bodies',
]
# Created at runtime by the business-report modules (no Alembic migration).
_RUNTIME_TABLES = ['business_report_quality_reviews',
                   'business_report_quality_leases', 'business_repair_classes',
                   'sms_debug_capture']
_QA_EXTRA_COLUMNS = ['origin', 'finding_key', 'receipt_id', 'user_id',
                     'category', 'evidence_json', 'class_key', 'delivered_at']


def _reset_pg(instance):
    with instance._connection() as conn:
        cur = conn.cursor()
        for table in _RUNTIME_TABLES:
            cur.execute(f'DROP TABLE IF EXISTS {table} CASCADE')
        for col in _QA_EXTRA_COLUMNS:
            cur.execute(f'ALTER TABLE qa_findings DROP COLUMN IF EXISTS {col}')
        cur.execute('TRUNCATE ' + ', '.join(_TABLES) + ' CASCADE')


@pytest.fixture(params=[
    'sqlite',
    pytest.param('postgres', marks=pytest.mark.skipif(
        not _PG_AVAILABLE, reason='no test Postgres reachable')),
])
def db(request, tmp_path):
    if request.param == 'sqlite':
        if os.environ.get('PG_SUITE_URL'):
            pytest.skip(
                'SQLite-only by design: under PG_SUITE_URL every Database() is '
                'Postgres, so this param would only rerun [postgres] on the '
                'shared worker database, which keeps the runtime-created '
                'tables these tests expect to be absent')
        yield Database(db_path=str(tmp_path / 'portable.db'))
    else:
        instance = PostgresDatabase(dsn=PG_TEST_DSN)
        _reset_pg(instance)
        yield instance
        _reset_pg(instance)


def _user(db_, **kw):
    kwargs = dict(email=f'{uuid.uuid4().hex}@example.com',
                  google_id=uuid.uuid4().hex, display_name='Test Parent')
    kwargs.update(kw)
    return db_.create_user(**kwargs)


def _run(db_, sql, params=()):
    with db_._connection() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def _stamp(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def _ago(**delta):
    return _stamp(datetime.now(timezone.utc).replace(tzinfo=None)
                  - timedelta(**delta))


# ---------------------------------------------------------------------------
# the shim itself
# ---------------------------------------------------------------------------

def test_shim_knows_its_engine_and_probes_the_schema(db):
    assert db_portable.is_postgres(db) is (not isinstance(db, Database))
    with db._connection() as conn:
        assert db_portable.is_postgres(conn) is db_portable.is_postgres(db)
        assert db_portable.table_exists(conn, 'users')
        assert not db_portable.table_exists(conn, 'no_such_table_here')
        assert {'id', 'email'} <= db_portable.table_columns(conn, 'users')
        assert db_portable.table_columns(conn, 'no_such_table_here') == set()
        db_portable.begin_write(conn, 'shim-test')   # takes the write lock
        db_portable.enable_foreign_keys(conn)


def test_shim_timestamp_helpers_order_both_text_and_timestamp_columns(db):
    uid = _user(db)
    older = _ago(days=3)
    newer = _ago(days=1)
    for email_id, when in (('a', older), ('b', newer)):
        _run(db, 'INSERT INTO processed_emails (email_id, user_id, subject, '
                 'sender, processed_at) VALUES (?, ?, ?, ?, ?)',
             (email_id, uid, 's', 'x', when))
    rows = _run(db, 'SELECT email_id FROM processed_emails WHERE processed_at >= ?',
                (db_portable.utc_stamp(days=2),))
    assert [r[0] for r in rows] == ['b']
    # ts() normalizes either dialect's text/timestamp to something comparable
    expr = db_portable.ts('processed_at', db)
    param = db_portable.ts('?', db)
    rows = _run(db, f'SELECT email_id FROM processed_emails WHERE {expr} >= {param} '
                    f'ORDER BY {expr}', (db_portable.utc_stamp(days=5),))
    assert [r[0] for r in rows] == ['a', 'b']


def test_shim_error_classes_cover_both_engines(db):
    with pytest.raises(db_portable.integrity_errors()):
        uid = _user(db)
        with db._connection() as conn:
            conn.execute('INSERT INTO digest_jobs (id, user_id) VALUES (?, ?)',
                         ('dup', uid))
            conn.execute('INSERT INTO digest_jobs (id, user_id) VALUES (?, ?)',
                         ('dup', uid))
    try:
        _run(db, 'SELECT * FROM definitely_not_a_table')
    except db_portable.db_errors() as exc:
        assert db_portable.is_missing_table_error(exc)
    else:
        raise AssertionError('missing table did not raise')


# ---------------------------------------------------------------------------
# account_diagnostics, forward_in, sms_inbound, digest_qa, drip_scheduler
# ---------------------------------------------------------------------------

def test_account_diagnostic_reads_jobs_and_recent_mail(db):
    import account_diagnostics
    email = f'{uuid.uuid4().hex}@example.com'
    uid = _user(db, email=email)
    for i, stamp in enumerate((_ago(days=2), _ago(days=1))):
        _run(db, 'INSERT INTO digest_jobs (id, user_id, status, created_at) '
                 'VALUES (?, ?, ?, ?)', (f'job-{i}', uid, 'success', stamp))
    _run(db, 'INSERT INTO processed_emails (email_id, user_id, processed_at) '
             'VALUES (?, ?, ?)', ('recent', uid, _ago(days=2)))
    _run(db, 'INSERT INTO processed_emails (email_id, user_id, processed_at) '
             'VALUES (?, ?, ?)', ('old', uid, _ago(days=40)))
    diag = account_diagnostics.gather_account_diagnostic(db, email)
    assert diag['user_found']
    assert [j['status'] for j in diag['jobs']] == ['success', 'success']
    assert diag['jobs'][0]['created_at'] > diag['jobs'][1]['created_at']
    assert diag['processed_30d'] == 1


def test_forward_and_text_counters_look_back_one_day(db):
    import forward_in
    import sms_inbound
    uid = _user(db)
    rows = [(forward_in.FWD_PREFIX + 'new', _ago(hours=2)),
            (forward_in.FWD_PREFIX + 'old', _ago(days=3)),
            (sms_inbound.SMS_PREFIX + 'new', _ago(hours=1)),
            (sms_inbound.SMS_PREFIX + 'new2', _ago(hours=3)),
            (sms_inbound.SMS_PREFIX + 'old', _ago(days=5))]
    for email_id, when in rows:
        _run(db, 'INSERT INTO processed_emails (email_id, user_id, processed_at) '
                 'VALUES (?, ?, ?)', (email_id, uid, when))
    assert forward_in._forwards_today(db, uid) == 1
    assert sms_inbound._texts_today(db, uid) == 2


def _add_sms_row(db_, uid, table, source, created_at, child=None, title='x'):
    if table == 'action_items':
        _run(db_, 'INSERT INTO action_items (item_id, user_id, task, '
                  'source_email_id, child_name, created_at) '
                  'VALUES (?, ?, ?, ?, ?, ?)',
             (uuid.uuid4().hex, uid, title, source, child, created_at))
    else:
        _run(db_, 'INSERT INTO pending_events (event_id, user_id, title, '
                  'start_time, source_email_id, child_name, created_at) '
                  'VALUES (?, ?, ?, ?, ?, ?, ?)',
             (uuid.uuid4().hex, uid, title, '2026-10-01T09:00:00', source,
              child, created_at))


def test_sms_latest_source_and_kidless_lookups(db):
    import sms_inbound
    uid = _user(db)
    assert sms_inbound._latest_sms_source(db, uid) is None
    assert sms_inbound._latest_sms_source_with_age(db, uid) == (None, None)
    assert sms_inbound._other_kidless_sms_source(db, uid, None) == (None, None)

    _add_sms_row(db, uid, 'action_items', 'sms-old', _ago(hours=5), child='Jack',
                 title='older')
    _add_sms_row(db, uid, 'pending_events', 'sms-new', _ago(hours=1),
                 child='', title='newest kidless')
    _add_sms_row(db, uid, 'action_items', 'sms-ancient', _ago(days=9), child='',
                 title='ancient')

    assert sms_inbound._latest_sms_source(db, uid) == 'sms-new'
    src, age = sms_inbound._latest_sms_source_with_age(db, uid)
    assert src == 'sms-new' and 30 < age < 120
    # the newest kidless row is excluded -> the only other candidate inside
    # 48h is the Jack row, which has a kid, so nothing qualifies
    assert sms_inbound._other_kidless_sms_source(db, uid, 'sms-new') == (None, None)
    assert sms_inbound._other_kidless_sms_source(db, uid, None) == (
        'sms-new', 'newest kidless')


def test_sms_debug_capture_creates_its_own_table_and_keeps_twenty(db):
    import sms_inbound
    email = 'alixgrosbard@gmail.com'
    user = {'email': email}
    for i in range(23):
        sms_inbound._debug_capture(db, user, {'body': f'b{i}'}, {'n': i})
    assert _run(db, 'SELECT COUNT(*) FROM sms_debug_capture')[0][0] == 20
    sms_inbound._debug_capture(db, {'email': 'other@example.com'}, {'body': 'x'}, {})
    assert _run(db, 'SELECT COUNT(*) FROM sms_debug_capture')[0][0] == 20


def test_digest_health_counts_sends_by_calendar_day(db):
    import digest_qa
    uid = _user(db)
    today = datetime.now(timezone.utc).date()
    for i, offset in enumerate((0, 1, 8)):
        when = datetime.combine(today - timedelta(days=offset),
                                datetime.min.time()).replace(hour=11)
        _run(db, 'INSERT INTO digest_history (user_id, sent_at) '
                 'VALUES (?, ?)', (uid, _stamp(when)))
    text = digest_qa.digest_health_section(db, today.isoformat())
    assert 'Sent: 2 ' in text      # today + yesterday this week
    assert 'Sent: 2 (+1 vs prior week)' in text


def test_drip_backlog_expiry_uses_a_computed_cutoff(db):
    import drip_scheduler
    uid = _user(db)
    for number, when in ((1, _ago(days=3)), (2, _ago(hours=1)),
                         (3, _stamp(datetime.now(timezone.utc).replace(tzinfo=None)
                                    + timedelta(days=2)))):
        _run(db, 'INSERT INTO user_drips (user_id, drip_number, scheduled_at, '
                 'status) VALUES (?, ?, ?, ?)', (uid, number, when, 'pending'))
    out = drip_scheduler.expire_backlog(db)
    assert out == {'expired': 2, 'by_drip': {1: 1, 2: 1}}
    statuses = dict(_run(db, 'SELECT drip_number, status FROM user_drips'))
    assert statuses == {1: 'skipped', 2: 'skipped', 3: 'pending'}


def test_source_link_cleanup_reads_recent_linked_rows(db):
    import source_link_cleanup
    uid = _user(db)
    _add_sms_row(db, uid, 'action_items', 'gmail-1', _ago(days=2), child='Jack',
                 title='recent todo')
    _add_sms_row(db, uid, 'pending_events', 'gmail-2', _ago(days=2), child='Jack',
                 title='recent event')
    _add_sms_row(db, uid, 'action_items', 'gmail-3', _ago(days=200),
                 title='ancient todo')
    _add_sms_row(db, uid, 'action_items', '', _ago(days=1), title='unlinked')
    rows = source_link_cleanup.linked_rows(db, uid, days=30)
    assert sorted((r['kind'], r['label']) for r in rows) == [
        ('action', 'recent todo'), ('event', 'recent event')]
    assert {r['source_email_id'] for r in rows} == {'gmail-1', 'gmail-2'}


def test_school_calendar_email_blobs_use_a_computed_window(db):
    import school_calendar
    uid = _user(db)
    _run(db, 'INSERT INTO processed_emails (email_id, user_id, subject, sender, '
             'processed_at) VALUES (?, ?, ?, ?, ?)',
         ('e1', uid, 'Picture day', 'school@example.org', _ago(days=5)))
    _run(db, 'INSERT INTO processed_emails (email_id, user_id, subject, sender, '
             'processed_at) VALUES (?, ?, ?, ?, ?)',
         ('e2', uid, 'Ancient', 'school@example.org', _ago(days=400)))
    blobs = school_calendar._email_blobs_for_user(db, uid, days=90)
    assert [label for label, _ in blobs if label == 'processed'] == ['processed']
    assert any('Picture day' in text for _, text in blobs)
    assert not any('Ancient' in text for _, text in blobs)


def test_recovery_delivery_reads_the_ninety_day_window(db):
    import recovery_delivery
    uid = _user(db)
    for step, when in (('s1', datetime.utcnow().isoformat()),
                       ('s2', (datetime.utcnow() - timedelta(days=200)).isoformat())):
        _run(db, 'INSERT INTO lifecycle_sends (id, user_id, campaign, step, '
                 'send_status, episode_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
             (uuid.uuid4().hex, uid, 'reconnect', step, 'sent', '', when))
    seen = []
    original = recovery_delivery.reconcile_row
    recovery_delivery.reconcile_row = lambda d, row: (
        seen.append(row['step']) or {'status': 'unknown'})
    try:
        recovery_delivery.reconcile_customer_deliveries(db, queue_failure=False)
    finally:
        recovery_delivery.reconcile_row = original
    assert seen == ['s1']


# ---------------------------------------------------------------------------
# business report modules
# ---------------------------------------------------------------------------

def test_business_report_data_bounds_and_alert_health(db):
    import business_report_data as brd
    uid = _user(db)
    now = datetime.now(timezone.utc)
    inside = _stamp(now - timedelta(hours=3))
    outside = _stamp(now - timedelta(days=9))
    for i, when in enumerate((inside, outside)):
        _run(db, 'INSERT INTO digest_history (user_id, sent_at, subject) '
                 'VALUES (?, ?, ?)', (uid, when, f's{i}'))
    rows = brd._read_table_bounded(db, 'digest_history', 'sent_at',
                                   now - timedelta(days=1), now)
    assert [r['subject'] for r in rows] == ['s0']

    for step, status, when in (
            ('a', 'failed', now.replace(tzinfo=None) - timedelta(days=1)),
            ('b', 'sent', now.replace(tzinfo=None) - timedelta(days=2)),
            ('c', 'failed', now.replace(tzinfo=None) - timedelta(days=60))):
        _run(db, 'INSERT INTO lifecycle_sends (id, user_id, campaign, step, '
                 'send_status, episode_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
             (uuid.uuid4().hex, uid, 'founder_ops', step, status, '',
              when.isoformat()))
    health = brd._alert_health(db, now)
    # the 30-day window keeps the failed row from yesterday and drops the old
    # one; the 'sent' row needs a provider event to count, so it stays quiet
    assert health['status'] == 'complete'
    assert [i['step'] for i in health['issues']] == ['a']


def test_business_report_quality_cache_roundtrip(db):
    import business_report_quality as q
    import business_report_trends as trends
    assert q._table_exists(db) is False
    assert trends._fact_check_by_day(
        db, datetime.now().date() - timedelta(days=1),
        datetime.now().date()) == {}
    q._ensure_schema(db)
    assert q._table_exists(db) is True
    record = {'receipt_id': 'r1', 'user_id': 'u', 'email': 'a@example.com',
              'sent_at': datetime.now(timezone.utc).isoformat(),
              'html_sha256': 'h', 'review_status': 'complete', 'grade': 'A',
              'findings': [], 'notes': []}
    q._persist_review(db, record)
    q._persist_review(db, dict(record, grade='B'))     # first one wins
    cached = q._cached_review(db, 'r1')
    assert cached and cached['grade'] == 'A'
    assert _run(db, 'SELECT COUNT(*) FROM business_report_quality_reviews')[0][0] == 1


def test_business_report_repairs_worklist(db):
    import business_report_quality as q
    import business_report_repairs as repairs
    q._ensure_schema(db)
    assert repairs.repair_snapshot(db) == {'status': 'unavailable'}
    repairs.ensure_schema(db)
    repairs.ensure_schema(db)                                    # idempotent
    with db._connection() as conn:
        assert {'origin', 'finding_key', 'class_key'} <= \
            db_portable.table_columns(conn, 'qa_findings')
    assert repairs.repair_snapshot(db)['status'] == 'complete'
    assert repairs.sync_quality_reviews(db)['status'] == 'complete'

    evidence = {'source_id': 'src-1', 'source_mailbox_user_id': 'u',
                'delivered_quote_sha256': 'd' * 64,
                'source_quote_sha256': 's' * 64}
    sent_at = datetime.now(timezone.utc).isoformat()
    finding = {'category': 'wrong_date', 'summary': 'Picture day is on the wrong date',
               'evidence': evidence}
    record = {'receipt_id': 'rcpt-1', 'user_id': 'u', 'email': 'a@example.com',
              'sent_at': sent_at, 'html_sha256': 'h',
              'review_status': 'complete', 'grade': 'C', 'findings': [finding],
              'notes': []}
    with db._connection() as conn:
        conn.execute(
            'INSERT INTO business_report_quality_reviews (receipt_id,user_id,email,'
            'sent_at,html_sha256,rubric_version,delivery_facts_json,source_ids_json,'
            'source_hashes_json,source_scope_complete,review_status,grade,'
            'findings_json,notes_json,reviewed_at) VALUES '
            '(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('rcpt-1', 'u', 'a@example.com', sent_at, 'h', 'v', '{}', '[]',
             json.dumps({'src-1': 'hash'}), 1, 'complete', 'C',
             json.dumps([finding]), '[]', sent_at))
    first = repairs.sync_quality_reviews(db)
    second = repairs.sync_quality_reviews(db)
    assert first['status'] == 'complete' and second['status'] == 'complete'
    assert second['inserted'] == 0          # ON CONFLICT DO NOTHING: once only
    assert _run(db, 'SELECT COUNT(*) FROM qa_findings WHERE origin = ?',
                ('business_report',))[0][0] == first['inserted'] <= 1
    classes = repairs.list_business_repair_classes(db)
    assert len(classes) == first['inserted']


def test_business_report_prepare_lease_is_exclusive(db):
    import business_report_prepare as prep
    prep._ensure_lease_schema(db)
    now = datetime.now(timezone.utc)
    assert prep._claim_lease(db, '2026-10-01', 'owner-a', now) is True
    assert prep._claim_lease(db, '2026-10-01', 'owner-b', now) is False
    prep._release_lease(db, '2026-10-01', 'owner-a')
    assert prep._claim_lease(db, '2026-10-01', 'owner-b', now) is True


# ---------------------------------------------------------------------------
# attachment_transcripts + briefing_checkpoints (they took a SQLite path)
# ---------------------------------------------------------------------------

def test_transcript_store_claim_complete_reuse_and_cleanup(db):
    import attachment_transcripts as att
    clock = {'now': datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc)}
    store = att.TranscriptStore(
        db=db, clock=lambda: clock['now'],
        encrypt=lambda t: 'enc:' + t, decrypt=lambda b: b[4:])
    first = store.begin('user-1', 'key-1', 'v1')
    assert first.status == 'claimed' and first.token
    assert store.begin('user-1', 'key-1', 'v1').status == 'busy'
    assert store.lookup('user-1', 'key-1', 'v1') is None
    assert store.complete('user-1', 'key-1', 'v1', 'the flyer says Friday',
                          token=first.token, caller='t', message_id='m1') is True
    again = store.begin('user-1', 'key-1', 'v1')
    assert again.hit and again.text == 'the flyer says Friday'
    # a complete row is never downgraded by a later complete()
    assert store.complete('user-1', 'key-1', 'v1', 'something else') is False
    assert store.lookup('user-1', 'key-1', 'v1') == 'the flyer says Friday'
    assert store.count() == 1 and store.count('user-1') == 1

    second = store.begin('user-1', 'key-2', 'v1')
    store.release('user-1', 'key-2', 'v1', second.token)
    assert store.count('user-1') == 1

    clock['now'] += timedelta(days=200)
    assert store.cleanup() == 1
    assert store.count() == 0
    store.begin('user-2', 'k', 'v')
    assert store.delete_user('user-2') == 1


def test_transcript_reuse_checks_the_account_email_on_either_engine(db, monkeypatch):
    import attachment_transcripts as att
    uid = _user(db, email='Alix@Example.com')
    other = _user(db, email='other@example.com')
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', '1')
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS', 'alix@example.com')
    monkeypatch.setattr(att, '_main_database', lambda path=None: db)
    assert att.reuse_enabled_for(uid) is True
    assert att.reuse_enabled_for(other) is False


class _Clock:
    def __init__(self):
        self.value = datetime(2026, 9, 11, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += timedelta(seconds=seconds)


def test_checkpoint_lease_save_load_finish_and_cascade(db):
    from briefing_checkpoints import Checkpoints, LeaseLostError
    clock = _Clock()
    store = Checkpoints(db, enabled=True, lease_seconds=30, clock=clock)
    claim = store.claim('family-a', '2026-09-11T08:00:00-04:00', 'daily', 1,
                        'worker-a', input_manifest={'sources': ['e1']},
                        pipeline_version='v1')
    assert claim.acquired
    busy = store.claim('family-a', '2026-09-11T08:00:00-04:00', 'daily', 1,
                       'worker-b', input_manifest={'sources': ['e1']},
                       pipeline_version='v1')
    assert not busy.acquired and busy.busy

    store.save(claim.build_id, claim.lease_token, 'gather', 'in-a', 1,
               {'events': [{'title': 'Picture day'}]})
    store.save_many(claim.build_id, claim.lease_token,
                    [('writer', 'in-b', 1, {'n': 2})])
    assert store.load(claim.build_id, 'gather', 'in-a', 1) == {
        'events': [{'title': 'Picture day'}]}
    assert store.load(claim.build_id, 'writer', 'in-b', 1) == {'n': 2}
    assert store.load(claim.build_id, 'gather', 'other', 1) is None

    clock.advance(20)
    assert store.renew(claim.build_id, claim.lease_token) is True
    assert store.renew(claim.build_id, 'not-the-token') is False
    with pytest.raises(LeaseLostError):
        store.save(claim.build_id, 'not-the-token', 'x', 'y', 1, {})

    store.finish(claim.build_id, claim.lease_token, 'completed')
    again = store.claim('family-a', '2026-09-11T08:00:00-04:00', 'daily', 1,
                        'worker-c', input_manifest={'sources': ['e1']},
                        pipeline_version='v1')
    assert not again.acquired and again.reason == 'terminal'

    clock.advance(10 * 24 * 3600)
    assert store.cleanup_terminal(older_than_seconds=3600) == 1
    # the build's checkpoints went with it (foreign-key cascade, both engines)
    assert _run(db, 'SELECT COUNT(*) FROM briefing_checkpoints')[0][0] == 0

    other = store.claim('family-z', '2026-09-12T08:00:00-04:00', 'daily', 1,
                        'worker-a', input_manifest={}, pipeline_version='v1')
    store.save(other.build_id, other.lease_token, 'gather', 'i', 1, {'a': 1})
    assert store.delete_owner('family-z') == 1
    assert _run(db, 'SELECT COUNT(*) FROM briefing_checkpoints')[0][0] == 0


def test_digest_checkpoint_binds_to_the_job_row_on_either_engine(db):
    import briefing_checkpoint_lifecycle as life
    uid = _user(db)
    job_id = uuid.uuid4().hex
    _run(db, 'INSERT INTO digest_jobs (id, user_id, status) VALUES (?, ?, ?)',
         (job_id, uid, 'running'))
    user = {'id': uid, 'household_id': None, 'timezone': 'America/New_York',
            'digest_time': '07:00'}
    claim = life.begin_digest_checkpoint(
        db, user, job_id, 'scheduled', enabled=True, start_heartbeat=False,
        now=datetime(2026, 9, 11, 11, 5, tzinfo=timezone.utc))
    assert claim.acquired
    row = _run(db, 'SELECT checkpoint_build_id, checkpoint_lease_token '
                   'FROM digest_jobs WHERE id = ?', (job_id,))[0]
    assert tuple(row) == (claim.build_id, claim.lease_token)
    ctx = life.context_for_claim(db, claim)
    ctx.save('gather', {'k': 1}, {'v': 1})
    assert ctx.load('gather', {'k': 1}) == {'v': 1}


# ---------------------------------------------------------------------------
# the Ledger shadow's read-only reader
# ---------------------------------------------------------------------------

def test_shadow_reader_is_read_only_on_either_engine(db, tmp_path, monkeypatch):
    from letter_ledger_shadow_reader import ShadowCustomerReader
    uid = _user(db, email='Reader@Example.com')
    if isinstance(db, Database):
        path = db.db_path
    else:
        monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
        monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
        path = tmp_path / 'unused.db'
    with ShadowCustomerReader(path) as reader:
        assert reader.user(uid)['email'] == 'Reader@Example.com'
        assert reader.user_by_email('reader@example.com')['id'] == uid
        assert reader.children(uid) == []
        assert reader.published_calendars('nope') == []
        with pytest.raises(db_portable.db_errors()):
            reader.connection.execute("UPDATE users SET email = 'x'")
