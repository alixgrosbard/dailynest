"""Every measurement instrument runs deterministically (2026-07-30).

Motivating incident: september_class_audit's tag/demand passes pinned NO
temperature, so the "0% on all five classes" scorecard quoted to the founder
was irreproducible (scratchpad class_audit_comparison.json, 2026-07-29/30).
The house pattern is sim_september's: pin the MEASUREMENT calls to
temperature 0 (with the Opus rejects-temperature guard), leave the replayed
production pipeline at its real temperature, and surface the replay's
variance with a median-of-N band instead of a single point estimate.

These tests are network-free: fake clients capture the create() kwargs so the
pin is asserted BY CONSTRUCTION, and the run/aggregate tests inject every
Gmail + AI seam.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import september_class_audit as sca
from database import Database


# ---------------------------------------------------------------------------
# Capturing fake anthropic client (same idiom as test_sim_grader_temperature).
# ---------------------------------------------------------------------------
class _FakeResp:
    class _Block:
        text = '{"emails": []}'
    content = [_Block()]


class _CapturingClient:
    def __init__(self):
        self.captured_kwargs = None

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.captured_kwargs = kwargs
            return _FakeResp()

    @property
    def messages(self):
        return _CapturingClient._Messages(self)


_TAG_ENTRIES = [{'subject': 'Welcome back!', 'sender': 'office@dalton.org',
                 'snippet': 'Your teacher is Ms. Chen'}]
_DEMAND_ENTRIES = [{'subject': 'No school Sept 25',
                    'sender': 'office@dalton.org',
                    'body': 'Closed Sept 25.', 'date': 'Tue, 2 Sep 2025'}]


# ---------------------------------------------------------------------------
# (a) Class-audit tag pass: temperature=0 by construction.
# ---------------------------------------------------------------------------
def test_tag_batch_pins_temperature_zero_by_default():
    client = _CapturingClient()
    sca._default_tag_batch(_TAG_ENTRIES, 'claude-sonnet-4-6', client=client)
    assert client.captured_kwargs.get('temperature') == 0.0


def test_tag_batch_explicit_none_omits_temperature():
    # The Opus / config-null path: kwarg omitted entirely, never 0.0 (which
    # 400s on Opus — the sim's dead-scoreboard lesson).
    client = _CapturingClient()
    sca._default_tag_batch(_TAG_ENTRIES, 'claude-opus-4-7', client=client,
                           temperature=None)
    assert 'temperature' not in client.captured_kwargs


# ---------------------------------------------------------------------------
# (b) Class-audit demand pass: temperature=0 by construction.
# ---------------------------------------------------------------------------
def test_demand_batch_pins_temperature_zero_by_default():
    client = _CapturingClient()
    sca._default_demand_batch(_DEMAND_ENTRIES, 'claude-sonnet-4-6',
                              client=client)
    assert client.captured_kwargs.get('temperature') == 0.0


def test_demand_batch_explicit_none_omits_temperature():
    client = _CapturingClient()
    sca._default_demand_batch(_DEMAND_ENTRIES, 'claude-opus-4-7',
                              client=client, temperature=None)
    assert 'temperature' not in client.captured_kwargs


def test_demand_batch_passthrough_temperature():
    client = _CapturingClient()
    sca._default_demand_batch(_DEMAND_ENTRIES, 'claude-sonnet-4-6',
                              client=client, temperature=0.7)
    assert client.captured_kwargs.get('temperature') == 0.7


# ---------------------------------------------------------------------------
# (c) Nightly review (digest_spotcheck): temperature=0 by construction.
# ---------------------------------------------------------------------------
def test_review_digest_pins_temperature_zero():
    from digest_spotcheck import review_digest
    client = _CapturingClient()
    review_digest(client, 'digest text', user='x@e.com')
    # _FakeResp text is {"emails": []} (no "findings") — review still parses
    # (findings default []), and the kwargs are what we assert on.
    assert client.captured_kwargs.get('temperature') == 0.0
    assert client.captured_kwargs['model'] == 'claude-sonnet-4-6'


def test_review_digest_omits_temperature_for_opus_model():
    from digest_spotcheck import review_digest
    client = _CapturingClient()
    review_digest(client, 'digest text', model='claude-opus-4-7')
    assert 'temperature' not in client.captured_kwargs


# ---------------------------------------------------------------------------
# Offline end-to-end harness (mirrors test_september_class_audit.py).
# ---------------------------------------------------------------------------
_META = [
    {'id': 'c1', 'sender': 'office@dalton.org',
     'subject': 'No school Sept 25', 'snippet': 'Rosh Hashanah closure',
     'date': 'Tue, 2 Sep 2025 09:00:00 -0400'},
]
_FULL = {
    'c1': {'id': 'c1', 'sender': 'office@dalton.org',
           'subject': 'No school Sept 25',
           'body': 'School is closed Thursday September 25.',
           'date': 'Tue, 2 Sep 2025 09:00:00 -0400'},
}


def _fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _classify(scanner, meta):
    return [m['id'] for m in meta], [], {}


def _parse_hit(parser, chunk):
    out = {'events': [], 'action_items': [], 'schedule_changes': [],
           'items_to_bring': [], 'kid_profile_signals': []}
    for i, em in enumerate(chunk, 1):
        if em['id'] == 'c1':
            out['schedule_changes'].append(
                {'change': 'No school', 'date': '2025-09-25',
                 'source_email_num': i})
    return out


def _parse_miss(parser, chunk):
    return {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}


def _tag(entries, model):
    return {'emails': [{'email_index': i, 'classes': ['closure']}
                       for i, _ in enumerate(entries, 1)]}


def _demand(entries, model):
    return {'emails': [{'email_index': i, 'closure_dates': ['2025-09-25']}
                       for i, _ in enumerate(entries, 1)]}


@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    return db, uid


def _kwargs(db, tmp_path, parse_fn=_parse_hit):
    (tmp_path / 'shadow').mkdir(exist_ok=True)
    return dict(
        real_db=db,
        fetch_metadata=_fetch_metadata,
        fetch_full=_fetch_full,
        classify_fn=_classify,
        parse_fn=parse_fn,
        tag_batch=_tag,
        demand_batch=_demand,
        shadow_dir=str(tmp_path / 'shadow'),
    )


# ---------------------------------------------------------------------------
# (d) Run-level provenance: audit_temperature_sent is recorded.
# ---------------------------------------------------------------------------
def test_single_run_records_audit_temperature_sent(real_db, tmp_path):
    db, uid = real_db
    result = sca.run_class_audit(uid, '2025-09-01', '2025-10-01',
                                 **_kwargs(db, tmp_path))
    # Default audit model is the (sonnet) parser model -> 0.0 sent.
    assert result['audit_temperature_sent'] == 0.0
    # Single-run shape unchanged: no median-of-N keys leak in.
    assert 'runs' not in result
    assert 'classes' not in result
    assert 'scorecard' in result and 'counts' in result


def test_opus_audit_model_records_temperature_omitted(
        real_db, tmp_path, monkeypatch):
    db, uid = real_db
    import main
    base = main.load_config()

    def _patched():
        cfg = dict(base)
        claude = dict(cfg.get('claude', {}) or {})
        claude['class_audit_model'] = 'claude-opus-4-7'
        cfg['claude'] = claude
        return cfg
    monkeypatch.setattr(main, 'load_config', _patched)
    result = sca.run_class_audit(uid, '2025-09-01', '2025-10-01',
                                 **_kwargs(db, tmp_path))
    assert result['audit_model'] == 'claude-opus-4-7'
    assert result['audit_temperature_sent'] is None


def test_config_null_temperature_escape_hatch(real_db, tmp_path, monkeypatch):
    db, uid = real_db
    import main
    base = main.load_config()

    def _patched():
        cfg = dict(base)
        claude = dict(cfg.get('claude', {}) or {})
        claude['class_audit_temperature'] = None
        cfg['claude'] = claude
        return cfg
    monkeypatch.setattr(main, 'load_config', _patched)
    result = sca.run_class_audit(uid, '2025-09-01', '2025-10-01',
                                 **_kwargs(db, tmp_path))
    assert result['audit_temperature_sent'] is None


# ---------------------------------------------------------------------------
# (e) runs=N plumbing: per-run counts visible, median computed, clamped.
# ---------------------------------------------------------------------------
def test_multi_run_reports_per_run_counts_and_median(real_db, tmp_path):
    db, uid = real_db
    agg = sca.run_class_audit_multi(uid, '2025-09-01', '2025-10-01', runs=3,
                                    **_kwargs(db, tmp_path))
    assert agg['runs'] == 3
    assert agg['audit_status'] == 'ok'
    cl = agg['classes']['closure']
    # Variance is visible in every result: raw per-run values AND counts.
    assert len(cl['full_rate_values']) == 3
    assert len(cl['per_run_counts']) == 3
    assert cl['per_run_counts'][0]['EXTRACTED_FULL'] == 1
    assert cl['full_rate_median'] == 1.0
    assert cl['full_rate_min'] == 1.0 and cl['full_rate_max'] == 1.0
    # Per-run temperature provenance travels too.
    assert agg['per_run'][0]['audit_temperature_sent'] == 0.0
    # First run kept whole for drill-down.
    assert agg['first_run']['scorecard']['closure']['tagged'] == 1


def test_multi_run_variance_is_visible_not_averaged_away(real_db, tmp_path):
    # A parser that hits on runs 1 and 3 but misses on run 2 (the real,
    # stochastic replay) must show the spread, not a smoothed point.
    db, uid = real_db
    calls = {'n': 0}

    def _flaky_parse(parser, chunk):
        calls['n'] += 1
        return _parse_hit(parser, chunk) if calls['n'] != 2 \
            else _parse_miss(parser, chunk)

    agg = sca.run_class_audit_multi(
        uid, '2025-09-01', '2025-10-01', runs=3,
        **_kwargs(db, tmp_path, parse_fn=_flaky_parse))
    cl = agg['classes']['closure']
    assert cl['full_rate_values'] == [1.0, 0.0, 1.0]
    assert cl['full_rate_median'] == 1.0
    assert cl['full_rate_min'] == 0.0
    assert cl['full_rate_max'] == 1.0
    # The miss run's counts are individually inspectable.
    assert cl['per_run_counts'][1]['EXTRACTED_NONE'] == 1


def test_multi_run_clamps_runs_to_bounds(real_db, tmp_path):
    db, uid = real_db
    agg = sca.run_class_audit_multi(uid, '2025-09-01', '2025-10-01', runs=99,
                                    **_kwargs(db, tmp_path))
    assert agg['runs'] == sca.MULTI_RUN_MAX
    agg1 = sca.run_class_audit_multi(uid, '2025-09-01', '2025-10-01', runs=0,
                                     **_kwargs(db, tmp_path))
    assert agg1['runs'] == sca.MULTI_RUN_DEFAULT


def test_multi_run_degraded_run_degrades_aggregate(real_db, tmp_path):
    # A failed tag batch means UNMEASURED emails; the N-run band must say so
    # loudly rather than read as a clean governance number.
    db, uid = real_db
    calls = {'n': 0}

    def _flaky_tag(entries, model):
        calls['n'] += 1
        if calls['n'] == 2:
            raise RuntimeError('AI down')
        return _tag(entries, model)

    kw = _kwargs(db, tmp_path)
    kw['tag_batch'] = _flaky_tag
    agg = sca.run_class_audit_multi(uid, '2025-09-01', '2025-10-01', runs=3,
                                    **kw)
    assert agg['degraded_runs'] == 1
    assert agg['audit_status'] == 'degraded'


# ---------------------------------------------------------------------------
# (f) Pure aggregate math (no runs triggered).
# ---------------------------------------------------------------------------
def test_aggregate_class_audit_multi_median_excludes_none():
    def _res(full_rate, counts=None):
        return {'audit_status': 'ok',
                'audit_temperature_sent': 0.0,
                'counts': {},
                'scorecard': {'closure': {'full_rate': full_rate,
                                          'measurable': 2,
                                          'counts': counts or {}}}}
    agg = sca.aggregate_class_audit_multi(
        [_res(0.5), _res(None), _res(1.0)])
    cl = agg['classes']['closure']
    assert cl['full_rate_values'] == [0.5, None, 1.0]
    # None (nothing measurable) excluded from median/band, still listed.
    assert cl['full_rate_median'] == 0.75
    assert cl['full_rate_min'] == 0.5 and cl['full_rate_max'] == 1.0
    assert agg['runs'] == 3


# ---------------------------------------------------------------------------
# (g) The endpoint's runs plumbing (stubbed engine, no network).
# ---------------------------------------------------------------------------
@pytest.fixture
def admin_client(monkeypatch, tmp_path):
    monkeypatch.setenv('ADMIN_KEY', 'det-admin-key')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app.db'))
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    db = Database(str(tmp_path / 'app.db'))
    db.create_user(email='founder@example.com', google_id='g-f',
                   display_name='Founder')
    return web_server, web_server.app.test_client()


def test_endpoint_runs_param_routes_to_multi(admin_client, monkeypatch):
    ws, client = admin_client
    seen = {}

    def _fake_multi(user_id, start_date, end_date, runs=3, max_emails=200,
                    **kw):
        seen['runs'] = runs
        return {'runs': runs, 'degraded_runs': 0, 'audit_status': 'ok',
                'classes': {}, 'per_run': [], 'first_run': None,
                'user_id': user_id, 'counts': None, 'scorecard': None}

    def _fake_single(*a, **kw):
        raise AssertionError('single-run path must not be used for runs>1')

    monkeypatch.setattr(sca, 'run_class_audit_multi', _fake_multi)
    monkeypatch.setattr(sca, 'run_class_audit', _fake_single)

    r = client.get('/admin/september-class-audit?key=det-admin-key'
                   '&user=founder@example.com'
                   '&start=2025-09-01&end=2025-10-01&runs=3')
    assert r.status_code == 202
    assert r.get_json()['runs'] == 3

    import json as _json
    import time
    result_file = r.get_json()['result_file']
    results_dir = ws._sim_results_dir()
    payload = None
    for _ in range(50):
        with open(os.path.join(results_dir, result_file)) as f:
            payload = _json.load(f)
        if payload.get('status') != 'running':
            break
        time.sleep(0.05)
    assert payload['status'] == 'done'
    assert seen['runs'] == 3

    # Dry poll surfaces the aggregate fields for a multi-run payload.
    r2 = client.get('/admin/september-class-audit?key=det-admin-key&status=1')
    polled = r2.get_json()
    assert polled['runs'] == 3
    assert 'classes' in polled and 'per_run' in polled


def test_endpoint_default_stays_single_run(admin_client, monkeypatch):
    ws, client = admin_client

    def _fake_single(user_id, start_date, end_date, max_emails=200, **kw):
        return {'user_id': user_id, 'audit_status': 'ok',
                'audit_temperature_sent': 0.0,
                'counts': {}, 'scorecard': {}, 'emails': [], 'safety': {}}

    def _fake_multi(*a, **kw):
        raise AssertionError('multi path must not run without &runs')

    monkeypatch.setattr(sca, 'run_class_audit', _fake_single)
    monkeypatch.setattr(sca, 'run_class_audit_multi', _fake_multi)

    r = client.get('/admin/september-class-audit?key=det-admin-key'
                   '&user=founder@example.com'
                   '&start=2025-09-01&end=2025-10-01')
    assert r.status_code == 202
    assert r.get_json()['runs'] == 1

    import json as _json
    import time
    result_file = r.get_json()['result_file']
    results_dir = ws._sim_results_dir()
    for _ in range(50):
        with open(os.path.join(results_dir, result_file)) as f:
            payload = _json.load(f)
        if payload.get('status') != 'running':
            break
        time.sleep(0.05)
    assert payload['status'] == 'done'

    # Single-run dry poll shape unchanged: no aggregate keys.
    r2 = client.get('/admin/september-class-audit?key=det-admin-key&status=1')
    polled = r2.get_json()
    assert 'runs' not in polled
    assert 'classes' not in polled
    assert 'scorecard' in polled
