"""A broken grader must be LOUD, never a measured zero (2026-07-26).

Root cause it guards: the sim's grade-batch calls were wrapped in a bare
try/except that swallowed the exception into result={}, so a grader that could
not complete a single call produced empty findings for every email —
indistinguishable from a clean, all-clear inbox. The September plan steers by
these numbers, so an unmeasured run that reads as a measured zero is the worst
possible failure.

These tests are network-free: the grade_batch seam is injected so no Anthropic
call is made. They exercise the failure/fallback/provenance paths and pin the
happy path against the existing aggregate tests (scoring math untouched).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sim_september
from database import Database


# ---------------------------------------------------------------------------
# Fixtures + fakes (mirror test_september_sim.py so the pipeline is identical)
# ---------------------------------------------------------------------------
@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.set_user_priorities(uid, priorities=['medical'],
                           watch_keywords=['piano'], skip_topics=['galas'])
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    db.add_child(uid, name='Lucie', school='Dalton School', grade=0)
    db.add_watched_sender(uid, 'newsletter@dalton.org', label='Dalton')
    return db, uid


_META = [
    {'id': 'm1', 'sender': 'newsletter@dalton.org',
     'subject': 'Picture Day Sept 12', 'snippet': 'Picture day', 'date': ''},
    {'id': 'm2', 'sender': 'promo@toysrus.com',
     'subject': '50% off sitewide', 'snippet': 'sale', 'date': ''},
]
_FULL = {
    'm1': {'id': 'm1', 'sender': 'newsletter@dalton.org',
           'subject': 'Picture Day Sept 12',
           'body': 'Picture day is September 12 for all grades.'},
    'm2': {'id': 'm2', 'sender': 'promo@toysrus.com',
           'subject': '50% off sitewide', 'body': 'Big sale this week.'},
}


def _fake_fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fake_fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _fake_classify(scanner, meta):
    auto, verdicts = [], {}
    for m in meta:
        if 'dalton.org' in (m.get('sender') or ''):
            auto.append(m['id'])
            verdicts[m['id']] = ('captured', 'school_token', None,
                                 m.get('sender'), m.get('subject'))
        else:
            verdicts[m['id']] = ('dropped', 'marketing_sender', None,
                                 m.get('sender'), m.get('subject'))
    return auto, [], verdicts


def _fake_parse(parser, chunk):
    events = []
    for i, em in enumerate(chunk, 1):
        if 'picture day' in (em.get('subject') or '').lower():
            events.append({
                'title': 'Picture Day', 'date': '2025-09-12',
                'child': 'Family', 'source_email_num': i,
                'source_subject': em.get('subject')})
    return {'events': events, 'action_items': []}


def _grade_ok(entries, model):
    emails = []
    for i, e in enumerate(entries, 1):
        findings = [{'class': 'OK', 'detail': 'correctly handled'}]
        ideal_events = []
        if 'picture day' in (e.get('subject') or '').lower():
            ideal_events = [{'title': 'Picture Day', 'date': '2025-09-12',
                             'kid': 'Family'}]
        emails.append({'email_index': i, 'ideal_events': ideal_events,
                       'ideal_tasks': [], 'findings': findings})
    return {'emails': emails}


def _run(db, uid, tmp_path, grade_batch):
    return sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse,
        grade_batch=grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )


# ---------------------------------------------------------------------------
# (a) The default grader model is a known-callable id for this deployment.
#     This is the test that would have caught the regression — existing tests
#     inject a fake grade_batch seam and never exercise the real model id.
# ---------------------------------------------------------------------------
def test_default_grader_model_is_known_callable():
    from main import load_config
    config = load_config()
    grader_model = (config.get('claude', {}).get('sim_grader_model')
                    or 'claude-opus-4-7')
    # Only models proven to complete a call in THIS deployment today.
    # claude-opus-4-7 runs in the briefing + blog-drafter live crons;
    # claude-sonnet-4-6 is the production parser/scanner model.
    assert grader_model in {'claude-opus-4-7', 'claude-sonnet-4-6'}


# ---------------------------------------------------------------------------
# (b) A grade batch that raises => grading_status 'failed', failure count > 0,
#     grader_error populated, and NO bare headline number is presented.
# ---------------------------------------------------------------------------
def test_grade_batch_failure_is_loud_not_a_measured_zero(real_db, tmp_path):
    db, uid = real_db

    def _always_raises(entries, model):
        raise RuntimeError("model overloaded")

    result = _run(db, uid, tmp_path, _always_raises)

    # Top-level failure surfacing.
    assert result['grading_status'] == 'failed'
    assert result['grade_batch_failures'] > 0
    assert result['grader_error'] is not None
    assert 'RuntimeError' in result['grader_error']
    assert 'model overloaded' in result['grader_error']

    # Headline numbers are NOT presented as measured values.
    s = result['summary']
    assert s['grading_status'] == 'failed'
    assert s['hit_rate_v2'] is None
    assert s['precision'] is None
    assert s['tray_rate'] is None
    assert s['hit_rate_v2_per_email'] is None
    # Grader block echoes provenance.
    assert s['grader']['grading_status'] == 'failed'
    assert s['grader']['grader_model'] == result['grader_model']


def test_grader_error_is_truncated(real_db, tmp_path):
    db, uid = real_db

    def _raises_long(entries, model):
        raise RuntimeError("x" * 5000)

    result = _run(db, uid, tmp_path, _raises_long)
    assert result['grading_status'] == 'failed'
    assert len(result['grader_error']) <= 300


# ---------------------------------------------------------------------------
# (c) Retry path: the ONCE-retry uses the SAME independent grader model, never
#     the parser family. A transient blip on the first call recovers with the
#     grader model still recorded as the one that graded.
# ---------------------------------------------------------------------------
def test_retry_uses_same_grader_and_recovers_a_transient_blip(real_db, tmp_path):
    db, uid = real_db

    from main import load_config
    config = load_config()
    grader = (config.get('claude', {}).get('sim_grader_model')
              or 'claude-opus-4-7')

    calls = {'n': 0}

    def _fail_first_call_only(entries, model):
        # First call raises; the retry (same model) succeeds.
        calls['n'] += 1
        if calls['n'] == 1:
            raise RuntimeError("transient 529 overloaded")
        return _grade_ok(entries, model)

    result = _run(db, uid, tmp_path, _fail_first_call_only)

    # Recovered: run is measured, not failed.
    assert result['grading_status'] == 'ok'
    assert result['grade_batch_failures'] == 0
    # The retry was needed, but stayed on the SAME independent grader — no
    # cross-family fallback, so A1 independence holds for this recovered run.
    assert result['grader_fallback_used'] is True
    assert result['grader_model'] == grader
    assert result['grader_model_used'] == grader
    assert result['grader_retry_model'] == grader
    parser = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    assert result['grader_model_used'] != parser
    # Findings present and scored.
    assert result['summary']['grading_status'] == 'ok'
    assert result['summary']['hit_rate_v2'] is not None
    assert result['summary']['should_have_ideal_items'] >= 1


def test_retry_also_fails_is_loud_and_blanks_numbers(real_db, tmp_path):
    # Primary raises, retry (same model) raises too => the run is unmeasured.
    db, uid = real_db

    def _always_raises(entries, model):
        raise RuntimeError("model down hard")

    result = _run(db, uid, tmp_path, _always_raises)
    assert result['grading_status'] == 'failed'
    assert result['grade_batch_failures'] > 0
    assert 'RuntimeError' in result['grader_error']
    assert result['summary']['hit_rate_v2'] is None
    assert result['summary']['precision'] is None


# ---------------------------------------------------------------------------
# (d) Happy path unchanged: status 'ok', numbers as the existing aggregate
#     tests expect, grader provenance recorded, fallback NOT used.
# ---------------------------------------------------------------------------
def test_happy_path_scoring_is_unchanged(real_db, tmp_path):
    db, uid = real_db
    result = _run(db, uid, tmp_path, _grade_ok)

    assert result['grading_status'] == 'ok'
    assert result['grade_batch_failures'] == 0
    assert result['grader_fallback_used'] is False
    # The requested grader model is the one that produced findings.
    assert result['grader_model_used'] == result['grader_model']

    s = result['summary']
    assert s['grading_status'] == 'ok'
    # Same shape the existing test_result_shape_and_aggregate pins.
    assert s['by_class']['OK'] >= 1
    assert s['should_have_ideal_items'] >= 1
    # One Picture Day ideal item, graded OK -> full recall.
    assert s['hit_rate_v2'] == 1.0


def test_fallback_configured_as_parser_model_is_refused_and_fails_loud(
        real_db, tmp_path, monkeypatch):
    # A config that sets the grader's retry fallback to the PARSER model would
    # let the parser grade itself — an A1 violation. It must be refused and the
    # run must fail loud, even though grading itself would have succeeded.
    db, uid = real_db

    import main
    real_load = main.load_config
    base = real_load()
    parser_model = base.get('claude', {}).get('model', 'claude-sonnet-4-6')

    def _patched_load():
        cfg = dict(base)
        claude = dict(cfg.get('claude', {}) or {})
        claude['grader_fallback_model'] = parser_model   # the unsafe config
        cfg['claude'] = claude
        return cfg

    monkeypatch.setattr(main, 'load_config', _patched_load)

    result = _run(db, uid, tmp_path, _grade_ok)

    # Run is marked failed purely because the config is unsafe.
    assert result['grading_status'] == 'failed'
    assert result['grader_fallback_rejected'] == parser_model
    assert 'A1' in (result['grader_error'] or '')
    # Numbers are blanked despite grading having succeeded.
    assert result['summary']['hit_rate_v2'] is None
    assert result['summary']['precision'] is None
    # The retry model is the independent grader, never the parser.
    assert result['grader_retry_model'] != parser_model


def test_multi_run_flags_a_failed_grading_run(real_db, tmp_path):
    db, uid = real_db

    # Two runs: one good, one where grading fully fails.
    good = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db, fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full, classify_fn=_fake_classify,
        parse_fn=_fake_parse, grade_batch=_grade_ok,
        shadow_dir=str(tmp_path / 's1'))

    def _raises(entries, model):
        raise RuntimeError("down")

    bad = sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db, fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full, classify_fn=_fake_classify,
        parse_fn=_fake_parse, grade_batch=_raises,
        shadow_dir=str(tmp_path / 's2'))

    agg = sim_september.aggregate_multi_run([good, bad])
    assert agg['grading_failures'] == 1
    assert agg['grading_status'] == 'failed'
    # The failed run reports None for its metric, so it's excluded from the
    # median band rather than dragging it to a fake zero.
    assert agg['metrics']['hit_rate_v2']['median'] == 1.0
    statuses = [row['grading_status'] for row in agg['per_run']]
    assert 'failed' in statuses and 'ok' in statuses
