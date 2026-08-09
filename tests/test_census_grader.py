"""Offline tests for the census grader (census_grader.py) — B1 phase 2b.

Every seam is injected: no Gmail, no Anthropic, no Resend, no prod DB. All
fixtures are SYNTHETIC (no real subjects, no real addresses).

The load-bearing contract: run_census_grade returns a dict shaped exactly
like sim_september.run_september_sim's return, so weekly_number.run_account
can be repointed with an import swap. test_run_account_contract drives the
REAL weekly_number.run_account with this grader as run_sim to pin that.
"""

import json
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import census_grader as cg
import weekly_number as wn


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def mrow(kind='event', text='Soccer game', date='2026-08-03', deadline='',
         child='', source_ids=None, **extra):
    """One manifest row as digest_sender's ledger writes it (item_attrs)."""
    row = {'key': f'r{uuid.uuid4().hex[:4]}', 'kind': kind}
    if kind == 'action':
        row['task'] = text
        if deadline:
            row['deadline'] = deadline
    elif kind == 'schedule_change':
        row['change'] = text
        if date:
            row['date'] = date
    else:
        row['title'] = text
        if date:
            row['date'] = date
    if child:
        row['child'] = child
    if source_ids:
        row['source_email_ids'] = list(source_ids)
    row.update(extra)
    return row


def disp(gid, disposition='captured', reason=None, tier='ai_classifier',
         sender='sender@school-example.org', subject='Subject', _id=None):
    return {'id': _id or 0, 'gmail_id': gid, 'disposition': disposition,
            'reason': reason, 'tier': tier, 'sender': sender,
            'subject': subject, 'scanned_at': '2026-08-03 11:00:00'}


def body_row(gid, subject='Subject', sender='sender@school-example.org',
             body='Body text with a date', truncated=0):
    return {'user_id': 'uid-1', 'gmail_id': gid, 'subject': subject,
            'sender': sender, 'body': body, 'body_chars': len(body),
            'parser_truncated': truncated}


class FakeDB:
    """Read-only Database stand-in: exactly the reads the grader makes.
    It has NO write methods at all, so any write attempt raises
    AttributeError — that is the never-writes assertion, structurally."""

    db_path = '/tmp/fake-census.db'

    def __init__(self, manifests=None, dispositions=None, bodies=None,
                 children=None, users=None):
        self.manifests = manifests or []
        self.dispositions = dispositions or []
        self.bodies = bodies or {}
        self.children = children or []
        self.users = users or {}

    def get_render_manifests_for_window(self, user_id, start, end):
        return list(self.manifests)

    def get_scan_dispositions_for_window(self, user_id, start, end):
        return list(self.dispositions)

    def get_census_bodies(self, user_id, gmail_ids=None):
        ids = set(str(g) for g in (gmail_ids or []))
        return {g: r for g, r in self.bodies.items()
                if not ids or g in ids}

    def get_user_children(self, user_id):
        return list(self.children)

    def get_user_by_email(self, email):
        return self.users.get(email)


def manifest_of(rows, local_date='2026-08-03'):
    return {'id': 1, 'user_id': 'uid-1', 'local_date': local_date,
            'rows_json': json.dumps(rows), 'state_json': None,
            'status': 'sent'}


def make_grader(ideal_map, calls=None):
    """Fake AI grader: per entry, look up its subject in ideal_map ->
    {'ideal_events': [...], 'ideal_tasks': [...], 'findings': [...]}.
    Unknown subjects grade correctly-empty. Records (model, n_entries)."""
    def grade(entries, model):
        if calls is not None:
            calls.append((model, len(entries)))
        out = []
        for i, e in enumerate(entries, 1):
            spec = ideal_map.get(e.get('subject')) or {
                'ideal_events': [], 'ideal_tasks': [],
                'findings': [{'class': 'OK', 'detail': 'correctly empty'}]}
            row = {'email_index': i}
            row.update(spec)
            out.append(row)
        return {'emails': out}
    return grade


WINDOW = ('2026-08-01', '2026-08-08')


def run(db, grade, **kw):
    return cg.run_census_grade('uid-1', WINDOW[0], WINDOW[1],
                               real_db=db, grade_batch=grade, **kw)


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------

def test_adapter_buckets_by_kind():
    rows = [
        mrow('event', 'Soccer game', date='2026-08-03', child='Kid A',
             source_ids=['g1']),
        mrow('action', 'Sign the form', deadline='2026-08-05',
             source_ids=['g1']),
        mrow('schedule_change', 'Early dismissal', date='2026-08-04',
             source_ids=['g1']),
    ]
    out = cg._extracted_from_manifest(rows, 'g1')
    assert out['events'] == [
        {'title': 'Soccer game', 'date': '2026-08-03', 'kid': 'Kid A'}]
    assert out['action_items'] == [
        {'task': 'Sign the form', 'deadline': '2026-08-05', 'kid': ''}]
    assert out['schedule_changes'] == [
        {'change': 'Early dismissal', 'date': '2026-08-04', 'kid': ''}]
    # Scope limit: no manifest producer for these two — always empty.
    assert out['items_to_bring'] == []
    assert out['kid_profile_signals'] == []
    # The class-audit extracted-dict contract: exactly these five keys.
    assert set(out) == set(cg._EXTRACTED_KEYS)


def test_adapter_matches_via_fold_aware_source_email_ids():
    row = mrow('event', 'Fold survivor', source_ids=['g1', 'g2'])
    assert cg._extracted_from_manifest([row], 'g2')['events']
    assert cg._extracted_from_manifest([row], 'g1')['events']
    assert not cg._extracted_from_manifest([row], 'g3')['events']


def test_adapter_falls_back_to_single_id_fields():
    by_source = mrow('event', 'Via source_email_id')
    by_source['source_email_id'] = 'g7'
    by_gmail = mrow('event', 'Via gmail_id')
    by_gmail['gmail_id'] = 'g8'
    assert cg._extracted_from_manifest([by_source], 'g7')['events']
    assert cg._extracted_from_manifest([by_gmail], 'g8')['events']
    assert not cg._extracted_from_manifest([by_source], 'g8')['events']


def test_adapter_unknown_kind_is_shown_and_counted():
    """A-7: an unrecognized kind must be SHOWN to the grader (chargeable),
    never silently hidden, and the resolution counted."""
    row = mrow('mystery_kind', 'Odd row', date='2026-08-03',
               source_ids=['g1'])
    counters = {}
    out = cg._extracted_from_manifest([row], 'g1', counters)
    assert len(out['events']) == 1
    assert out['events'][0]['title'] == 'Odd row'
    assert out['events'][0]['kind'] == 'mystery_kind'
    assert counters['unknown_kind_shown'] == 1


def test_adapter_missing_text_is_counted_not_dropped():
    row = {'key': 'rX', 'kind': 'event', 'date': '2026-08-03',
           'source_email_ids': ['g1']}
    counters = {}
    out = cg._extracted_from_manifest([row], 'g1', counters)
    assert len(out['events']) == 1
    assert counters['row_missing_text'] == 1


def test_window_dedupe_collapses_daily_rerenders():
    """The same delivered item re-renders in every daily digest; the grader
    must see ONE copy, not five phantom duplicates."""
    rows = [mrow('event', 'Recital', date='2026-08-06', source_ids=['g1'])
            for _ in range(3)]
    manifests = [manifest_of([r]) for r in rows]
    counters = {}
    deduped = cg._load_manifest_rows(manifests, counters)
    assert len(deduped) == 1


def test_unparseable_rows_json_is_counted():
    manifests = [{'rows_json': '{not json', 'local_date': '2026-08-03'},
                 {'rows_json': '"a string"', 'local_date': '2026-08-03'}]
    counters = {}
    assert cg._load_manifest_rows(manifests, counters) == []
    assert counters['manifest_rows_unparseable'] == 2


# ---------------------------------------------------------------------------
# Full runs
# ---------------------------------------------------------------------------

def test_empty_manifest_case_grades_all_missed():
    """Captured mail with real ideal items and NO manifests at all (nothing
    delivered) must score recall 0, not crash and not flatter."""
    db = FakeDB(
        manifests=[],
        dispositions=[disp('g1', subject='Two dated items')],
        bodies={'g1': body_row('g1', subject='Two dated items')})
    grade = make_grader({'Two dated items': {
        'ideal_events': [
            {'title': 'Item one', 'date': '2026-08-03', 'kid': ''},
            {'title': 'Item two', 'date': '2026-08-04', 'kid': ''}],
        'ideal_tasks': [],
        'findings': [{'class': 'MISSED_EVENT', 'detail': 'not delivered'},
                     {'class': 'MISSED_EVENT', 'detail': 'not delivered'}],
    }})
    result = run(db, grade)
    s = result['summary']
    assert result['grading_status'] == 'ok'
    assert s['should_have_ideal_items'] == 2
    assert s['hit_rate_v2'] == 0.0
    assert s['by_class']['MISSED_EVENT'] == 2
    assert result['counts']['graded_emails'] == 1
    # Empty extracted dict was shown to the grader.
    assert result['graded_emails'][0]['extracted']['events'] == []


def test_delivered_row_scores_a_hit():
    db = FakeDB(
        manifests=[manifest_of([
            mrow('event', 'Soccer game', date='2026-08-03',
                 source_ids=['g1'])])],
        dispositions=[disp('g1', subject='Soccer this week')],
        bodies={'g1': body_row('g1', subject='Soccer this week')})
    grade = make_grader({'Soccer this week': {
        'ideal_events': [
            {'title': 'Soccer game', 'date': '2026-08-03', 'kid': ''}],
        'ideal_tasks': [],
        'findings': [{'class': 'OK', 'detail': 'extracted correctly'}],
    }})
    result = run(db, grade)
    s = result['summary']
    assert s['should_have_ideal_items'] == 1
    assert s['hit_rate_v2'] == 1.0
    assert s['precision'] == 1.0
    ext = result['graded_emails'][0]['extracted']
    assert ext['events'][0]['title'] == 'Soccer game'


def test_truncated_window_from_max_fetch_disposition():
    """A gmail_id-NULL max_fetch row means the scan never even listed part
    of the window — the result must say so at the top AND in the summary."""
    db = FakeDB(
        dispositions=[
            disp('g1'),
            {'id': 99, 'gmail_id': None, 'disposition': 'truncated',
             'reason': 'max_fetch', 'tier': '412', 'sender': None,
             'subject': 'hours_back=24',
             'scanned_at': '2026-08-03 11:00:00'}],
        bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['window_truncated'] is True
    assert result['window_total_available'] == 'unknown'
    assert result['summary']['window_truncated'] is True
    assert result['summary']['window_total_available'] == 'unknown'
    assert result['summary']['window_selection'] == \
        result['window_selection']


def test_untruncated_window_reports_true_total():
    db = FakeDB(dispositions=[disp('g1'), disp('g2', 'dropped')],
                bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['window_truncated'] is False
    assert result['window_total_available'] == 2


def test_capture_audit_is_honest_about_not_running():
    """Dropped mail has no stored body, so the audit cannot run — ran=False
    with the TRUE drop total from the ledger, never a fake sample."""
    db = FakeDB(
        dispositions=[disp('g1')] + [
            disp(f'd{i}', 'dropped', reason='marketing') for i in range(7)],
        bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    ca = result['summary']['capture_audit']
    assert ca['ran'] is False
    assert ca['dropped_total'] == 7
    assert ca['sampled'] == 0
    assert ca['estimated_dropped_emails_with_items'] == 0
    assert result['counts']['dropped'] == 7
    assert result['counts']['captured'] == 1


def test_captured_without_body_is_excluded_and_counted():
    """A-7: an ungradeable capture is excluded from graded_emails (never
    inflates the numerator) and counted loudly."""
    db = FakeDB(dispositions=[disp('g1'), disp('g2')],
                bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['counts']['graded_emails'] == 1
    assert result['counts']['captured_without_body'] == 1
    assert result['uncertainty_detail']['captured_without_body'] == 1
    assert result['uncertainty_resolutions'] >= 1


def test_disposition_conflict_newest_wins_and_is_counted():
    db = FakeDB(
        dispositions=[disp('g1', 'dropped', _id=1),
                      disp('g1', 'captured', _id=2)],
        bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['counts']['captured'] == 1
    assert result['counts']['in_window'] == 1
    assert result['uncertainty_detail'][
        'disposition_conflict_newest_wins'] == 1


def test_unmatched_manifest_rows_reported_not_charged():
    """A delivered row sourced from a PRE-window email (digests re-render
    upcoming items daily) is reported with receipts, never charged as an
    extra — but the flattering resolution is counted (A-7)."""
    db = FakeDB(
        manifests=[manifest_of([
            mrow('event', 'Carried-over recital', date='2026-08-09',
                 source_ids=['pre-window-id'])])],
        dispositions=[disp('g1')],
        bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['unmatched_manifest_rows'] == 1
    assert result['unmatched_manifest_row_examples'][0]['text'] == \
        'Carried-over recital'
    assert result['uncertainty_detail']['unmatched_row_not_charged'] == 1
    # And it never reached the grader's extracted view.
    assert result['graded_emails'][0]['extracted']['events'] == []


def test_grading_failure_blanks_metrics_and_retries_once():
    calls = []

    def boom(entries, model):
        calls.append(model)
        raise RuntimeError('grader down')

    db = FakeDB(dispositions=[disp('g1')], bodies={'g1': body_row('g1')})
    result = run(db, boom)
    assert result['grading_status'] == 'failed'
    assert result['summary']['grading_status'] == 'failed'
    assert result['summary']['hit_rate_v2'] is None
    assert result['summary']['precision'] is None
    assert result['grade_batch_failures'] == 1
    # One batch: primary + once-retry on the SAME independent grader.
    assert len(calls) == 2
    assert calls[0] == calls[1]
    # by_class survives for forensics.
    assert 'by_class' in result['summary']


def test_grader_fallback_equal_to_parser_model_is_refused(monkeypatch):
    """A1: configuring the parser as the grader's fallback fails the run
    loud — the config itself is unsafe."""
    import main as main_mod

    def fake_config():
        return {'claude': {'model': 'parser-model-x',
                           'grader_fallback_model': 'parser-model-x'}}
    monkeypatch.setattr(main_mod, 'load_config', fake_config)

    db = FakeDB(dispositions=[disp('g1')], bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['grader_fallback_rejected'] == 'parser-model-x'
    assert result['grading_status'] == 'failed'
    assert result['summary']['hit_rate_v2'] is None
    # The retry model never fell back to the parser's family.
    assert result['grader_retry_model'] == result['grader_model']


def test_default_grader_is_opus_and_never_the_parser_model():
    db = FakeDB(dispositions=[disp('g1')], bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['grader_model'] == 'claude-opus-4-7'
    assert result['grader_model'] != result['model']


def test_max_emails_caps_graded_set_and_flags_truncation():
    n = 5
    db = FakeDB(
        dispositions=[disp(f'g{i}') for i in range(n)],
        bodies={f'g{i}': body_row(f'g{i}') for i in range(n)})
    result = run(db, make_grader({}), max_emails=2)
    assert result['counts']['graded_emails'] == 2
    assert result['window_truncated'] is True


def test_safety_says_untouched_structurally():
    db = FakeDB(dispositions=[disp('g1')], bodies={'g1': body_row('g1')})
    result = run(db, make_grader({}))
    assert result['safety']['state_untouched'] is True
    assert result['safety']['state_diff'] == {}


def test_empty_window_returns_clean_zeros():
    result = run(FakeDB(), make_grader({}))
    assert result['grading_status'] == 'ok'
    assert result['counts'] == {
        'in_window': 0, 'considered': 0, 'captured': 0, 'dropped': 0,
        'extracted_events': 0, 'extracted_actions': 0, 'graded_emails': 0,
        'max_emails_cap': result['counts']['max_emails_cap'],
        'manifests_in_window': 0, 'manifest_rows': 0,
        'captured_without_body': 0}
    assert result['summary']['hit_rate_v2'] is None


def test_bad_window_raises():
    with pytest.raises(ValueError):
        cg.run_census_grade('uid-1', '2026-08-08', '2026-08-01',
                            real_db=FakeDB(), grade_batch=make_grader({}))


# ---------------------------------------------------------------------------
# The contract: every key weekly_number.run_account reads
# ---------------------------------------------------------------------------

def _full_run_result():
    db = FakeDB(
        manifests=[manifest_of([
            mrow('event', 'Soccer game', date='2026-08-03',
                 source_ids=['g1'])])],
        dispositions=[disp('g1', subject='Soccer this week'),
                      disp('g2', 'dropped')],
        bodies={'g1': body_row('g1', subject='Soccer this week')})
    grade = make_grader({'Soccer this week': {
        'ideal_events': [
            {'title': 'Soccer game', 'date': '2026-08-03', 'kid': ''}],
        'ideal_tasks': [],
        'findings': [{'class': 'OK', 'detail': 'extracted correctly'}],
    }})
    return db, grade, run(db, grade)


def test_every_key_run_account_reads_is_present():
    _, _, result = _full_run_result()
    for key in ('summary', 'counts', 'grading_status', 'window_truncated',
                'window_selection', 'grader_model_used',
                'grader_fallback_used', 'graded_emails', 'safety'):
        assert key in result, key
    s = result['summary']
    for key in ('should_have_ideal_items', 'window_hits', 'window_trayed',
                'item_hits', 'surfaced_items', 'hit_rate_v2', 'precision',
                'tray_rate', 'tray_rate_exceeded', 'by_class',
                'wrong_date_emails', 'unplaceable_items', 'grading_status',
                'graded_bodies_truncated', 'capture_audit'):
        assert key in s, key
    for key in ('ran', 'dropped_total', 'sampled', 'sampled_with_real_items',
                'estimated_dropped_emails_with_items'):
        assert key in s['capture_audit'], key
    for key in ('in_window', 'considered', 'captured', 'dropped',
                'graded_emails'):
        assert key in result['counts'], key
    for key in ('state_untouched', 'state_diff'):
        assert key in result['safety'], key
    assert 'uncertainty_resolutions' in result


def test_run_account_contract():
    """Drive the REAL weekly_number.run_account with the census grader as
    run_sim — the Phase 3 import swap, proven offline."""
    db, grade, _ = _full_run_result()
    email = 'contract-parent@example.com'
    db.users[email] = {'id': 'uid-1', 'email': email, 'is_active': 1}

    def run_sim(user_id, start_date, end_date, max_emails, shadow_dir):
        return cg.run_census_grade(
            user_id, start_date, end_date, real_db=db, grade_batch=grade,
            max_emails=max_emails, shadow_dir=shadow_dir)

    row = wn.run_account(email, WINDOW[0], WINDOW[1],
                         run_sim=run_sim, db=db)
    assert row['status'] == 'ok'
    assert row['grading_status'] == 'ok'
    assert row['should_have_ideal_items'] == 1
    assert row['window_hits'] == 1
    assert row['recall'] == 1.0
    assert row['precision'] == 1.0
    assert row['counts']['captured'] == 1
    assert row['counts']['dropped'] == 1
    assert row['capture_audit']['dropped_total'] == 1
    assert row['safety']['state_untouched'] is True
    assert row['grader_model_used'] == 'claude-opus-4-7'
    assert row['grader_fallback_used'] is False
    assert row['graded_emails']            # blind spot-check feed intact
    assert row['window_truncated'] is False


def test_run_account_contract_degraded_on_grader_failure():
    db, _, _ = _full_run_result()
    email = 'contract-parent@example.com'
    db.users[email] = {'id': 'uid-1', 'email': email, 'is_active': 1}

    def boom(entries, model):
        raise RuntimeError('grader down')

    def run_sim(user_id, start_date, end_date, max_emails, shadow_dir):
        return cg.run_census_grade(
            user_id, start_date, end_date, real_db=db, grade_batch=boom,
            max_emails=max_emails, shadow_dir=shadow_dir)

    row = wn.run_account(email, WINDOW[0], WINDOW[1],
                         run_sim=run_sim, db=db)
    assert row['status'] == 'degraded'
    assert row['grading_status'] == 'failed'


# ---------------------------------------------------------------------------
# The two new Database read methods, against a real SQLite
# ---------------------------------------------------------------------------

def _real_db(tmp_path):
    from database import Database
    return Database(db_path=str(tmp_path / 'census_grader.db'))


def test_get_render_manifests_for_window(tmp_path):
    db = _real_db(tmp_path)
    inside = db.insert_render_manifest(
        user_id='u1', status='sent', local_date='2026-08-03',
        rows_json='[{"key":"r1","kind":"event","title":"T"}]')
    db.insert_render_manifest(user_id='u1', status='sent',
                              local_date='2026-07-20', rows_json='[]')
    db.insert_render_manifest(user_id='u1', status='sent',
                              local_date='2026-08-08', rows_json='[]')
    db.insert_render_manifest(user_id='u2', status='sent',
                              local_date='2026-08-03', rows_json='[]')
    rows = db.get_render_manifests_for_window('u1', '2026-08-01',
                                              '2026-08-08')
    assert [r['id'] for r in rows] == [inside]
    # rows_json is INCLUDED (get_recent_render_manifests excludes it).
    assert json.loads(rows[0]['rows_json'])[0]['kind'] == 'event'


def test_get_render_manifests_window_falls_back_to_sent_at(tmp_path):
    """A row that predates local_date (NULL) is windowed on date(sent_at)."""
    from datetime import datetime, timedelta, timezone as tz
    db = _real_db(tmp_path)
    rid = db.insert_render_manifest(user_id='u1', status='sent',
                                    local_date=None, rows_json='[]')
    today = datetime.now(tz.utc).date()
    start = today.isoformat()
    end = (today + timedelta(days=1)).isoformat()
    rows = db.get_render_manifests_for_window('u1', start, end)
    assert [r['id'] for r in rows] == [rid]


def test_get_scan_dispositions_for_window(tmp_path):
    from datetime import datetime, timedelta, timezone as tz
    db = _real_db(tmp_path)
    db.log_scan_dispositions_batch([
        ('u1', 'g1', 'captured', None, 'ai_classifier', 's@x.org', 'A'),
        ('u1', 'g2', 'dropped', 'marketing', 'tier6', 's@x.org', 'B'),
        ('u1', None, 'truncated', 'max_fetch', '412', None, 'hours_back=24'),
        ('u2', 'g9', 'captured', None, 'ai_classifier', 's@x.org', 'C'),
    ])
    today = datetime.now(tz.utc).date()
    start = today.isoformat()
    end = (today + timedelta(days=1)).isoformat()
    rows = db.get_scan_dispositions_for_window('u1', start, end)
    assert len(rows) == 3                      # u2's row excluded
    assert {r.get('gmail_id') for r in rows} == {'g1', 'g2', None}
    # A window that ends BEFORE today excludes everything (end-exclusive).
    past = db.get_scan_dispositions_for_window(
        'u1', (today - timedelta(days=7)).isoformat(), start)
    assert past == []
