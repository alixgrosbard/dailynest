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
    'texting_beta_requests', 'qa_findings', 'app_state',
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
    uid = _make_user(db)
    other = _make_user(db)
    assert db.get_judge_cached_verdict('h1', user_id=uid) is None
    assert db.put_judge_cached_verdict('h1', 'm', 'v1', 'raw one',
                                       user_id=uid) is True
    got = db.get_judge_cached_verdict('h1', user_id=uid)
    assert got['raw_response'] == 'raw one'
    assert got['prompt_version'] == 'v1'
    assert got['verdict_json'] is None
    # Another account never receives this answer.
    assert db.get_judge_cached_verdict('h1', user_id=other) is None
    # Replace keeps ONE row and takes the new payload.
    assert db.put_judge_cached_verdict('h1', 'm', 'v2', 'raw two',
                                       verdict_json='{"k":1}',
                                       user_id=uid) is True
    got = db.get_judge_cached_verdict('h1', user_id=uid)
    assert got['raw_response'] == 'raw two'
    assert got['prompt_version'] == 'v2'
    assert got['verdict_json'] == '{"k":1}'
    assert _fetch_val(db, "SELECT COUNT(*) FROM judge_verdict_cache") == 1
    assert db.put_judge_cached_verdict('h2', 'm', 'v', '   ',
                                       user_id=uid) is False
    assert db.get_judge_cached_verdict('', user_id=uid) is None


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


# ---------------------------------------------------------------------------
# Batch B: entitlement warning evidence (needs mark_trial_ending_email_sent)
# ---------------------------------------------------------------------------

def test_entitlement_warning_evidence_bounds(db):
    uid = _make_user(db)
    ends = datetime.now() + timedelta(days=2)
    db.update_user(uid, trial_ends_at=ends.isoformat())
    # No stamp yet -> not warned.
    ev = db.entitlement_warning_evidence(uid)
    assert ev == {'warned': False, 'at': None, 'email': None}
    db.mark_trial_ending_email_sent(uid)
    ev = db.entitlement_warning_evidence(uid)
    assert ev['warned'] is True
    assert ev['email'] == db.get_user(uid)['email']
    assert isinstance(ev['at'], str) and datetime.fromisoformat(ev['at'])
    # The household form finds the same member.
    hh = db.get_user(uid)['household_id']
    assert db.entitlement_warning_evidence(uid, household_id=hh)['warned'] is True
    # A checkout means the lapse is not a trial expiry: stamp ignored.
    db.update_user_billing(uid, stripe_customer_id='cus_1')
    assert db.entitlement_warning_evidence(uid)['warned'] is False


def test_entitlement_warning_evidence_ignores_stale_stamp(db):
    uid = _make_user(db)
    db.mark_trial_ending_email_sent(uid)
    # Trial pushed a year out: the old stamp is about a different lapse.
    far = datetime.now() + timedelta(days=365)
    db.update_user(uid, trial_ends_at=far.isoformat())
    assert db.entitlement_warning_evidence(uid)['warned'] is False
    # The courtesy stamp alone is never evidence.
    uid2 = _make_user(db)
    db.update_user(uid2, trial_ends_at=(datetime.now() + timedelta(days=1)).isoformat())
    db.mark_trial_ending_email_sent(uid2, courtesy=True)
    assert db.entitlement_warning_evidence(uid2)['warned'] is False


# ---------------------------------------------------------------------------
# Batch B: identity attach + connect tokens
# ---------------------------------------------------------------------------

def test_attach_google_identity_guards(db):
    uid = _make_user(db, google_id='pending:abc')
    assert db.attach_google_identity(uid, 'g-real') is True
    # Re-attaching the same id is idempotent; a different one is refused.
    assert db.attach_google_identity(uid, 'g-real') is True
    assert db.attach_google_identity(uid, 'g-other') is False
    assert db.get_user(uid)['google_id'] == 'g-real'
    # A google_id already owned by another account is a refusal, not a crash.
    other = _make_user(db, google_id='pending:xyz')
    assert db.attach_google_identity(other, 'g-real') is False
    assert db.attach_google_identity('', 'g') is False


def test_connect_token_lifecycle(db):
    uid = _make_user(db)
    raw = db.mint_connect_token(uid)
    assert isinstance(raw, str) and len(raw) > 20
    assert db.fetch_connect_token(raw)['user_id'] == uid
    assert db.fetch_connect_token('nope') is None
    assert db.verify_connect_token(raw) == uid
    # A second mint does not revoke the first.
    raw2 = db.mint_connect_token(uid)
    assert db.verify_connect_token(raw) == uid
    # Consume is single-use.
    assert db.consume_connect_token(raw) is True
    assert db.consume_connect_token(raw) is False
    assert db.verify_connect_token(raw) is None
    # Revoke the rest.
    assert db.revoke_connect_tokens_for_user(uid) == 1
    assert db.verify_connect_token(raw2) is None
    assert db.revoke_connect_tokens_for_user(uid) == 0
    with pytest.raises(ValueError):
        db.mint_connect_token('')


def test_connect_token_expiry(db):
    uid = _make_user(db)
    raw = db.mint_connect_token(uid, ttl_days=0)
    # ttl_days=0 stamps expires_at = now, which is already in the past.
    assert db.verify_connect_token(raw) is None
    assert db.fetch_connect_token(raw) is not None


# ---------------------------------------------------------------------------
# Batch B: card-before-trial experiment
# ---------------------------------------------------------------------------

def test_set_trial_card_arm_is_sticky(db):
    uid = _make_user(db)
    assert db.set_trial_card_arm(uid, 'bogus') is False
    assert db.set_trial_card_arm(uid, 'card') is True
    assert db.set_trial_card_arm(uid, 'no_card') is False
    log = db.get_trial_experiment_log(uid)
    assert log['arm'] == 'card' and log['assigned_at'] is not None
    assert db.get_trial_experiment_log('missing') is None


def test_assign_trial_card_arm_with_force_quota(db):
    db.sync_trial_force_quota('burst-1', 1)
    assert db.get_trial_force_remaining() == 1
    assert db.get_trial_force_state() == {'remaining': 1, 'applied_value': 'burst-1'}
    # Same env string on restart: no refill.
    db.sync_trial_force_quota('burst-1', 5)
    assert db.get_trial_force_remaining() == 1
    a, b = _make_user(db), _make_user(db)
    assert db.assign_trial_card_arm(a, 'card') == ('no_card', True)
    assert db.get_trial_force_remaining() == 0
    assert db.assign_trial_card_arm(b, 'card') == ('card', False)
    # Sticky: a re-assign returns the existing arm without spending a slot.
    assert db.assign_trial_card_arm(a, 'card') == ('no_card', False)
    assert db.assign_trial_card_arm('missing', 'card') == (None, False)
    assert db.assign_trial_card_arm(b, 'bogus') == (None, False)
    assert int(db.get_trial_experiment_log(a)['forced_no_card']) == 1
    # A new env string replaces the quota; unset cancels it.
    db.sync_trial_force_quota('burst-2', 3)
    assert db.get_trial_force_remaining() == 3
    db.sync_trial_force_quota('', 0)
    assert db.get_trial_force_state() == {'remaining': 0, 'applied_value': ''}


def test_trial_experiment_events_funnel_and_retention(db):
    a, b = _make_user(db), _make_user(db)
    db.set_trial_card_arm(a, 'card')
    db.set_trial_card_arm(b, 'no_card')
    assert db.mark_trial_experiment_event(a, 'trial_started_at') is True
    assert db.mark_trial_experiment_event(a, 'trial_started_at') is False
    assert db.mark_trial_experiment_event(a, 'not_a_field') is False
    db.mark_trial_experiment_event(b, 'trial_started_at')
    db.mark_trial_experiment_event(b, 'paid_at')
    open_trials = db.list_trial_experiment_open_trials()
    assert [r['user_id'] for r in open_trials] == [a]
    funnel = {r['arm']: r for r in db.get_trial_experiment_funnel()}
    assert int(funnel['card']['trial_started']) == 1
    assert int(funnel['no_card']['paid']) == 1
    assert int(funnel['card']['forced_no_card']) == 0
    # a is still in trial (no end clock); b ended paid.
    db.update_user(a, trial_ends_at=(datetime.now() + timedelta(days=10)).isoformat())
    ret = {r['arm']: r for r in db.get_trial_experiment_retention()}
    assert ret['card']['still_in_trial'] == 1 and ret['card']['stay_rate_pct'] is None
    assert ret['no_card']['ended'] == 1 and ret['no_card']['stay_rate_pct'] == 100.0
    # An expired clock with no stamp counts as expired.
    db.update_user(a, trial_ends_at=(datetime.now() - timedelta(days=1)).isoformat())
    ret = {r['arm']: r for r in db.get_trial_experiment_retention()}
    assert ret['card']['expired'] == 1 and ret['card']['stay_rate_pct'] == 0.0


# ---------------------------------------------------------------------------
# Batch B: onboarding funnel + partner rewards
# ---------------------------------------------------------------------------

def test_onboarding_steps_count_distinct_visitors(db):
    db.log_onboarding_step('anon:1', 'landing')
    db.log_onboarding_step('anon:1', 'landing')
    db.log_onboarding_step('anon:2', 'landing')
    db.log_onboarding_step('anon:2', 'kids')
    db.log_onboarding_step('anon:2', 'not-a-step')
    funnel = db.get_onboarding_funnel_by_step(days=1)
    assert funnel['landing'] == 2 and funnel['kids'] == 1 and funnel['plan'] == 0
    assert set(funnel) == set(db.ONBOARDING_STEPS)


def test_partner_rewards_claim_grant_count_list(db):
    uid = _make_user(db, signup_cohort='partner:lindsay')
    assert db.claim_partner_reward('lindsay', uid) is True
    assert db.claim_partner_reward('lindsay', uid) is False
    assert db.count_partner_rewards('lindsay') == 1
    assert db.count_partner_rewards('lindsay', granted_only=True) == 0
    db.mark_partner_reward_granted('lindsay', uid, 'coupon', 'cpn_1')
    assert db.count_partner_rewards('lindsay', granted_only=True) == 1
    rows = db.list_partner_signups('partner:lindsay', partner_slug='lindsay')
    assert len(rows) == 1
    assert rows[0]['partner_credited'] is True and rows[0]['credit_kind'] == 'coupon'
    assert rows[0]['is_paying'] is False and rows[0]['active'] is True
    assert db.list_partner_signups('') == []
    assert db.list_partner_signups('partner:nobody') == []


def test_list_promo_price_exposure(db):
    uid = _make_user(db, signup_cohort='promo')
    db.update_user(uid, trial_ends_at=(datetime.now() + timedelta(days=20)).isoformat())
    today = datetime.now().strftime('%Y-%m-%d')
    cutoff = (datetime.now() + timedelta(days=5)).strftime('%Y-%m-%d')
    rows = db.list_promo_price_exposure(today, cutoff)
    assert [r['email'] for r in rows] == [db.get_user(uid)['email']]
    assert rows[0]['arm'] == 'unassigned' and rows[0]['started_checkout'] is False
    # A subscription already prices the account: excluded.
    db.update_user_billing(uid, stripe_subscription_id='sub_1')
    assert db.list_promo_price_exposure(today, cutoff) == []


# ---------------------------------------------------------------------------
# Batch B: trial-ending notice eligibility
# ---------------------------------------------------------------------------

def _trial_user(db, days_out, **kw):
    uid = _make_user(db)
    db.update_user(uid, onboarding_complete=1,
                   trial_ends_at=(datetime.now() + timedelta(days=days_out)).isoformat(),
                   **kw)
    return uid


def test_trial_ending_eligibility_window(db):
    inside = _trial_user(db, 3)
    outside = _trial_user(db, 10)
    past = _trial_user(db, -1)
    grand = _trial_user(db, 3, grandfathered=1)
    rows = db.get_trial_ending_eligible_users()
    assert [r['id'] for r in rows] == [inside]
    assert isinstance(rows[0]['trial_end_dt'], datetime)
    assert {'email', 'timezone', 'stripe_customer_id', 'digests_stopped_at'} <= set(rows[0])
    # The 4-day stamp closes the door; so does the courtesy stamp.
    db.mark_trial_ending_email_sent(inside)
    assert db.get_trial_ending_eligible_users() == []
    courtesy = _trial_user(db, 3)
    db.mark_trial_ending_email_sent(courtesy, courtesy=True)
    assert db.get_trial_ending_eligible_users() == []
    # The courtesy notice has its OWN stamp: `inside` (4-day warning sent,
    # no courtesy stamp) is still courtesy-eligible; `courtesy` is not.
    assert [r['id'] for r in db.get_trial_courtesy_eligible_users(lead_days=4)] == [inside]
    with pytest.raises(ValueError):
        db._trial_ending_candidates('trial_ends_at', 4)


def test_trial_ending_final_requires_gap_after_first(db):
    uid = _trial_user(db, 1)
    assert db.get_trial_ending_final_eligible_users() == []   # no first notice
    db.mark_trial_ending_email_sent(uid)
    assert db.get_trial_ending_final_eligible_users() == []   # too soon
    old = (datetime.now() - timedelta(hours=30)).isoformat()
    _exec(db, "UPDATE users SET trial_ending_email_sent_at = ? WHERE id = ?",
          (old, uid))
    assert [r['id'] for r in db.get_trial_ending_final_eligible_users()] == [uid]
    db.mark_trial_ending_email_sent(uid, final=True)
    assert db.get_trial_ending_final_eligible_users() == []


def test_mark_connect_stall_alerted(db):
    uid = _make_user(db)
    db.mark_connect_stall_alerted(uid)
    assert _fetch_val(db, "SELECT connect_stall_alerted_at FROM users WHERE id = ?",
                      (uid,)) is not None


# ---------------------------------------------------------------------------
# Batch B: lifecycle send log, reconnect episodes, dunning
# ---------------------------------------------------------------------------

def test_insert_lifecycle_send_claim_rules(db):
    uid = _make_user(db)
    key = dict(user_id=uid, campaign='reconnect', step='2', episode_id='ep1')
    assert db.insert_lifecycle_send(id='s1', send_status='claimed', **key) is True
    # A fresh claim is in flight: refuse.
    assert db.insert_lifecycle_send(id='s2', send_status='claimed', **key) is False
    db.update_lifecycle_send_status(uid, 'reconnect', '2', 'ep1', 'sent',
                                    provider_message_id='msg-1')
    row = db.get_lifecycle_send(uid, 'reconnect', '2', 'ep1')
    assert row['send_status'] == 'sent' and row['provider_message_id'] == 'msg-1'
    assert db.lifecycle_send_exists(uid, 'reconnect', '2', 'ep1') is True
    assert db.insert_lifecycle_send(id='s3', send_status='claimed', **key) is False
    assert len(db.list_lifecycle_sends(uid, 'reconnect', '2')) == 1
    # A failed row is retaken in place (no second row).
    db.update_lifecycle_send_status(uid, 'reconnect', '2', 'ep1', 'failed')
    assert db.lifecycle_send_exists(uid, 'reconnect', '2', 'ep1') is False
    assert db.insert_lifecycle_send(id='s4', send_status='claimed',
                                    trigger='retry', **key) is True
    assert _fetch_val(db, "SELECT COUNT(*) FROM lifecycle_sends") == 1
    assert db.get_lifecycle_send(uid, 'reconnect', '2', 'ep1')['trigger'] == 'retry'
    # A stale claim (older than 15 minutes) is retryable.
    stale = (datetime.utcnow() - timedelta(minutes=20)).isoformat()
    _exec(db, "UPDATE lifecycle_sends SET created_at = ? WHERE id = ?", (stale, 's1'))
    assert db.insert_lifecycle_send(id='s5', send_status='claimed', **key) is True
    assert db.get_lifecycle_send(uid, 'nope', '2', 'ep1') is None
    assert db.list_lifecycle_sends(uid, 'reconnect', '2') == []


def test_reconnect_episode_and_reauth_paused(db):
    uid = _make_user(db)
    ep = db.ensure_reconnect_episode(uid)
    assert ep and db.ensure_reconnect_episode(uid) == ep
    assert db.get_user(uid)['reconnect_episode_id'] == ep
    assert db.get_reauth_paused_users() == []
    db.mark_reauth_required(uid)
    paused = db.get_reauth_paused_users()
    assert [r['id'] for r in paused] == [uid]
    assert paused[0]['reauth_required_at'] is not None
    assert {'google_id', 'reconnect_episode_id', 'reauth_email_sent_at'} <= set(paused[0])


def test_stamp_onboarding_completed_and_household_count(db):
    uid = _make_user(db)
    assert db.stamp_onboarding_completed(uid) is True
    assert db.stamp_onboarding_completed(uid) is False
    hh = db.get_user(uid)['household_id']
    assert db.count_active_household_members(hh) == 1
    partner = _make_user(db)
    db.update_user(partner, household_id=hh, role='partner')
    assert db.count_active_household_members(hh) == 2
    db.update_user(partner, is_active=0)
    assert db.count_active_household_members(hh) == 1
    assert db.count_active_household_members('') == 0


def test_payment_dunning_episode(db):
    uid = _make_user(db)
    assert db.list_open_payment_dunning() == []
    db.set_payment_dunning(uid, 'inv_1')
    rows = db.list_open_payment_dunning()
    assert [r['id'] for r in rows] == [uid]
    started = rows[0]['payment_dunning_started_at']
    assert started is not None
    # A Stripe retry of the same episode keeps the original start stamp.
    db.set_payment_dunning(uid, 'inv_1')
    assert db.list_open_payment_dunning()[0]['payment_dunning_started_at'] == started
    db.clear_payment_dunning(uid)
    assert db.list_open_payment_dunning() == []
    db.set_payment_dunning('', 'x')
    db.clear_payment_dunning('')


# ---------------------------------------------------------------------------
# Batch C: inbound SMS corrections
# ---------------------------------------------------------------------------

def _sms_rows(db, uid, src='sms-abc'):
    db.add_pending_event(event_id=uuid.uuid4().hex, title='Tie-dye day',
                         start_time='2026-10-01', user_id=uid,
                         source_email_id=src, child_name='Family')
    db.add_action_item(item_id=uuid.uuid4().hex, task='Bring a white shirt',
                       user_id=uid, deadline='2026-09-30',
                       source_email_id=src, child_name='Jack')


def test_sms_source_items_attribute_rename_undo(db):
    uid = _make_user(db)
    _sms_rows(db, uid)
    items = db.get_sms_source_items(uid, 'sms-abc')
    assert {(i['kind'], i['title']) for i in items} == {
        ('event', 'Tie-dye day'), ('action', 'Bring a white shirt')}
    assert db.get_sms_source_items(uid, 'other') == []
    # Fill-blanks-only: the Family event is relabelled, Jack's to-do is not.
    assert db.attribute_sms_items_to_kid(uid, 'sms-abc', 'Lucie') == 1
    # overwrite=True also replaces the real prior name.
    assert db.attribute_sms_items_to_kid(uid, 'sms-abc', 'Lucie', overwrite=True) == 2
    kids = {i['child_name'] for i in db.get_sms_source_items(uid, 'sms-abc')}
    assert kids == {'Lucie'}
    assert _fetch_val(db, "SELECT kid_write_source FROM action_items WHERE user_id = ?",
                      (uid,)) == 'user'
    assert db.attribute_sms_items_to_kid(uid, 'sms-abc', '  ') == 0
    assert db.rename_sms_source_title(uid, 'sms-abc', 'Spirit day') == 2
    assert {i['title'] for i in db.get_sms_source_items(uid, 'sms-abc')} == {'Spirit day'}
    assert db.undo_sms_source(uid, 'sms-abc') == 2
    assert db.undo_sms_source(uid, 'sms-abc') == 0
    assert db.get_sms_source_items(uid, 'sms-abc') == []
    assert db.rename_sms_source_title(uid, 'sms-abc', 'x') == 0   # hidden rows untouched
    assert _fetch_val(db, "SELECT hidden_reason FROM pending_events WHERE user_id = ?",
                      (uid,)) == 'user_undo'


# Batch C: weekly number snapshots -- test_weekly_number_snapshot_lifecycle
# removed 2026-09-19 (Postgres-twin restore session). weekly_number.py,
# cron_weekly_number.py and the four snapshot methods on both `Database`
# and `PostgresDatabase` were retired 2026-09-16 ("Delete retired Digest
# 1.0 infrastructure", `a56c3f8b`) -- Digest 1.0-era infrastructure with
# no place in the Digest-2.0-only product. The table's migration (0023)
# stays as historical schema record; see tests/test_schema_drift.py's
# _KNOWN_RETIRED_MIGRATION_TABLES.

# ---------------------------------------------------------------------------
# Batch C: grade-ask stamps, texting beta, account audits
# ---------------------------------------------------------------------------

def test_grade_ask_stamps(db):
    uid = _make_user(db)
    assert db.mark_grade_ask_sent(uid) is True
    assert db.mark_grade_ask_sent(uid) is False
    assert db.mark_grade_prompt_dismissed(uid) is True
    assert db.mark_grade_prompt_dismissed('missing') is False


def test_has_texting_beta_request(db):
    assert db.has_texting_beta_request('nobody@example.com') is False
    assert db.has_texting_beta_request('') is False
    db.record_texting_beta_request('Beta@Example.com', '+15555550100')
    assert db.has_texting_beta_request(' beta@example.com ') is True


def test_account_status_for_emails(db):
    owner = _make_user(db)
    owner_email = db.get_user(owner)['email']
    db.add_child(owner, 'Jack')
    db.add_recipient(owner, 'karina@example.com', 'Karina', relationship='co-parent')
    rows = db.get_account_status_for_emails(
        ['', owner_email.upper(), 'karina@example.com', 'nobody@example.com'])
    assert [r['email'] for r in rows] == [
        owner_email, 'karina@example.com', 'nobody@example.com']
    own = rows[0]
    assert own['own_user']['id'] == owner
    assert own['own_children_count'] == 1
    assert own['own_has_token'] is False
    assert own['own_total_digests_sent'] == 0
    rec = rows[1]
    assert rec['own_user'] is None
    assert len(rec['recipient_of']) == 1
    assert rec['recipient_of'][0]['owner_email'] == owner_email
    assert rows[2] == {'email': 'nobody@example.com', 'own_user': None,
                       'own_children_count': 0, 'own_has_token': False,
                       'own_total_digests_sent': 0,
                       'own_household_other_members': [], 'recipient_of': []}


def test_gmail_broken_users_audit_shape(db):
    live = _make_user(db)
    pending = _make_user(db, google_id='pending:abc')
    rows = db.get_gmail_broken_users_audit()
    ids = {r['id'] for r in rows}
    assert live in ids and pending not in ids
    row = next(r for r in rows if r['id'] == live)
    assert not row['has_access_token']
    assert row['total_digests_sent'] == 0
    assert row['last_job_status'] is None
    assert {'refresh_token_raw', 'token_updated_at', 'last_digest_at',
            'skipped_reauth_count', 'last_reconnect_lifecycle_sent_at',
            'pause_until'} <= set(row)


# ---------------------------------------------------------------------------
# Batch C: orphaned references + remediation sweeps
# ---------------------------------------------------------------------------

def test_orphaned_user_refs_scan_and_cleanup(db):
    uid = _make_user(db)
    inviter = _make_user(db)
    assert db.find_orphaned_user_refs() == {}
    db.update_user(uid, invited_by_user_id=inviter)
    # The inviter's row goes away underneath the self-reference.
    if _is_pg(db):
        # Postgres would refuse the dangling FK; detach the column's
        # constraint for this scenario the way a legacy row would sit
        # (the constraint is restored by TRUNCATE ... CASCADE on teardown).
        _exec(db, "UPDATE users SET invited_by_user_id = NULL WHERE id = ?", (uid,))
        _exec(db, "UPDATE users SET household_id = NULL WHERE id = ?", (inviter,))
        _exec(db, "DELETE FROM households WHERE primary_user_id = ?", (inviter,))
        _exec(db, "DELETE FROM users WHERE id = ?", (inviter,))
        _exec(db, "ALTER TABLE users DISABLE TRIGGER ALL")
        try:
            _exec(db, "UPDATE users SET invited_by_user_id = ? WHERE id = ?",
                  (inviter, uid))
        finally:
            _exec(db, "ALTER TABLE users ENABLE TRIGGER ALL")
    else:
        _exec(db, "DELETE FROM users WHERE id = ?", (inviter,))
    found = db.find_orphaned_user_refs()
    assert found['users']['count'] == 1
    assert found['users']['action'] == 'null_invited_by_user_id'
    assert found['users']['sample'][0]['id'] == uid
    assert db.cleanup_orphaned_user_refs() == {'users': 1}
    assert db.find_orphaned_user_refs() == {}
    assert db.cleanup_orphaned_user_refs() == {}
    assert db.get_user(uid)['invited_by_user_id'] is None


def test_unhide_judge_relevance_rows_guards(db):
    uid = _make_user(db)
    ev_ok = db.add_pending_event(event_id=uuid.uuid4().hex, title='Field day',
                                 start_time='2026-10-01', user_id=uid)
    ev_other = db.add_pending_event(event_id=uuid.uuid4().hex, title='Gala',
                                    start_time='2026-10-02', user_id=uid)
    ev_dismissed = db.add_pending_event(event_id=uuid.uuid4().hex, title='Bake sale',
                                        start_time='2026-10-03', user_id=uid)
    ev_clear = db.add_pending_event(event_id=uuid.uuid4().hex, title='Recital',
                                    start_time='2026-10-04', user_id=uid)
    db.mark_event_hidden(uid, ev_ok, 'judge_relevance')
    db.mark_event_hidden(uid, ev_other, 'marketing_sender')
    db.mark_event_hidden(uid, ev_dismissed, 'judge_relevance')
    db.dismiss_event(uid, ev_dismissed)
    targets = [
        {'kind': 'event', 'id': ev_ok, 'user_id': uid, 'title': 'Field day', 'reason': 'kid named'},
        {'kind': 'event', 'id': ev_other, 'user_id': uid},
        {'kind': 'event', 'id': ev_dismissed, 'user_id': uid},
        {'kind': 'event', 'id': ev_clear, 'user_id': uid},
        {'kind': 'event', 'id': 'missing', 'user_id': uid},
        {'kind': 'bogus', 'id': ev_ok, 'user_id': uid},
    ]
    res = db.unhide_judge_relevance_rows(targets, chunk=2)
    assert res['requested'] == 6
    assert res['unhidden'] == 1
    assert res['skipped_wrong_reason'] == 1
    assert res['wrong_reason_breakdown'] == {'marketing_sender': 1}
    assert res['skipped_dismissed'] == 1
    assert res['skipped_already_clear'] == 1
    assert res['skipped_not_found'] == 2
    assert res['errors'] == 0
    assert res['rows'][0]['id'] == ev_ok and res['rows'][0]['signal'] == 'kid named'
    assert _fetch_val(db, "SELECT hidden_reason FROM pending_events WHERE event_id = ?",
                      (ev_ok,)) is None
    assert _fetch_val(db, "SELECT user_unhidden_source FROM pending_events WHERE event_id = ?",
                      (ev_ok,)) == 'machine'
    # Idempotent re-run.
    again = db.unhide_judge_relevance_rows(targets[:1])
    assert again['unhidden'] == 0 and again['skipped_already_clear'] == 1


def test_unhide_user_submitted_judge_drops(db):
    uid = _make_user(db)
    other = _make_user(db)
    sms_ev = db.add_pending_event(event_id=uuid.uuid4().hex, title='Last day of camp',
                                  start_time='2026-08-14', user_id=uid,
                                  source_email_id='sms-1')
    mail_ev = db.add_pending_event(event_id=uuid.uuid4().hex, title='Newsletter',
                                   start_time='2026-08-15', user_id=uid,
                                   source_email_id='gmail-1')
    fwd_act = db.add_action_item(item_id=uuid.uuid4().hex, task='Sign form',
                                 user_id=uid, source_email_id='fwd-1')
    other_ev = db.add_pending_event(event_id=uuid.uuid4().hex, title='Other kid',
                                    start_time='2026-08-16', user_id=other,
                                    source_email_id='sms-9')
    for ev, u in ((sms_ev, uid), (mail_ev, uid), (other_ev, other)):
        db.mark_event_hidden(u, ev, 'judge_relevance')
    db.mark_action_hidden(uid, fwd_act, 'judge_relevance:topic_rematch')
    dry = db.unhide_user_submitted_judge_drops()
    assert dry['executed'] is False
    assert dry['count'] == 3 and dry['events'] == 2 and dry['actions'] == 1
    assert {s['title'] for s in dry['sample']} == {'Last day of camp', 'Sign form', 'Other kid'}
    scoped = db.unhide_user_submitted_judge_drops(execute=True, user_id=uid)
    assert scoped['count'] == 2 and 'error' not in scoped
    assert _fetch_val(db, "SELECT hidden_at FROM pending_events WHERE event_id = ?",
                      (sms_ev,)) is None
    assert _fetch_val(db, "SELECT hidden_at FROM action_items WHERE item_id = ?",
                      (fwd_act,)) is None
    # The mail-sourced hide and the other user's row are untouched.
    assert _fetch_val(db, "SELECT hidden_reason FROM pending_events WHERE event_id = ?",
                      (mail_ev,)) == 'judge_relevance'
    assert _fetch_val(db, "SELECT hidden_reason FROM pending_events WHERE event_id = ?",
                      (other_ev,)) == 'judge_relevance'
    assert db.unhide_user_submitted_judge_drops(user_id=uid)['count'] == 0


def test_repair_availability_actionable_guards(db):
    uid = _make_user(db)
    undated = db.add_action_item(item_id=uuid.uuid4().hex, task='Pick a slot',
                                 user_id=uid, deadline='')
    dated = db.add_action_item(item_id=uuid.uuid4().hex, task='Pay fee',
                               user_id=uid, deadline='2026-10-01')
    _exec(db, "UPDATE action_items SET parent_actionable = NULL WHERE user_id = ?",
          (uid,))
    assert db.repair_availability_actionable(uid, undated) is True
    assert db.repair_availability_actionable(uid, undated) is False   # now non-NULL
    assert db.repair_availability_actionable(uid, dated) is False     # has a date
    assert db.repair_availability_actionable(uid, 'missing') is False
    assert int(_fetch_val(db, "SELECT parent_actionable FROM action_items WHERE item_id = ?",
                          (undated,))) == 1


# ---------------------------------------------------------------------------
# app_state: run-now tokens and once-a-day claims (migration 0057)
# ---------------------------------------------------------------------------

def test_app_state_get_set_delete(db):
    assert db.get_app_state('run_now:x') is None
    db.set_app_state('run_now:x', 'tuesday')
    assert db.get_app_state('run_now:x') == 'tuesday'
    db.set_app_state('run_now:x', 'wednesday')          # upsert, not a second row
    assert db.get_app_state('run_now:x') == 'wednesday'
    assert _fetch_val(db, "SELECT COUNT(*) FROM app_state WHERE key = ?",
                      ('run_now:x',)) == 1
    db.delete_app_state('run_now:x')
    assert db.get_app_state('run_now:x') is None
    db.delete_app_state('run_now:x')                    # deleting nothing is fine


def test_app_state_claim_is_true_only_when_the_value_changes(db):
    assert db.claim_app_state('day_claim:x', '2026-09-30') is True    # absent
    assert db.claim_app_state('day_claim:x', '2026-09-30') is False   # same value
    assert db.get_app_state('day_claim:x') == '2026-09-30'
    assert db.claim_app_state('day_claim:x', '2026-10-01') is True    # new value
    assert db.get_app_state('day_claim:x') == '2026-10-01'
    assert db.claim_app_state('day_claim:x', '2026-10-01') is False


def test_app_state_claim_does_not_touch_updated_at_when_it_loses(db):
    """A losing claim must change nothing, including the timestamp."""
    assert db.claim_app_state('day_claim:y', 'a') is True
    before = _fetch_val(db, "SELECT updated_at FROM app_state WHERE key = ?",
                        ('day_claim:y',))
    assert db.claim_app_state('day_claim:y', 'a') is False
    after = _fetch_val(db, "SELECT updated_at FROM app_state WHERE key = ?",
                       ('day_claim:y',))
    assert before == after


def test_app_state_set_bumps_updated_at_and_keeps_keys_apart(db):
    db.set_app_state('a', '1')
    db.set_app_state('b', '2')
    assert db.get_app_state('a') == '1' and db.get_app_state('b') == '2'
    assert db.claim_app_state('a', '1') is False
    assert db.claim_app_state('b', '1') is True


def _age_app_state(db_, key, days):
    """Make an app_state row look `days` old (test setup only)."""
    when = datetime.utcnow() - timedelta(days=days)
    if not _is_pg(db_):
        when = when.strftime('%Y-%m-%d %H:%M:%S')
    _exec(db_, "UPDATE app_state SET updated_at = ? WHERE key = ?", (when, key))


def test_app_state_prune_deletes_only_old_rows_under_the_prefix(db):
    db.set_app_state('day_claim:x:old', '1')
    db.set_app_state('day_claim:x:new', '1')
    db.set_app_state('day_claim:y:old', '1')
    _age_app_state(db, 'day_claim:x:old', 20)
    _age_app_state(db, 'day_claim:y:old', 20)
    assert db.prune_app_state('day_claim:x:', 14) == 1
    assert db.get_app_state('day_claim:x:old') is None
    assert db.get_app_state('day_claim:x:new') == '1'
    assert db.get_app_state('day_claim:y:old') == '1'
    assert db.prune_app_state('day_claim:x:', 14) == 0


def test_app_state_prune_matches_the_prefix_literally(db):
    """`_` and `%` in a prefix are not wildcards; `:` and `_` are in every key."""
    for k in ('a_b:old', 'aXb:old', 'a%b:old', 'aZZb:old'):
        db.set_app_state(k, '1')
        _age_app_state(db, k, 30)
    assert db.prune_app_state('a_b:', 14) == 1
    assert db.get_app_state('aXb:old') == '1'
    assert db.prune_app_state('a%b:', 14) == 1
    assert db.get_app_state('aXb:old') == '1' and db.get_app_state('aZZb:old') == '1'


def test_app_state_prune_is_case_sensitive_and_refuses_an_empty_prefix(db):
    db.set_app_state('Day:old', '1')
    _age_app_state(db, 'Day:old', 30)
    assert db.prune_app_state('day:', 14) == 0
    assert db.get_app_state('Day:old') == '1'
    with pytest.raises(ValueError):
        db.prune_app_state('', 14)
    assert db.get_app_state('Day:old') == '1'


def test_app_state_prune_keeps_a_row_that_was_just_rewritten(db):
    db.set_app_state('day_claim:z', 'a')
    _age_app_state(db, 'day_claim:z', 30)
    db.set_app_state('day_claim:z', 'b')          # bumps updated_at
    assert db.prune_app_state('day_claim:', 14) == 0
    assert db.get_app_state('day_claim:z') == 'b'


# ---------------------------------------------------------------------------
# app_state leases: one statement, one holder, on both backends
# ---------------------------------------------------------------------------

def test_app_state_lease_is_taken_refused_and_retaken_by_its_owner(db):
    assert db.acquire_app_state_lease('lock:x', 'alice', 60) is True
    assert db.acquire_app_state_lease('lock:x', 'bob', 60) is False
    assert db.get_app_state('lock:x') == 'alice'
    assert db.acquire_app_state_lease('lock:x', 'alice', 60) is True


def test_app_state_lease_refresh_moves_updated_at_forward(db):
    db.acquire_app_state_lease('lock:x', 'alice', 60)
    _age_app_state(db, 'lock:x', 1)
    aged = _fetch_val(db, "SELECT updated_at FROM app_state WHERE key = ?",
                      ('lock:x',))
    assert db.acquire_app_state_lease('lock:x', 'alice', 60) is True
    fresh = _fetch_val(db, "SELECT updated_at FROM app_state WHERE key = ?",
                       ('lock:x',))
    assert str(fresh) > str(aged)


def test_app_state_lease_expires_only_after_its_ttl(db):
    db.acquire_app_state_lease('lock:x', 'alice', 60)
    _age_app_state(db, 'lock:x', 1 / 24 / 60 * 2)      # two minutes old
    assert db.acquire_app_state_lease('lock:x', 'bob', 600) is False
    assert db.get_app_state('lock:x') == 'alice'
    assert db.acquire_app_state_lease('lock:x', 'bob', 60) is True
    assert db.get_app_state('lock:x') == 'bob'
    assert db.acquire_app_state_lease('lock:x', 'alice', 60) is False


def test_app_state_lease_release_is_only_for_the_holder(db):
    db.acquire_app_state_lease('lock:x', 'alice', 60)
    db.release_app_state_lease('lock:x', 'bob')
    assert db.get_app_state('lock:x') == 'alice'
    db.release_app_state_lease('lock:x', 'alice')
    assert db.get_app_state('lock:x') is None
    db.release_app_state_lease('lock:x', 'alice')      # nothing there: fine
    assert db.acquire_app_state_lease('lock:x', 'bob', 60) is True


def test_app_state_lease_refuses_a_non_positive_ttl(db):
    for bad in (0, -1):
        with pytest.raises(ValueError):
            db.acquire_app_state_lease('lock:x', 'alice', bad)
    assert db.get_app_state('lock:x') is None


def test_app_state_lease_has_one_holder_when_many_ask_at_once(db):
    import threading
    results = []
    barrier = threading.Barrier(6)

    def go(n):
        barrier.wait()
        results.append((n, db.acquire_app_state_lease(
            'lock:race', 'owner-%d' % n, 60)))

    threads = [threading.Thread(target=go, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [n for n, ok in results if ok]
    assert len(winners) == 1
    assert db.get_app_state('lock:race') == 'owner-%d' % winners[0]
