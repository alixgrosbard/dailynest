"""Dual-backend tests for the methods translated into database_pg.py in the
2026-09-09 translation session (docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md).

Same contract as tests/test_database_dual.py: every test runs against BOTH
`Database` (SQLite, always) and `PostgresDatabase` (skipped cleanly when no
test Postgres is reachable — set DATABASE_URL or PG_TEST_URL, see that
file's docstring for the local setup). A behavioural difference between
the two backends is a test failure here, not something a human notices.

Kept as its own file so the truncate list can grow with the newly covered
tables without editing the older file's fixture.
"""

import json
import os
import uuid
from datetime import datetime, timedelta

import pytest

from database import Database

try:
    import psycopg2
except ImportError:
    psycopg2 = None

PG_TEST_DSN = os.environ.get("PG_TEST_URL") or os.environ.get("DATABASE_URL")


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        conn = psycopg2.connect(PG_TEST_DSN)
        conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()

if _PG_AVAILABLE:
    from database_pg import PostgresDatabase

_PG_SKIP_REASON = (
    "no test Postgres reachable — set DATABASE_URL or PG_TEST_URL, "
    "see tests/test_database_dual.py's docstring for local setup"
)

_PG_TRUNCATE_TABLES = [
    'users', 'households', 'children', 'user_tokens', 'digest_jobs',
    'digest_history', 'digest_quality_events', 'held_digests',
    'family_ledger', 'judge_verdict_cache', 'judge_shadow_results',
    'census_bodies', 'scan_dispositions', 'render_manifests',
    'code_test_sends', 'lifecycle_sends', 'connect_tokens',
    'trial_experiment_log', 'trial_experiment_meta', 'partner_rewards',
    'onboarding_step_events', 'weekly_number_snapshots',
    'pending_events', 'action_items', 'digest_recipients',
    'texting_beta_requests', 'qa_findings',
]


def _truncate_pg(instance):
    with instance._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"TRUNCATE {', '.join(_PG_TRUNCATE_TABLES)} CASCADE")


@pytest.fixture(params=[
    'sqlite',
    pytest.param('postgres', marks=pytest.mark.skipif(
        not _PG_AVAILABLE, reason=_PG_SKIP_REASON)),
])
def db(request, tmp_path):
    backend = request.param
    if backend == 'sqlite':
        yield Database(db_path=str(tmp_path / "test.db"))
    else:
        instance = PostgresDatabase(dsn=PG_TEST_DSN)
        _truncate_pg(instance)
        yield instance
        _truncate_pg(instance)


def _is_pg(db_):
    return not isinstance(db_, Database)


def _ph(db_):
    return '?' if isinstance(db_, Database) else '%s'


def _make_user(db_, **overrides):
    kwargs = dict(email=f"{uuid.uuid4().hex}@example.com",
                  google_id=uuid.uuid4().hex, display_name="Test Parent")
    kwargs.update(overrides)
    return db_.create_user(**kwargs)


def _exec(db_, sql, params=()):
    """Raw write for test setup only; `sql` uses `?` and is rewritten for
    Postgres so one statement serves both backends."""
    if _is_pg(db_):
        sql = sql.replace('?', '%s')
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)


def _fetch_val(db_, sql, params=()):
    if _is_pg(db_):
        sql = sql.replace('?', '%s')
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        row = cursor.fetchone()
    return row[0] if row else None


def _iso_utc(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------------------
# Batch A: watchdog / recovery / one-shot claims / held-digest edit
# ---------------------------------------------------------------------------

def test_has_digest_job_since_sees_success_after_cutoff(db):
    uid = _make_user(db)
    job = db.create_digest_job(uid, trigger_source='scheduled')
    db.complete_digest_job(job, status='success')
    since = _iso_utc(datetime.utcnow() - timedelta(hours=1))
    assert db.has_digest_job_since(uid, since) is True
    # A cutoff in the future sees nothing.
    future = _iso_utc(datetime.utcnow() + timedelta(hours=1))
    assert db.has_digest_job_since(uid, future) is False


def test_has_digest_job_since_honours_statuses_and_exclude_triggers(db):
    uid = _make_user(db)
    job = db.create_digest_job(uid, trigger_source='signup_scan')
    db.complete_digest_job(job, status='success')
    since = _iso_utc(datetime.utcnow() - timedelta(hours=1))
    assert db.has_digest_job_since(uid, since) is True
    assert db.has_digest_job_since(
        uid, since, exclude_triggers=('signup_scan',)) is False
    assert db.has_digest_job_since(uid, since, statuses=('failed',)) is False


def test_has_quality_event_since(db):
    uid = _make_user(db)
    before = _iso_utc(datetime.utcnow() - timedelta(minutes=5))
    assert db.has_quality_event_since(uid, 'digest_missed_alert', before) is False
    db.log_quality_event(user_id=uid, kind='digest_missed_alert', detail='x')
    assert db.has_quality_event_since(uid, 'digest_missed_alert', before) is True
    assert db.has_quality_event_since(uid, 'other_kind', before) is False


def test_get_quality_events_for_days(db):
    uid = _make_user(db)
    db.log_quality_event(user_id=uid, kind='entitlement_gate', detail='d1',
                         severity='warn', user_email='a@example.com')
    db.log_quality_event(user_id=uid, kind='unrelated', detail='d2')
    today = datetime.utcnow().strftime('%Y-%m-%d')
    rows = db.get_quality_events_for_days([today], ['entitlement_gate'])
    assert len(rows) == 1
    assert rows[0]['detail'] == 'd1'
    assert set(rows[0]) >= {'user_id', 'user_email', 'kind', 'detail',
                            'severity', 'created_at'}
    assert db.get_quality_events_for_days([], ['entitlement_gate']) == []
    assert db.get_quality_events_for_days(['2000-01-01'], ['entitlement_gate']) == []


def test_claim_signup_confirmation_email_is_one_shot(db):
    uid = _make_user(db)
    assert db.claim_signup_confirmation_email(uid) is True
    assert db.claim_signup_confirmation_email(uid) is False
    assert db.claim_signup_confirmation_email('') is False


def test_claim_quiet_start_email_is_one_shot(db):
    uid = _make_user(db)
    assert db.claim_quiet_start_email(uid) is True
    assert db.claim_quiet_start_email(uid) is False
    assert db.claim_quiet_start_email(None) is False


def test_update_held_digest_content_only_while_held(db):
    uid = _make_user(db)
    hold_id = db.create_held_digest(uid, 'p@example.com', '[]', '<p>old</p>',
                                    subject='Old', text_body='old text')
    assert db.update_held_digest_content(hold_id) is False  # nothing to set
    assert db.update_held_digest_content(hold_id, html='<p>new</p>',
                                         subject='New') is True
    row = db.get_held_digest(hold_id)
    assert row['html'] == '<p>new</p>'
    assert row['subject'] == 'New'
    assert row['text_body'] == 'old text'
    _exec(db, "UPDATE held_digests SET status = 'released' WHERE id = ?",
          (hold_id,))
    assert db.update_held_digest_content(hold_id, html='<p>again</p>') is False


# ---------------------------------------------------------------------------
# Batch A: family ledger
# ---------------------------------------------------------------------------

def test_ledger_evidence_roundtrip_and_dedup(db):
    uid = _make_user(db)
    assert db.add_ledger_evidence(uid, 'org:soccer', 'payment',
                                  org_name='Soccer Club',
                                  evidence_email_id='m1',
                                  evidence_subject='Receipt',
                                  evidence_date='2026-09-01T10:00:00',
                                  kid_name='Jack') is True
    # Same fact again is a no-op on both backends.
    assert db.add_ledger_evidence(uid, 'org:soccer', 'payment',
                                  evidence_email_id='m1',
                                  kid_name='Jack') is False
    assert db.add_ledger_evidence('', 'org:soccer', 'payment') is False
    rows = db.get_ledger_entries_for_user(uid)
    assert len(rows) == 1
    assert rows[0]['org_key'] == 'org:soccer'
    assert rows[0]['kid_name'] == 'Jack'
    assert float(rows[0]['strength']) == 1.0
    assert db.family_uses_org(uid, 'org:soccer') is True
    assert db.family_uses_org(uid, 'org:other') is False
    assert db.ledger_kid_for_org(uid, 'org:soccer') == 'Jack'


def test_ledger_mention_is_not_enrollment_and_two_kids_abstain(db):
    uid = _make_user(db)
    assert db.add_ledger_evidence(uid, 'org:dance', 'mention',
                                  evidence_email_id='m2', kid_name='Lucie')
    assert db.family_uses_org(uid, 'org:dance') is False
    assert db.ledger_kid_for_org(uid, 'org:dance') == 'Lucie'
    assert db.add_ledger_evidence(uid, 'org:dance', 'registration',
                                  evidence_email_id='m3', kid_name='Jack')
    assert db.family_uses_org(uid, 'org:dance') is True
    assert db.ledger_kid_for_org(uid, 'org:dance') is None   # ambiguous


def test_ledger_revoke_hides_row_and_is_one_shot(db):
    uid = _make_user(db)
    db.add_ledger_evidence(uid, 'org:camp', 'registration',
                           evidence_email_id='m4', kid_name='Jack')
    entry_id = db.get_ledger_entries_for_user(uid)[0]['id']
    assert db.revoke_ledger_entry(entry_id, reason='wrong org') is True
    assert db.revoke_ledger_entry(entry_id) is False
    assert db.get_ledger_entries_for_user(uid) == []
    revoked = db.get_ledger_entries_for_user(uid, include_revoked=True)
    assert len(revoked) == 1 and revoked[0]['revoked_reason'] == 'wrong org'
    assert db.family_uses_org(uid, 'org:camp') is False


def test_ledger_reads_union_the_household(db):
    primary = _make_user(db)
    partner = _make_user(db)
    hh = db.get_user(primary)['household_id']
    db.update_user(partner, household_id=hh, role='partner')
    db.add_ledger_evidence(partner, 'org:piano', 'payment',
                           evidence_email_id='m5', kid_name='Lucie')
    assert db._household_user_ids(primary)[0] == hh
    assert set(db._household_user_ids(primary)[1]) == {primary, partner}
    assert db.family_uses_org(primary, 'org:piano') is True
    assert db.ledger_kid_for_org(primary, 'org:piano') == 'Lucie'
    assert len(db.get_ledger_entries_for_user(primary)) == 1


# ---------------------------------------------------------------------------
# Batch A: judge cache + shadow
# ---------------------------------------------------------------------------

def test_judge_cache_put_get_and_replace(db):
    assert db.get_judge_cached_verdict('h1') is None
    assert db.put_judge_cached_verdict('h1', 'm', 'v1', 'raw one') is True
    got = db.get_judge_cached_verdict('h1')
    assert got['raw_response'] == 'raw one'
    assert got['prompt_version'] == 'v1'
    assert got['verdict_json'] is None
    # Replace keeps ONE row and takes the new payload.
    assert db.put_judge_cached_verdict('h1', 'm', 'v2', 'raw two',
                                       verdict_json='{"k":1}') is True
    got = db.get_judge_cached_verdict('h1')
    assert got['raw_response'] == 'raw two'
    assert got['prompt_version'] == 'v2'
    assert got['verdict_json'] == '{"k":1}'
    assert _fetch_val(db, "SELECT COUNT(*) FROM judge_verdict_cache") == 1
    assert db.put_judge_cached_verdict('h2', 'm', 'v', '   ') is False
    assert db.get_judge_cached_verdict('') is None


def test_judge_shadow_record_and_read(db):
    uid = _make_user(db)
    assert db.add_judge_shadow_result('h1', 'keep', 'hide', False,
                                      sonnet_model='s', shadow_model='h',
                                      disagreement_detail='diff',
                                      user_id=uid) is True
    assert db.add_judge_shadow_result('h2', 'keep', 'keep', True) is True
    assert db.add_judge_shadow_result('', 'keep', 'keep', True) is False
    rows = db.get_judge_shadow_rows(days=1)
    assert [r['input_hash'] for r in rows] == ['h2', 'h1'] or \
        {r['input_hash'] for r in rows} == {'h1', 'h2'}
    by_hash = {r['input_hash']: r for r in rows}
    assert int(by_hash['h1']['agree']) == 0
    assert int(by_hash['h2']['agree']) == 1
    assert by_hash['h1']['disagreement_detail'] == 'diff'
    assert db.get_judge_shadow_rows(days=1, limit=1)


# ---------------------------------------------------------------------------
# Batch A: census bodies + census-grader window reads
# ---------------------------------------------------------------------------

def test_census_bodies_upsert_cap_and_read(db):
    uid = _make_user(db)
    assert db.census_bodies_bytes() == 0
    long_body = 'x' * (db.CENSUS_BODY_CHARS_CAP + 50)
    n = db.log_census_bodies_batch([
        (uid, 'g1', '2026-09-01', 'Subj', 'a@b.c', long_body, True),
        (uid, 'g2', None, None, None, 'short', False),
        (None, 'g3', None, None, None, 'dropped', False),
    ])
    assert n == 2
    got = db.get_census_bodies(uid)
    assert set(got) == {'g1', 'g2'}
    assert len(got['g1']['body']) == db.CENSUS_BODY_CHARS_CAP
    assert got['g1']['body_chars'] == db.CENSUS_BODY_CHARS_CAP
    assert int(got['g1']['parser_truncated']) == 1
    assert db.census_bodies_bytes() == db.CENSUS_BODY_CHARS_CAP + 5
    # Re-scan of the same gmail_id is the same fact: upsert, not a twin.
    assert db.log_census_bodies_batch([
        (uid, 'g2', None, 'New subject', None, 'longer body', False)]) == 1
    got = db.get_census_bodies(uid, gmail_ids=['g2', 'missing'])
    assert set(got) == {'g2'}
    assert got['g2']['body'] == 'longer body'
    assert got['g2']['subject'] == 'New subject'
    assert _fetch_val(db, "SELECT COUNT(*) FROM census_bodies") == 2
    assert db.log_census_bodies_batch([]) == 0


def test_census_bodies_budget_refuses_batch(db, monkeypatch):
    uid = _make_user(db)
    db.log_census_bodies_batch([(uid, 'g1', None, None, None, 'abc', False)])
    monkeypatch.setattr(type(db), 'CENSUS_BODY_BYTES_BUDGET', 3)
    assert db.log_census_bodies_batch(
        [(uid, 'g2', None, None, None, 'more', False)]) == 0
    assert set(db.get_census_bodies(uid)) == {'g1'}


def test_scan_dispositions_window_and_truncations(db):
    uid = _make_user(db)
    db.log_scan_dispositions_batch([
        (uid, 'g1', 'captured', 'tier4', '4', 's@x.y', 'Hello'),
        (uid, None, 'truncated', 'max_fetch', '412', None, None),
    ])
    today = datetime.utcnow().strftime('%Y-%m-%d')
    tomorrow = (datetime.utcnow() + timedelta(days=1)).strftime('%Y-%m-%d')
    rows = db.get_scan_dispositions_for_window(uid, today, tomorrow)
    assert [r['disposition'] for r in rows] == ['captured', 'truncated']
    assert db.get_scan_dispositions_for_window(uid, tomorrow, tomorrow) == []
    trunc = db.get_max_fetch_truncations_since(hours=1)
    assert len(trunc) == 1
    assert trunc[0]['tier'] == '412'
    assert trunc[0]['user_id'] == uid


def test_render_manifests_window_uses_local_date_then_sent_day(db):
    uid = _make_user(db)
    today = datetime.utcnow().strftime('%Y-%m-%d')
    tomorrow = (datetime.utcnow() + timedelta(days=1)).strftime('%Y-%m-%d')
    a = db.insert_render_manifest(uid, 'sent', local_date='2026-01-15',
                                  rows_json='[1]')
    b = db.insert_render_manifest(uid, 'sent', local_date=None,
                                  rows_json='[2]')
    jan = db.get_render_manifests_for_window(uid, '2026-01-01', '2026-02-01')
    assert [r['id'] for r in jan] == [a]
    assert jan[0]['rows_json'] == '[1]'
    now_rows = db.get_render_manifests_for_window(uid, today, tomorrow)
    assert [r['id'] for r in now_rows] == [b]


# ---------------------------------------------------------------------------
# Batch A: QA finding repairs + entitlement warning evidence
# ---------------------------------------------------------------------------

def test_finding_repairs_roundtrip(db):
    assert db.get_finding_repairs() == {}
    assert db.record_finding_repaired('fp-1', note='fixed the thing',
                                      user_email='q@example.com') is True
    assert db.record_finding_repaired('') is False
    repairs = db.get_finding_repairs(lookback_days=1)
    assert set(repairs) == {'fp-1'}
    stamp = repairs['fp-1']
    # Documented shape: 'YYYY-MM-DD HH:MM:SS' on both backends.
    datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
    detail = json.loads(_fetch_val(
        db, "SELECT detail FROM digest_quality_events WHERE kind = 'finding_repaired'"))
    assert detail['fp'] == 'fp-1' and detail['note'] == 'fixed the thing'


# ---------------------------------------------------------------------------
# Batch A: short-lived operational claims
# ---------------------------------------------------------------------------

def test_claim_code_test_send_ttl_and_owner_release(db):
    assert db.claim_code_test_send_ttl('k1', 'worker-a', ttl_seconds=600) is True
    assert db.claim_code_test_send_ttl('k1', 'worker-b', ttl_seconds=600) is False
    # Only the owner may release.
    assert db.release_code_test_send_if_owner('k1', 'worker-b') is False
    assert db.release_code_test_send_if_owner('k1', 'worker-a') is True
    assert db.release_code_test_send_if_owner('k1', 'worker-a') is False
    assert db.release_code_test_send_if_owner('', 'worker-a') is False
    # A stale claim (older than the TTL) is reclaimable by anyone.
    assert db.claim_code_test_send_ttl('k2', 'worker-a', ttl_seconds=600) is True
    old = _iso_utc(datetime.utcnow() - timedelta(hours=1))
    _exec(db, "UPDATE code_test_sends SET done_at = ? WHERE send_key = ?",
          (old, 'k2'))
    assert db.claim_code_test_send_ttl('k2', 'worker-b', ttl_seconds=600) is True
    assert _fetch_val(db, "SELECT email FROM code_test_sends WHERE send_key = ?",
                      ('k2',)) == 'worker-b'
